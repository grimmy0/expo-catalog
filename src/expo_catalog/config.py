"""User configuration persistence for the TUI (theme and UI preferences)."""

from __future__ import annotations

import json
import math
import os
import sys
import tempfile
from dataclasses import dataclass
from os import PathLike
from pathlib import Path

__all__ = [
    "CONFIG_ENV_VAR",
    "DEFAULT_DETAIL_RATIO",
    "MAX_DETAIL_RATIO",
    "MIN_DETAIL_RATIO",
    "UserConfig",
    "clamp_detail_ratio",
    "default_config_path",
    "load_config",
    "save_config",
]

CONFIG_ENV_VAR = "EXPO_CATALOG_CONFIG"
"""Environment variable overriding the user configuration file location."""

DEFAULT_DETAIL_RATIO = 0.50
"""Default fraction of available pane height given to the detail panel."""
MIN_DETAIL_RATIO = 0.10
MAX_DETAIL_RATIO = 0.90

_APP_DIR_NAME = "expo-catalog"
_CONFIG_FILENAME = "config.json"


def clamp_detail_ratio(ratio: float) -> float:
    """Clamp a pane split ratio to ``[MIN_DETAIL_RATIO, MAX_DETAIL_RATIO]``."""
    return max(MIN_DETAIL_RATIO, min(MAX_DETAIL_RATIO, ratio))


@dataclass
class UserConfig:
    """Persisted user preferences for :class:`expo_catalog.app.CatalogApp`."""

    theme: str | None = None
    detail_ratio: float | None = None


def default_config_path() -> Path:
    """Return the platform-appropriate path to the user config file.

    Resolution order:

    1. ``$EXPO_CATALOG_CONFIG`` when set and non-empty.
    2. On Windows: ``%APPDATA%/expo-catalog/config.json`` (or ``~/.config/...``).
    3. On POSIX: ``$XDG_CONFIG_HOME/expo-catalog/config.json`` when set; else
       ``~/Library/Application Support/expo-catalog/config.json`` on macOS or
       ``~/.config/expo-catalog/config.json`` on Linux and other Unix systems.
    """
    override = os.environ.get(CONFIG_ENV_VAR, "").strip()
    if override:
        return Path(override)
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA", "").strip()
        base = Path(appdata) if appdata else Path.home() / ".config"
        return base / _APP_DIR_NAME / _CONFIG_FILENAME
    xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    if xdg:
        return Path(xdg) / _APP_DIR_NAME / _CONFIG_FILENAME
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / _APP_DIR_NAME / _CONFIG_FILENAME
    return Path.home() / ".config" / _APP_DIR_NAME / _CONFIG_FILENAME


def _resolve_path(path: str | PathLike[str] | None) -> Path:
    return Path(path) if path is not None else default_config_path()


def _read_raw_dict(path: Path) -> dict[str, object]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def load_config(path: str | PathLike[str] | None = None) -> UserConfig:
    """Read :class:`UserConfig` from ``path``, returning defaults on any error."""
    raw = _read_raw_dict(_resolve_path(path))
    theme_raw = raw.get("theme")
    theme = theme_raw.strip() if isinstance(theme_raw, str) and theme_raw.strip() else None
    ratio_raw = raw.get("detail_ratio")
    detail_ratio: float | None = None
    if isinstance(ratio_raw, int | float) and not isinstance(ratio_raw, bool) and math.isfinite(ratio_raw):
        detail_ratio = clamp_detail_ratio(float(ratio_raw))
    return UserConfig(theme=theme, detail_ratio=detail_ratio)


def save_config(config: UserConfig, path: str | PathLike[str] | None = None) -> bool:
    """Persist ``config`` atomically to ``path``; returns ``False`` on I/O error."""
    target = _resolve_path(path)
    payload = _read_raw_dict(target)
    if config.theme is not None:
        payload["theme"] = config.theme
    else:
        payload.pop("theme", None)
    if config.detail_ratio is not None:
        payload["detail_ratio"] = round(clamp_detail_ratio(config.detail_ratio), 3)
    else:
        payload.pop("detail_ratio", None)
    tmp_path: Path | None = None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=target.parent,
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            json.dump(payload, handle, indent=2, sort_keys=True)
            handle.write("\n")
        os.replace(tmp_path, target)
        return True
    except OSError:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
        return False
