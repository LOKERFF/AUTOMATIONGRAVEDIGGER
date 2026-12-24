"""AUTOMATIONGRAVEDIGGER queue runner.

Usage:
    python main.py
    python main.py --dry-run
    python main.py --only-id abc123def0
    python main.py --limit 1
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path
from typing import Any

from modules.config_loader import load_config, resolve_pinterest_board_id
from modules.facebook import publish_facebook_photo
from modules.gemini_client import format_caption_with_hashtags, generate_post_copy
from modules.host_image import upload_image_to_cloudinary
from modules.image_tools import validate_and_process_image
from modules.instagram import publish_instagram_image
from modules.logger import get_logger
from modules.pinterest import publish_pinterest_pin
from modules.queue_manager import (
    PROJECT_ROOT,
    count_posts_today,
    is_duplicate_post,
    is_item_due,
    load_queue,
    record_posted_entry,
    save_queue,
)


def _resolve_media_path(raw_path: str) -> Path:
    path = Path(raw_path)
    if path.is_absolute():
        return path
    return PROJECT_ROOT / path


def _publish_with_retry(
    platform: str,
    publish_fn: Any,
    retry_delays: list[int],
    *,
    dry_run: bool,
    logger: Any,
) -> tuple[bool, dict[str, Any] | None, str, int]:
    """Run a single platform publish with up to 3 retries and increasing backoff."""
    max_attempts = 1 if dry_run else (len(retry_delays) + 1)
    last_error = ""

    for attempt in range(1, max_attempts + 1):
        try:
            result = publish_fn()
            return True, result, "", attempt
        except Exception as exc:
            last_error = str(exc)
            logger.error(
                "%s failed (attempt %d/%d): %s",
                platform.capitalize(),
                attempt,
                max_attempts,
                last_error,
            )
            if attempt < max_attempts:
                wait_seconds = retry_delays[min(attempt - 1, len(retry_delays) - 1)]
                logger.info("Waiting %d seconds before retrying %s...", wait_seconds, platform.capitalize())
                if wait_seconds > 0:
                    time.sleep(wait_seconds)

    return False, None, last_error, max_attempts


def _ensure_copy_for_item(item: dict[str, Any], cfg: dict[str, Any]) -> None:
    """Populate title, caption, description, and hashtags using AI when missing."""
    mode = str(item.get("mode", "image_post"))
    ai_cfg = cfg.get("ai", {})
    provider = str(item.get("ai_provider") or ai_cfg.get("provider") or "gemini")
    model_name = str(item.get("ai_model") or ai_cfg.get("model") or cfg.get("gemini_model") or "gemini-helium")
    language = str(item.get("language") or cfg.get("language") or "English")
    hashtag_count = int(cfg.get("hashtag_count", 7))

    needs_generation = not str(item.get("caption") or "").strip()
    if mode == "pinterest_pin" and (
        not str(item.get("title") or "").strip()
        or not str(item.get("description") or "").strip()
    ):
        needs_generation = True

    if not needs_generation:
        return

    generated = generate_post_copy(
        mode=mode,
        topic=str(item.get("topic") or ""),
        campaign_name=str(item.get("campaign_name") or ""),
        link=str(item.get("link") or ""),
        language=language,
        hashtag_count=hashtag_count,
        ai_provider=provider,
        ai_model=model_name,
        custom_base_url=str(ai_cfg.get("custom_base_url") or ""),
        temperature=float(ai_cfg.get("temperature", 0.7)),
    )

    if not str(item.get("title") or "").strip():
        item["title"] = generated["title"]
    if not str(item.get("caption") or "").strip():
        item["caption"] = generated["caption"]
    if not str(item.get("description") or "").strip():
        item["description"] = generated["description"]
    if not item.get("hashtags"):
        item["hashtags"] = generated["hashtags"]
    item["ai_used"] = generated.get("source", f"{provider}:{model_name}")


def _build_social_text(item: dict[str, Any]) -> str:
    """Combine caption, hashtags, and required promotion link for IG/FB."""
    caption = str(item.get("caption") or "").strip()
    link = str(item.get("link") or "").strip()
    mode = str(item.get("mode") or "image_post")
    hashtags = list(item.get("hashtags") or [])

    if mode == "promotion" and link and link not in caption:
        caption = f"{caption}\n\nLink: {link}".strip()

    if mode in ("image_post", "promotion") and hashtags:
        return format_caption_with_hashtags(caption, hashtags)
    return caption


def process_queue(
    *,
    force_dry_run: bool = False,
    only_id: str = "",
    limit: int = 0,
) -> dict[str, int]:
    """Process all due pending queue items and persist updated queue/logs."""
    logger = get_logger()
    cfg = load_config()
    dry_run = True if force_dry_run else bool(cfg.get("dry_run", True))
    tz_name = str(cfg.get("timezone", "Asia/Kolkata"))
    max_per_day = int(cfg.get("max_posts_per_day", 5))
    delay_seconds = int(cfg.get("delay_between_posts_seconds", 60))
    retry_delays = [int(x) for x in cfg.get("retry_delays_seconds", [30, 60, 120])]
    enabled_platforms = cfg.get("platforms", {})
    meta_version = str(cfg.get("api_versions", {}).get("meta_graph", "v21.0"))
    pin_version = str(cfg.get("api_versions", {}).get("pinterest", "v5"))
    image_cfg = cfg.get("image", {})

    mode_label = "DRY-RUN" if dry_run else "LIVE"
    logger.info("=== AUTOMATIONGRAVEDIGGER started (%s mode, tz=%s) ===", mode_label, tz_name)

    queue = load_queue()
    if not queue:
        logger.info("Queue is empty. Nothing to process.")
        return {"processed": 0, "posted": 0, "failed": 0, "skipped": 0}

    stats = {"processed": 0, "posted": 0, "failed": 0, "skipped": 0}
    live_posts_sent_this_run = 0

    for item in queue:
        item_id = str(item.get("id", "unknown"))
        if only_id and item_id != only_id:
            continue

        status = str(item.get("status", "pending")).lower()
        if status != "pending":
            continue

        if not is_item_due(item, tz_name=tz_name):
            logger.info("Skipping item %s (scheduled for %s).", item_id, item.get("scheduled_at"))
            stats["skipped"] += 1
            continue

        if limit and stats["processed"] >= limit:
            break

        stats["processed"] += 1
        logger.info(
            "--- Processing item %s (mode=%s, platforms=%s) ---",
            item_id,
            item.get("mode"),
            item.get("platforms"),
        )

        # Ensure platform list is valid
        target_platforms = [
            str(p).lower()
            for p in (item.get("platforms") or [])
            if str(p).lower() in ("instagram", "facebook", "pinterest")
        ]
        if not target_platforms:
            item["status"] = "failed"
            item["last_error"] = "No valid platforms selected."
            stats["failed"] += 1
            save_queue(queue)
            continue

        # Validate source image
        source_path = _resolve_media_path(str(item.get("image_path") or ""))
        if not source_path.exists():
            item["status"] = "failed"
            item["attempts"] = int(item.get("attempts", 0)) + 1
            item["last_error"] = f"Image file missing: {item.get('image_path')}"
            logger.error("Item %s failed: %s", item_id, item["last_error"])
            stats["failed"] += 1
            save_queue(queue)
            continue

        # Generate AI copy if needed
        _ensure_copy_for_item(item, cfg)

        # Prepare processed images lazily (IG/FB need 4:5..1.91:1; Pinterest keeps tall ratio)
        public_urls: dict[str, str] = {}
        try:
            if any(p in target_platforms for p in ("instagram", "facebook")):
                ig_info = validate_and_process_image(
                    source_path,
                    enforce_instagram_ratio=True,
                    image_config=image_cfg,
                )
                logger.info(
                    "Prepared Meta image: %dx%d (ratio=%s, size=%s MB, adjusted=%s)",
                    ig_info["width"],
                    ig_info["height"],
                    ig_info["aspect_ratio"],
                    ig_info["file_size_mb"],
                    ig_info["ratio_adjusted"],
                )
                public_urls["meta"] = upload_image_to_cloudinary(
                    ig_info["processed_path"],
                    dry_run=dry_run,
                )

            if "pinterest" in target_platforms:
                pin_info = validate_and_process_image(
                    source_path,
                    enforce_instagram_ratio=False,
                    image_config=image_cfg,
                )
                logger.info(
                    "Prepared Pinterest image: %dx%d (ratio=%s, size=%s MB)",
                    pin_info["width"],
                    pin_info["height"],
                    pin_info["aspect_ratio"],
                    pin_info["file_size_mb"],
                )
                # Reuse URL if source image did not need aspect-ratio adjustment for Meta
                if "meta" in public_urls and not ig_info["ratio_adjusted"]:
                    public_urls["pinterest"] = public_urls["meta"]
                else:
                    public_urls["pinterest"] = upload_image_to_cloudinary(
                        pin_info["processed_path"],
                        dry_run=dry_run,
                    )
        except Exception as exc:
            item["status"] = "failed"
            item["attempts"] = int(item.get("attempts", 0)) + 1
            item["last_error"] = str(exc)
            logger.error("Item %s preparation failed: %s", item_id, exc)
            stats["failed"] += 1
            save_queue(queue)
            continue

        # Track per-platform results so one platform failing never stops others
        platform_results: dict[str, Any] = dict(item.get("platform_results") or {})
        social_text = _build_social_text(item)
        item_link = str(item.get("link") or "").strip()
        item_title = str(item.get("title") or item.get("topic") or item.get("campaign_name") or "New Post")
        item_desc = str(item.get("description") or item.get("caption") or "")
        board_id = resolve_pinterest_board_id(cfg, str(item.get("board_id") or ""))

        item_errors: list[str] = []
        any_deferred = False
        max_attempt_seen = int(item.get("attempts", 0))

        for platform in target_platforms:
            prev_status = platform_results.get(platform, {}).get("status")
            if prev_status == "posted" and not dry_run:
                logger.info("Skipping %s for item %s (already posted).", platform, item_id)
                continue

            if not enabled_platforms.get(platform, True):
                logger.info("Skipping %s (disabled in config.yaml).", platform)
                platform_results[platform] = {"status": "skipped", "reason": "disabled_in_config"}
                continue

            if not dry_run and is_duplicate_post(str(item.get("image_path") or ""), platform, item_link):
                logger.info(
                    "Duplicate protection skipped %s for item %s (already in posted_log.json).",
                    platform,
                    item_id,
                )
                platform_results[platform] = {"status": "skipped", "reason": "duplicate"}
                continue

            if not dry_run:
                today_count = count_posts_today(platform, tz_name=tz_name)
                if today_count >= max_per_day:
                    logger.info(
                        "Daily limit reached for %s (%d/%d today). Keeping item %s pending.",
                        platform,
                        today_count,
                        max_per_day,
                        item_id,
                    )
                    platform_results[platform] = {"status": "deferred", "reason": "daily_limit"}
                    any_deferred = True
                    continue

            if platform == "instagram":
                def _call_ig() -> dict[str, Any]:
                    return publish_instagram_image(
                        image_url=public_urls["meta"],
                        caption=social_text,
                        dry_run=dry_run,
                        api_version=meta_version,
                    )
                pub_fn = _call_ig
            elif platform == "facebook":
                def _call_fb() -> dict[str, Any]:
                    return publish_facebook_photo(
                        image_url=public_urls["meta"],
                        message=social_text,
                        dry_run=dry_run,
                        api_version=meta_version,
                    )
                pub_fn = _call_fb
            else:
                def _call_pin() -> dict[str, Any]:
                    return publish_pinterest_pin(
                        image_url=public_urls["pinterest"],
                        title=item_title,
                        description=item_desc,
                        link=item_link,
                        board_id=board_id,
                        dry_run=dry_run,
                        api_version=pin_version,
                    )
                pub_fn = _call_pin

            if not dry_run and live_posts_sent_this_run > 0 and delay_seconds > 0:
                logger.info("Waiting %d seconds before next post (delay_between_posts_seconds)...", delay_seconds)
                time.sleep(delay_seconds)

            ok, result, err_msg, attempts_used = _publish_with_retry(
                platform,
                pub_fn,
                retry_delays=retry_delays,
                dry_run=dry_run,
                logger=logger,
            )
            max_attempt_seen = max(max_attempt_seen, attempts_used)

            if ok and result:
                remote_id = str(result.get("id", ""))
                if dry_run:
                    platform_results[platform] = {"status": "dry_run_ok", "id": remote_id}
                else:
                    platform_results[platform] = {"status": "posted", "id": remote_id}
                    record_posted_entry(
                        queue_id=item_id,
                        image_path=str(item.get("image_path") or ""),
                        platform=platform,
                        link=item_link,
                        remote_post_id=remote_id,
                        tz_name=tz_name,
                    )
                    live_posts_sent_this_run += 1
            else:
                platform_results[platform] = {"status": "failed", "error": err_msg}
                item_errors.append(f"{platform}: {err_msg}")

        item["platform_results"] = platform_results
        item["attempts"] = max_attempt_seen if not dry_run else int(item.get("attempts", 0))

        if dry_run:
            # Keep pending so the user can review and then run live!
            item["status"] = "pending"
            item["last_error"] = "; ".join(item_errors)
            if item_errors:
                stats["failed"] += 1
            else:
                stats["posted"] += 1
        elif item_errors:
            item["status"] = "failed"
            item["last_error"] = " | ".join(item_errors)
            stats["failed"] += 1
        elif any_deferred:
            item["status"] = "pending"
            item["last_error"] = "Some platforms deferred until tomorrow (daily safety limit)."
            stats["skipped"] += 1
        else:
            item["status"] = "posted"
            item["last_error"] = ""
            stats["posted"] += 1

        save_queue(queue)

    logger.info(
        "=== AUTOMATIONGRAVEDIGGER finished: processed=%d, ok=%d, failed=%d, skipped=%d ===",
        stats["processed"],
        stats["posted"],
        stats["failed"],
        stats["skipped"],
    )
    return stats


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="AUTOMATIONGRAVEDIGGER social post queue runner")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Force dry-run mode (prepare and log payloads without publishing).",
    )
    parser.add_argument(
        "--only-id",
        type=str,
        default="",
        help="Process only one queue item matching this ID.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=0,
        help="Maximum number of queue items to process in this run (0 = no limit).",
    )
    return parser.parse_args()


if __name__ == "__main__":
    args = _parse_args()
    summary = process_queue(
        force_dry_run=args.dry_run,
        only_id=args.only_id.strip(),
        limit=max(0, args.limit),
    )
    # Exit non-zero only if live failures occurred
    if summary["failed"] > 0 and not args.dry_run:
        sys.exit(1)
