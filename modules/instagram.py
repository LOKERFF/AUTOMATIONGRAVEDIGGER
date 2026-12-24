"""Instagram publisher using the official Meta Graph API (v21.0)."""

from __future__ import annotations

import os
import time
from typing import Any

import requests

from modules.logger import format_for_log, get_logger

REQUEST_TIMEOUT_SECONDS = 30
INSTAGRAM_CAPTION_MAX_CHARS = 2200


class InstagramPublishError(RuntimeError):
    """Raised when publishing to Instagram fails."""


def _trim_caption(caption: str) -> str:
    text = (caption or "").strip()
    if len(text) <= INSTAGRAM_CAPTION_MAX_CHARS:
        return text
    return text[: INSTAGRAM_CAPTION_MAX_CHARS - 3].rstrip() + "..."


def _wait_for_container_ready(
    creation_id: str,
    access_token: str,
    api_version: str,
    timeout: int,
) -> None:
    """Poll Instagram media container status briefly before calling media_publish."""
    logger = get_logger()
    status_url = f"https://graph.facebook.com/{api_version}/{creation_id}"
    for attempt in range(1, 7):
        try:
            resp = requests.get(
                status_url,
                params={"fields": "status_code,status", "access_token": access_token},
                timeout=timeout,
            )
            if resp.status_code != 200:
                return
            code = str(resp.json().get("status_code", "")).upper()
            if code == "FINISHED":
                return
            if code in ("ERROR", "EXPIRED"):
                status_msg = resp.json().get("status", code)
                raise InstagramPublishError(f"Instagram media container failed: {status_msg}")
            logger.info("Waiting for Instagram media container (%s, check %d/6)...", code or "IN_PROGRESS", attempt)
        except InstagramPublishError:
            raise
        except requests.RequestException:
            return
        time.sleep(3)


def publish_instagram_image(
    *,
    image_url: str,
    caption: str,
    dry_run: bool = False,
    api_version: str = "v21.0",
    timeout: int = REQUEST_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Publish a public JPG image URL to Instagram Business/Creator via 2-step Graph API.

    Step 1: POST /{IG_USER_ID}/media
    Step 2: POST /{IG_USER_ID}/media_publish
    """
    logger = get_logger()
    ig_user_id = os.getenv("IG_USER_ID", "").strip()
    access_token = os.getenv("META_PAGE_ACCESS_TOKEN", "").strip()
    final_caption = _trim_caption(caption)

    step1_url = f"https://graph.facebook.com/{api_version}/{ig_user_id or '<IG_USER_ID>'}/media"
    step1_payload = {
        "image_url": image_url,
        "caption": final_caption,
        "access_token": access_token,
    }
    step2_url = f"https://graph.facebook.com/{api_version}/{ig_user_id or '<IG_USER_ID>'}/media_publish"
    step2_payload = {
        "creation_id": "<CREATION_ID_FROM_STEP_1>",
        "access_token": access_token,
    }

    if dry_run:
        logger.info(
            "Dry-run Instagram Step 1 (%s):\n%s",
            step1_url,
            format_for_log(step1_payload),
        )
        logger.info(
            "Dry-run Instagram Step 2 (%s):\n%s",
            step2_url,
            format_for_log(step2_payload),
        )
        logger.info("Instagram dry-run completed (not published).")
        return {"platform": "instagram", "dry_run": True, "id": "dry-run-ig-id"}

    if not ig_user_id:
        raise InstagramPublishError("Missing IG_USER_ID environment variable / GitHub Secret.")
    if not access_token:
        raise InstagramPublishError(
            "Missing META_PAGE_ACCESS_TOKEN environment variable / GitHub Secret."
        )

    # Step 1: Create media container
    try:
        resp1 = requests.post(step1_url, data=step1_payload, timeout=timeout)
    except requests.RequestException as exc:
        raise InstagramPublishError(f"Instagram step 1 request failed: {exc}") from exc

    if resp1.status_code != 200:
        try:
            err_msg = resp1.json().get("error", {}).get("message", resp1.text[:250])
        except ValueError:
            err_msg = resp1.text[:250]
        raise InstagramPublishError(f"Instagram step 1 failed (HTTP {resp1.status_code}): {err_msg}")

    try:
        creation_id = str(resp1.json().get("id", "")).strip()
    except ValueError as exc:
        raise InstagramPublishError("Instagram step 1 returned invalid JSON.") from exc

    if not creation_id:
        raise InstagramPublishError("Instagram step 1 did not return a creation id.")

    _wait_for_container_ready(creation_id, access_token, api_version, timeout)

    # Step 2: Publish media container
    step2_payload["creation_id"] = creation_id
    try:
        resp2 = requests.post(step2_url, data=step2_payload, timeout=timeout)
    except requests.RequestException as exc:
        raise InstagramPublishError(f"Instagram step 2 request failed: {exc}") from exc

    if resp2.status_code != 200:
        try:
            err_msg = resp2.json().get("error", {}).get("message", resp2.text[:250])
        except ValueError:
            err_msg = resp2.text[:250]
        raise InstagramPublishError(f"Instagram step 2 failed (HTTP {resp2.status_code}): {err_msg}")

    try:
        post_id = str(resp2.json().get("id", "")).strip()
    except ValueError:
        post_id = ""

    logger.info("Instagram post published (id=%s).", post_id or "unknown")
    return {
        "platform": "instagram",
        "dry_run": False,
        "id": post_id,
        "creation_id": creation_id,
    }
