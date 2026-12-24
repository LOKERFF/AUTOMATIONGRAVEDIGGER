"""Logging helpers with automatic secret masking for AUTOMATIONGRAVEDIGGER."""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
LOG_FILE = PROJECT_ROOT / "logs" / "app.log"

_SENSITIVE_KEY_PARTS = (
    "token",
    "secret",
    "password",
    "authorization",
    "api_key",
    "apikey",
    "upload_preset",
    "client_secret",
    "access_key",
)

_LOGGER_NAME = "automationgravedigger"


def mask_secret(value: str | None) -> str:
    """Return a safe masked placeholder without exposing any part of a secret."""
    if not value:
        return ""
    return "***MASKED***"


def sanitize_data(obj: Any) -> Any:
    """Recursively mask sensitive fields in dicts/lists before logging."""
    if isinstance(obj, dict):
        cleaned: dict[str, Any] = {}
        for key, val in obj.items():
            key_lower = str(key).lower()
            if any(part in key_lower for part in _SENSITIVE_KEY_PARTS):
                cleaned[key] = mask_secret(str(val)) if val else ""
            else:
                cleaned[key] = sanitize_data(val)
        return cleaned
    if isinstance(obj, list):
        return [sanitize_data(item) for item in obj]
    return obj


def format_for_log(obj: Any) -> str:
    """Serialize a dict or object safely with secrets masked."""
    return json.dumps(sanitize_data(obj), ensure_ascii=False, indent=2)


def get_logger(log_path: Path | None = None) -> logging.Logger:
    """Create or return the shared console + file logger."""
    logger = logging.getLogger(_LOGGER_NAME)
    if logger.handlers:
        return logger

    target_log = Path(log_path) if log_path else LOG_FILE
    target_log.parent.mkdir(parents=True, exist_ok=True)

    logger.setLevel(logging.INFO)
    logger.propagate = False

    formatter = logging.Formatter(
        fmt="%(asctime)s | %(levelname)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    file_handler = logging.FileHandler(target_log, encoding="utf-8")
    file_handler.setLevel(logging.INFO)
    file_handler.setFormatter(formatter)

    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(logging.INFO)
    console_handler.setFormatter(formatter)

    logger.addHandler(file_handler)
    logger.addHandler(console_handler)
    return logger


def read_recent_logs(max_lines: int = 200, log_path: Path | None = None) -> str:
    """Read the last max_lines from logs/app.log for the Streamlit dashboard."""
    target_log = Path(log_path) if log_path else LOG_FILE
    if not target_log.exists():
        return "No log entries yet."
    try:
        lines = target_log.read_text(encoding="utf-8", errors="replace").splitlines()
        if not lines:
            return "No log entries yet."
        return "\n".join(lines[-max_lines:])
    except OSError as exc:
        return f"Unable to read log file: {exc}"
