"""Upload processed images to Cloudinary (unsigned upload preset) for public HTTPS URLs."""

from __future__ import annotations

import os
from pathlib import Path

import requests

from modules.logger import get_logger, mask_secret

REQUEST_TIMEOUT_SECONDS = 30


class ImageHostError(RuntimeError):
    """Raised when uploading an image to Cloudinary fails."""


def upload_image_to_cloudinary(
    image_path: str | Path,
    *,
    dry_run: bool = False,
    timeout: int = REQUEST_TIMEOUT_SECONDS,
) -> str:
    """Upload a local JPG image to Cloudinary and return its public secure_url.

    Reads CLOUDINARY_CLOUD_NAME and CLOUDINARY_UPLOAD_PRESET from environment variables.
    """
    logger = get_logger()
    path = Path(image_path)
    if not path.exists():
        raise ImageHostError(f"Processed image not found: {path}")

    cloud_name = os.getenv("CLOUDINARY_CLOUD_NAME", "").strip()
    upload_preset = os.getenv("CLOUDINARY_UPLOAD_PRESET", "").strip()

    if dry_run:
        fake_url = f"https://res.cloudinary.com/dry-run-cloud/image/upload/{path.name}"
        logger.info(
            "Dry-run: skipping Cloudinary upload for %s (cloud=%s, preset=%s) -> %s",
            path.name,
            mask_secret(cloud_name) if cloud_name else "MISSING",
            mask_secret(upload_preset) if upload_preset else "MISSING",
            fake_url,
        )
        return fake_url

    if not cloud_name:
        raise ImageHostError(
            "Missing CLOUDINARY_CLOUD_NAME environment variable / GitHub Secret."
        )
    if not upload_preset:
        raise ImageHostError(
            "Missing CLOUDINARY_UPLOAD_PRESET environment variable / GitHub Secret."
        )

    endpoint = f"https://api.cloudinary.com/v1_1/{cloud_name}/image/upload"
    logger.info("Uploading %s to Cloudinary...", path.name)

    try:
        with path.open("rb") as file_handle:
            response = requests.post(
                endpoint,
                data={"upload_preset": upload_preset},
                files={"file": (path.name, file_handle, "image/jpeg")},
                timeout=timeout,
            )
    except requests.RequestException as exc:
        raise ImageHostError(f"Cloudinary upload request failed: {exc}") from exc

    if response.status_code != 200:
        try:
            err_msg = response.json().get("error", {}).get("message", response.text[:200])
        except ValueError:
            err_msg = response.text[:200]
        raise ImageHostError(
            f"Cloudinary upload failed (HTTP {response.status_code}): {err_msg}"
        )

    try:
        data = response.json()
    except ValueError as exc:
        raise ImageHostError("Cloudinary returned an invalid JSON response.") from exc

    secure_url = str(data.get("secure_url", "")).strip()
    if not secure_url:
        raise ImageHostError("Cloudinary response did not include 'secure_url'.")

    logger.info("Image hosted on Cloudinary successfully.")
    return secure_url
