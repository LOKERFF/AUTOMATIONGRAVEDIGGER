"""Pinterest publisher using the official Pinterest API v5."""

from __future__ import annotations

import os
from typing import Any

import requests

from modules.logger import format_for_log, get_logger

REQUEST_TIMEOUT_SECONDS = 30
PINTEREST_TITLE_MAX_CHARS = 100
PINTEREST_DESCRIPTION_MAX_CHARS = 500


class PinterestPublishError(RuntimeError):
    """Raised when creating a Pinterest pin fails."""


def _trim(text: str, limit: int) -> str:
    clean = (text or "").strip()
    if len(clean) <= limit:
        return clean
    return clean[: limit - 3].rstrip() + "..."


def _ensure_link_in_description(description: str, link: str) -> str:
    clean_link = (link or "").strip()
    clean_desc = (description or "").strip()
    if not clean_link or clean_link in clean_desc:
        return _trim(clean_desc, PINTEREST_DESCRIPTION_MAX_CHARS)

    suffix = f"\n{clean_link}"
    allowed = PINTEREST_DESCRIPTION_MAX_CHARS - len(suffix)
    if allowed <= 0:
        return _trim(clean_link, PINTEREST_DESCRIPTION_MAX_CHARS)
    return _trim(clean_desc, allowed) + suffix


def publish_pinterest_pin(
    *,
    image_url: str,
    title: str,
    description: str,
    link: str = "",
    board_id: str = "",
    dry_run: bool = False,
    api_version: str = "v5",
    timeout: int = REQUEST_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Create a Pin on Pinterest API v5 using a public image URL.

    Endpoint: POST https://api.pinterest.com/v5/pins
    """
    logger = get_logger()
    access_token = os.getenv("PINTEREST_ACCESS_TOKEN", "").strip()
    resolved_board_id = (board_id or os.getenv("PINTEREST_BOARD_ID", "")).strip()

    final_title = _trim(title or "New Pin", PINTEREST_TITLE_MAX_CHARS)
    final_description = _ensure_link_in_description(description, link)

    endpoint = f"https://api.pinterest.com/{api_version}/pins"
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
    }
    body: dict[str, Any] = {
        "board_id": resolved_board_id or "<PINTEREST_BOARD_ID>",
        "title": final_title,
        "description": final_description,
        "media_source": {
            "source_type": "image_url",
            "url": image_url,
        },
    }
    if link and link.strip():
        body["link"] = link.strip()

    if dry_run:
        logger.info(
            "Dry-run Pinterest Pin (%s):\nHeaders: %s\nBody: %s",
            endpoint,
            format_for_log(headers),
            format_for_log(body),
        )
        logger.info("Pinterest dry-run completed (not published).")
        return {"platform": "pinterest", "dry_run": True, "id": "dry-run-pin-id"}

    if not access_token:
        raise PinterestPublishError(
            "Missing PINTEREST_ACCESS_TOKEN environment variable / GitHub Secret."
        )
    if not resolved_board_id:
        raise PinterestPublishError(
            "Missing Pinterest board_id (set PINTEREST_BOARD_ID secret or default_board_id in config.yaml)."
        )

    try:
        response = requests.post(endpoint, headers=headers, json=body, timeout=timeout)
    except requests.RequestException as exc:
        raise PinterestPublishError(f"Pinterest request failed: {exc}") from exc

    if response.status_code not in (200, 201):
        try:
            err_json = response.json()
            err_msg = err_json.get("message") or err_json.get("error") or response.text[:250]
        except ValueError:
            err_msg = response.text[:250]
        raise PinterestPublishError(f"Pinterest failed (HTTP {response.status_code}): {err_msg}")

    try:
        pin_id = str(response.json().get("id", "")).strip()
    except ValueError:
        pin_id = ""

    logger.info("Pinterest pin published (id=%s).", pin_id or "unknown")
    return {"platform": "pinterest", "dry_run": False, "id": pin_id}
