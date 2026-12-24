"""Facebook Page publisher using the official Meta Graph API (v21.0)."""

from __future__ import annotations

import os
from typing import Any

import requests

from modules.logger import format_for_log, get_logger

REQUEST_TIMEOUT_SECONDS = 30


class FacebookPublishError(RuntimeError):
    """Raised when publishing to a Facebook Page fails."""


def publish_facebook_photo(
    *,
    image_url: str,
    message: str,
    dry_run: bool = False,
    api_version: str = "v21.0",
    timeout: int = REQUEST_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Publish a public image URL with caption/link to a Facebook Page.

    Endpoint: POST https://graph.facebook.com/v21.0/{META_PAGE_ID}/photos
    """
    logger = get_logger()
    page_id = os.getenv("META_PAGE_ID", "").strip()
    access_token = os.getenv("META_PAGE_ACCESS_TOKEN", "").strip()

    endpoint = f"https://graph.facebook.com/{api_version}/{page_id or '<META_PAGE_ID>'}/photos"
    payload = {
        "url": image_url,
        "message": (message or "").strip(),
        "access_token": access_token,
    }

    if dry_run:
        logger.info(
            "Dry-run Facebook Page post (%s):\n%s",
            endpoint,
            format_for_log(payload),
        )
        logger.info("Facebook dry-run completed (not published).")
        return {"platform": "facebook", "dry_run": True, "id": "dry-run-fb-id"}

    if not page_id:
        raise FacebookPublishError("Missing META_PAGE_ID environment variable / GitHub Secret.")
    if not access_token:
        raise FacebookPublishError(
            "Missing META_PAGE_ACCESS_TOKEN environment variable / GitHub Secret."
        )

    try:
        response = requests.post(endpoint, data=payload, timeout=timeout)
    except requests.RequestException as exc:
        raise FacebookPublishError(f"Facebook request failed: {exc}") from exc

    if response.status_code != 200:
        try:
            err_msg = response.json().get("error", {}).get("message", response.text[:250])
        except ValueError:
            err_msg = response.text[:250]
        raise FacebookPublishError(f"Facebook failed (HTTP {response.status_code}): {err_msg}")

    try:
        data = response.json()
        post_id = str(data.get("post_id") or data.get("id") or "").strip()
    except ValueError:
        post_id = ""

    logger.info("Facebook Page post published (id=%s).", post_id or "unknown")
    return {"platform": "facebook", "dry_run": False, "id": post_id}
