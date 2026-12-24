"""Queue management, atomic JSON persistence, duplicate hashes, and daily limits."""

from __future__ import annotations

import hashlib
import json
import os
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from modules.config_loader import get_timezone, now_in_timezone
from modules.image_tools import compute_file_sha256

PROJECT_ROOT = Path(__file__).resolve().parent.parent
QUEUE_FILE = PROJECT_ROOT / "data" / "queue.json"
POSTED_LOG_FILE = PROJECT_ROOT / "data" / "posted_log.json"


def _atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp_path, path)


def _read_json_list(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def load_queue(queue_path: Path | None = None) -> list[dict[str, Any]]:
    return _read_json_list(Path(queue_path) if queue_path else QUEUE_FILE)


def save_queue(items: list[dict[str, Any]], queue_path: Path | None = None) -> None:
    _atomic_write_json(Path(queue_path) if queue_path else QUEUE_FILE, items)


def load_posted_log(log_path: Path | None = None) -> list[dict[str, Any]]:
    return _read_json_list(Path(log_path) if log_path else POSTED_LOG_FILE)


def save_posted_log(entries: list[dict[str, Any]], log_path: Path | None = None) -> None:
    _atomic_write_json(Path(log_path) if log_path else POSTED_LOG_FILE, entries)


def make_duplicate_hash(image_path: str, platform: str, link: str = "") -> str:
    """Create SHA-256 hash of (image content or path + platform + link)."""
    img_path = Path(image_path)
    if not img_path.is_absolute():
        candidate = PROJECT_ROOT / img_path
        if candidate.exists():
            img_path = candidate

    if img_path.exists():
        image_fingerprint = compute_file_sha256(img_path)
    else:
        image_fingerprint = str(image_path).replace("\\", "/").strip().lower()

    raw = f"{image_fingerprint}|{(platform or '').strip().lower()}|{(link or '').strip()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def is_duplicate_post(
    image_path: str,
    platform: str,
    link: str = "",
    *,
    log_path: Path | None = None,
) -> bool:
    """Return True if this exact (image + platform + link) hash was already published."""
    target_hash = make_duplicate_hash(image_path, platform, link)
    entries = load_posted_log(log_path)
    return any(entry.get("hash") == target_hash for entry in entries)


def record_posted_entry(
    *,
    queue_id: str,
    image_path: str,
    platform: str,
    link: str = "",
    remote_post_id: str = "",
    tz_name: str = "Asia/Kolkata",
    log_path: Path | None = None,
) -> dict[str, Any]:
    """Append a published post hash and timestamp to data/posted_log.json."""
    entries = load_posted_log(log_path)
    entry = {
        "hash": make_duplicate_hash(image_path, platform, link),
        "queue_id": queue_id,
        "platform": platform.lower(),
        "image_path": image_path,
        "link": (link or "").strip(),
        "remote_post_id": remote_post_id,
        "posted_at": now_in_timezone(tz_name).isoformat(),
    }
    entries.append(entry)
    save_posted_log(entries, log_path)
    return entry


def count_posts_today(
    platform: str,
    *,
    tz_name: str = "Asia/Kolkata",
    log_path: Path | None = None,
) -> int:
    """Count how many live posts were published today on a given platform."""
    tz = get_timezone(tz_name)
    today = datetime.now(tz=tz).date()
    entries = load_posted_log(log_path)
    count = 0
    for entry in entries:
        if str(entry.get("platform", "")).lower() != platform.lower():
            continue
        posted_at = entry.get("posted_at")
        if not posted_at:
            continue
        try:
            dt = datetime.fromisoformat(str(posted_at))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=tz)
            if dt.astimezone(tz).date() == today:
                count += 1
        except ValueError:
            continue
    return count


def create_queue_item(
    *,
    mode: str,
    platforms: list[str],
    image_path: str,
    link: str = "",
    caption: str = "",
    title: str = "",
    description: str = "",
    hashtags: list[str] | None = None,
    topic: str = "",
    campaign_name: str = "",
    language: str = "English",
    board_id: str = "",
    scheduled_at: str = "",
    posts_per_day: int = 1,
    ai_provider: str = "",
    ai_model: str = "",
    tz_name: str = "Asia/Kolkata",
) -> dict[str, Any]:
    """Create a normalized queue record with all required fields."""
    clean_platforms = []
    for p in platforms:
        norm = str(p).strip().lower()
        if norm in ("instagram", "facebook", "pinterest") and norm not in clean_platforms:
            clean_platforms.append(norm)

    return {
        "id": uuid.uuid4().hex[:10],
        "mode": mode,
        "platforms": clean_platforms,
        "image_path": image_path.replace("\\", "/"),
        "link": (link or "").strip(),
        "caption": (caption or "").strip(),
        "status": "pending",
        "attempts": 0,
        "last_error": "",
        "created_at": now_in_timezone(tz_name).isoformat(),
        # Helpful optional metadata for scheduling, multi-mode copy, and AI model override
        "title": (title or "").strip(),
        "description": (description or "").strip(),
        "hashtags": list(hashtags or []),
        "topic": (topic or "").strip(),
        "campaign_name": (campaign_name or "").strip(),
        "language": language,
        "board_id": (board_id or "").strip(),
        "scheduled_at": (scheduled_at or "").strip(),
        "posts_per_day": max(1, int(posts_per_day)),
        "ai_provider": (ai_provider or "").strip(),
        "ai_model": (ai_model or "").strip(),
        "platform_results": {},
    }


def add_queue_item(item: dict[str, Any], queue_path: Path | None = None) -> dict[str, Any]:
    items = load_queue(queue_path)
    items.append(item)
    save_queue(items, queue_path)
    return item


def delete_queue_item(item_id: str, queue_path: Path | None = None) -> bool:
    items = load_queue(queue_path)
    new_items = [item for item in items if item.get("id") != item_id]
    if len(new_items) == len(items):
        return False
    save_queue(new_items, queue_path)
    return True


def reset_queue_item(item_id: str, queue_path: Path | None = None) -> bool:
    items = load_queue(queue_path)
    for item in items:
        if item.get("id") == item_id:
            item["status"] = "pending"
            item["attempts"] = 0
            item["last_error"] = ""
            save_queue(items, queue_path)
            return True
    return False


def is_item_due(item: dict[str, Any], tz_name: str = "Asia/Kolkata") -> bool:
    """Return True if scheduled_at is empty or in the past/present."""
    scheduled_at = str(item.get("scheduled_at") or "").strip()
    if not scheduled_at:
        return True
    tz = get_timezone(tz_name)
    try:
        dt = datetime.fromisoformat(scheduled_at)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=tz)
        return dt.astimezone(tz) <= datetime.now(tz=tz)
    except ValueError:
        return True
