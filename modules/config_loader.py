"""Configuration loader, saver, AI model catalog, and timezone helpers."""

from __future__ import annotations

import copy
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config.yaml"

# Catalog of supported AI providers and selectable models.
# Legacy gemini-2.5-* models are deprecated, so Gemini defaults to gemini-helium.
AI_PROVIDER_PRESETS: dict[str, dict[str, Any]] = {
    "gemini": {
        "label": "Google Gemini (Official SDK)",
        "env_key": "GEMINI_API_KEY",
        "base_url": "",
        "models": [
            "gemini-helium",
            "gemini-4-hydrogen",
            "gemini-4-neon",
            "gemini-4-carbon",
            "gemini-3.5-flash-lite",
            "gemini-3.1-flash-lite",
            "gemma-4-31b-it",
            "gemma-4-26b-a4b-it",
        ],
    },
    "openai": {
        "label": "OpenAI (Chat Completions API)",
        "env_key": "OPENAI_API_KEY",
        "base_url": "https://api.openai.com/v1/chat/completions",
        "models": [
            "gpt-4o-mini",
            "gpt-4o",
            "gpt-4.1-mini",
        ],
    },
    "groq": {
        "label": "Groq (Fast OpenAI-Compatible API)",
        "env_key": "GROQ_API_KEY",
        "base_url": "https://api.groq.com/openai/v1/chat/completions",
        "models": [
            "llama-3.3-70b-versatile",
            "llama-3.1-8b-instant",
        ],
    },
    "openrouter": {
        "label": "OpenRouter (Multi-Model Gateway)",
        "env_key": "OPENROUTER_API_KEY",
        "base_url": "https://openrouter.ai/api/v1/chat/completions",
        "models": [
            "meta-llama/llama-3.3-70b-instruct:free",
            "deepseek/deepseek-chat",
            "openai/gpt-4o-mini",
        ],
    },
    "custom": {
        "label": "Custom OpenAI-Compatible Endpoint",
        "env_key": "CUSTOM_AI_API_KEY",
        "base_url": "",
        "models": [
            "custom-model",
        ],
    },
}

DEFAULT_CONFIG: dict[str, Any] = {
    "platforms": {
        "instagram": True,
        "facebook": True,
        "pinterest": True,
    },
    "language": "English",
    "hashtag_count": 7,
    "timezone": "Asia/Kolkata",
    "dry_run": True,
    "max_posts_per_day": 5,
    "delay_between_posts_seconds": 60,
    "retry_delays_seconds": [30, 60, 120],
    "ai": {
        "provider": "gemini",
        "model": "gemini-helium",
        "custom_base_url": "",
        "temperature": 0.7,
    },
    "gemini_model": "gemini-helium",
    "image": {
        "max_side_px": 1440,
        "max_file_size_mb": 8,
        "instagram_fit_mode": "pad",
        "pad_background_hex": "#FFFFFF",
        "jpeg_quality_start": 92,
    },
    "pinterest": {
        "default_board_id": "",
        "saved_boards": [],
    },
    "api_versions": {
        "meta_graph": "v21.0",
        "pinterest": "v5",
    },
}

ALL_SECRET_NAMES = [
    "GEMINI_API_KEY",
    "META_PAGE_ACCESS_TOKEN",
    "META_PAGE_ID",
    "IG_USER_ID",
    "PINTEREST_ACCESS_TOKEN",
    "PINTEREST_BOARD_ID",
    "CLOUDINARY_CLOUD_NAME",
    "CLOUDINARY_UPLOAD_PRESET",
    "OPENAI_API_KEY",
    "GROQ_API_KEY",
    "OPENROUTER_API_KEY",
    "CUSTOM_AI_API_KEY",
]


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def normalize_config(cfg: dict[str, Any]) -> dict[str, Any]:
    """Ensure required types, ranges, and synced model keys."""
    result = _deep_merge(DEFAULT_CONFIG, cfg)

    ai_cfg = result.setdefault("ai", {})
    provider = str(ai_cfg.get("provider", "gemini")).strip().lower()
    if provider not in AI_PROVIDER_PRESETS:
        provider = "gemini"
    ai_cfg["provider"] = provider

    model_name = str(ai_cfg.get("model") or "").strip()
    gemini_model = str(result.get("gemini_model") or "").strip()
    if not model_name and gemini_model:
        model_name = gemini_model
    if not model_name:
        model_name = AI_PROVIDER_PRESETS[provider]["models"][0]

    # Warn/redirect legacy deprecated Gemini names only when explicitly using Gemini
    ai_cfg["model"] = model_name
    if provider == "gemini":
        result["gemini_model"] = model_name

    # Clamp numeric safety settings
    result["hashtag_count"] = max(1, min(30, int(result.get("hashtag_count", 7))))
    result["max_posts_per_day"] = max(1, min(50, int(result.get("max_posts_per_day", 5))))
    result["delay_between_posts_seconds"] = max(
        0, min(3600, int(result.get("delay_between_posts_seconds", 60)))
    )

    if result.get("language") not in ("English", "Hindi", "Hinglish"):
        result["language"] = "English"

    retries = result.get("retry_delays_seconds")
    if not isinstance(retries, list) or not retries:
        result["retry_delays_seconds"] = [30, 60, 120]
    else:
        result["retry_delays_seconds"] = [max(0, int(x)) for x in retries[:3]]

    fit_mode = str(result["image"].get("instagram_fit_mode", "pad")).lower()
    if fit_mode not in ("pad", "crop"):
        fit_mode = "pad"
    result["image"]["instagram_fit_mode"] = fit_mode

    return result


def load_config(config_path: Path | None = None) -> dict[str, Any]:
    """Load config.yaml merged safely with defaults."""
    path = Path(config_path) if config_path else DEFAULT_CONFIG_PATH
    if not path.exists():
        return copy.deepcopy(DEFAULT_CONFIG)
    raw_text = path.read_text(encoding="utf-8")
    loaded = yaml.safe_load(raw_text) or {}
    if not isinstance(loaded, dict):
        return copy.deepcopy(DEFAULT_CONFIG)
    return normalize_config(loaded)


def save_config(cfg: dict[str, Any], config_path: Path | None = None) -> dict[str, Any]:
    """Normalize and save config.yaml cleanly."""
    path = Path(config_path) if config_path else DEFAULT_CONFIG_PATH
    normalized = normalize_config(cfg)
    path.parent.mkdir(parents=True, exist_ok=True)
    header = (
        "# AUTOMATIONGRAVEDIGGER Configuration\n"
        "# NEVER store API keys or tokens in this file.\n"
        "# Use Environment Variables / GitHub Secrets instead.\n\n"
    )
    yaml_body = yaml.safe_dump(normalized, sort_keys=False, allow_unicode=True)
    tmp_path = path.with_suffix(".yaml.tmp")
    tmp_path.write_text(header + yaml_body, encoding="utf-8")
    os.replace(tmp_path, path)
    return normalized


def get_timezone(tz_name: str | None = None) -> ZoneInfo | timezone:
    """Return a timezone object, falling back to IST (UTC+05:30) if tzdata is missing."""
    name = (tz_name or "Asia/Kolkata").strip()
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError:
        if name == "Asia/Kolkata":
            return timezone(timedelta(hours=5, minutes=30), name="IST")
        return timezone.utc


def now_in_timezone(tz_name: str | None = None) -> datetime:
    """Return the current aware datetime in the configured timezone."""
    return datetime.now(tz=get_timezone(tz_name))


def check_secrets_status() -> dict[str, bool]:
    """Return boolean presence for each secret env var WITHOUT exposing values."""
    return {name: bool(os.getenv(name, "").strip()) for name in ALL_SECRET_NAMES}


def resolve_pinterest_board_id(cfg: dict[str, Any], override_board_id: str = "") -> str:
    """Choose board ID from post override, config default, or PINTEREST_BOARD_ID env var."""
    candidates = [
        (override_board_id or "").strip(),
        str(cfg.get("pinterest", {}).get("default_board_id", "")).strip(),
        os.getenv("PINTEREST_BOARD_ID", "").strip(),
    ]
    for candidate in candidates:
        if candidate:
            return candidate
    return ""
