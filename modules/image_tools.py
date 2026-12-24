"""Image validation, PNG-to-JPG conversion, resizing, aspect-ratio fit, and size limits."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from PIL import Image, ImageColor, ImageOps

ALLOWED_EXTENSIONS = {".jpg", ".jpeg", ".png"}
ALLOWED_FORMATS = {"JPEG", "PNG"}

IG_MIN_RATIO = 4.0 / 5.0   # 0.80 (portrait 4:5)
IG_MAX_RATIO = 1.91        # 1.91 (landscape 1.91:1)


class ImageValidationError(ValueError):
    """Raised when an uploaded image does not meet format or safety checks."""


def compute_file_sha256(image_path: str | Path) -> str:
    """Compute SHA-256 hash of an image file for duplicate detection."""
    path = Path(image_path)
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _parse_rgb_color(hex_color: str) -> tuple[int, int, int]:
    try:
        rgb = ImageColor.getrgb(hex_color)
        if len(rgb) >= 3:
            return int(rgb[0]), int(rgb[1]), int(rgb[2])
    except ValueError:
        pass
    return (255, 255, 255)


def _flatten_to_rgb(img: Image.Image, background_rgb: tuple[int, int, int]) -> Image.Image:
    """Convert PNG/palette/alpha images safely onto a solid RGB background."""
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        canvas = Image.new("RGB", rgba.size, background_rgb)
        canvas.paste(rgba, mask=rgba.split()[3])
        return canvas
    if img.mode != "RGB":
        return img.convert("RGB")
    return img


def _fit_aspect_ratio(
    img: Image.Image,
    min_ratio: float,
    max_ratio: float,
    fit_mode: str,
    background_rgb: tuple[int, int, int],
) -> tuple[Image.Image, bool]:
    """Adjust image dimensions so width/height sits within [min_ratio, max_ratio]."""
    width, height = img.size
    ratio = width / float(height)
    if min_ratio <= ratio <= max_ratio:
        return img, False

    target_ratio = min_ratio if ratio < min_ratio else max_ratio

    if fit_mode == "crop":
        if ratio < target_ratio:
            # Too tall -> crop top and bottom
            new_height = max(1, int(round(width / target_ratio)))
            top = max(0, (height - new_height) // 2)
            return img.crop((0, top, width, top + new_height)), True
        # Too wide -> crop left and right
        new_width = max(1, int(round(height * target_ratio)))
        left = max(0, (width - new_width) // 2)
        return img.crop((left, 0, left + new_width, height)), True

    # Default: "pad" with solid background so product/text is never cut off
    if ratio < target_ratio:
        # Too tall -> add left/right padding
        new_width = max(width, int(round(height * target_ratio)))
        canvas = Image.new("RGB", (new_width, height), background_rgb)
        offset_x = (new_width - width) // 2
        canvas.paste(img, (offset_x, 0))
        return canvas, True

    # Too wide -> add top/bottom padding
    new_height = max(height, int(round(width / target_ratio)))
    canvas = Image.new("RGB", (width, new_height), background_rgb)
    offset_y = (new_height - height) // 2
    canvas.paste(img, (0, offset_y))
    return canvas, True


def _resize_longest_side(img: Image.Image, max_side_px: int) -> tuple[Image.Image, bool]:
    """Downscale image proportionally so its longest side is at most max_side_px."""
    width, height = img.size
    longest = max(width, height)
    if longest <= max_side_px:
        return img, False
    scale = max_side_px / float(longest)
    new_size = (max(1, int(round(width * scale))), max(1, int(round(height * scale))))
    return img.resize(new_size, Image.Resampling.LANCZOS), True


def _save_jpeg_under_limit(
    img: Image.Image,
    output_path: Path,
    max_bytes: int,
    quality_start: int = 92,
) -> int:
    """Save JPEG under max_bytes by stepping quality down, then resizing if needed."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    qualities = [q for q in (quality_start, 88, 82, 76, 70, 64, 58, 50) if q <= quality_start]
    if not qualities:
        qualities = [85, 75, 65, 55, 45]

    working = img
    for _scale_attempt in range(4):
        for quality in qualities:
            working.save(
                output_path,
                format="JPEG",
                quality=quality,
                optimize=True,
                progressive=True,
            )
            size_bytes = output_path.stat().st_size
            if size_bytes <= max_bytes:
                return size_bytes
        # Still too large: shrink dimensions by 15% and retry
        new_w = max(1, int(round(working.width * 0.85)))
        new_h = max(1, int(round(working.height * 0.85)))
        working = working.resize((new_w, new_h), Image.Resampling.LANCZOS)

    final_size = output_path.stat().st_size
    if final_size > max_bytes:
        raise ImageValidationError(
            f"Could not compress image under {max_bytes / (1024 * 1024):.1f} MB "
            f"(final size: {final_size / (1024 * 1024):.2f} MB)."
        )
    return final_size


def validate_and_process_image(
    input_path: str | Path,
    output_path: str | Path | None = None,
    *,
    enforce_instagram_ratio: bool = True,
    image_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate JPG/PNG input, convert to JPG, fit aspect ratio, resize, and limit to 8 MB.

    Returns a dictionary describing the processed image path and dimensions.
    """
    src = Path(input_path)
    if not src.exists():
        raise ImageValidationError(f"Image file not found: {src}")

    if src.suffix.lower() not in ALLOWED_EXTENSIONS:
        raise ImageValidationError(
            f"Unsupported image extension '{src.suffix}'. Only JPG and PNG are allowed."
        )

    cfg = image_config or {}
    max_side_px = int(cfg.get("max_side_px", 1440))
    max_file_size_mb = float(cfg.get("max_file_size_mb", 8))
    max_bytes = int(max_file_size_mb * 1024 * 1024)
    fit_mode = str(cfg.get("instagram_fit_mode", "pad")).lower()
    bg_rgb = _parse_rgb_color(str(cfg.get("pad_background_hex", "#FFFFFF")))
    quality_start = int(cfg.get("jpeg_quality_start", 92))

    try:
        with Image.open(src) as opened:
            detected_format = (opened.format or "").upper()
            if detected_format not in ALLOWED_FORMATS:
                raise ImageValidationError(
                    f"Unsupported image content format '{detected_format}'. Only JPG and PNG are allowed."
                )
            transposed = ImageOps.exif_transpose(opened)
            img = _flatten_to_rgb(transposed, bg_rgb)
    except ImageValidationError:
        raise
    except Exception as exc:
        raise ImageValidationError(f"Could not read image '{src.name}': {exc}") from exc

    original_size = img.size
    ratio_adjusted = False
    if enforce_instagram_ratio:
        img, ratio_adjusted = _fit_aspect_ratio(
            img,
            min_ratio=IG_MIN_RATIO,
            max_ratio=IG_MAX_RATIO,
            fit_mode=fit_mode,
            background_rgb=bg_rgb,
        )

    img, resized = _resize_longest_side(img, max_side_px=max_side_px)

    if output_path is None:
        processed_dir = src.parent / "processed"
        suffix_tag = "ig" if enforce_instagram_ratio else "pin"
        dest = processed_dir / f"{src.stem}_{suffix_tag}.jpg"
    else:
        dest = Path(output_path)

    file_size_bytes = _save_jpeg_under_limit(
        img,
        dest,
        max_bytes=max_bytes,
        quality_start=quality_start,
    )

    return {
        "source_path": str(src),
        "processed_path": str(dest),
        "original_format": detected_format,
        "original_width": original_size[0],
        "original_height": original_size[1],
        "width": img.width,
        "height": img.height,
        "aspect_ratio": round(img.width / float(img.height), 3),
        "ratio_adjusted": ratio_adjusted,
        "resized": resized,
        "file_size_bytes": file_size_bytes,
        "file_size_mb": round(file_size_bytes / (1024 * 1024), 2),
    }
