"""Tests for user configuration persistence (expo_catalog.config)."""

from __future__ import annotations

import json
from pathlib import Path

from expo_catalog import config


def test_default_config_path_uses_env_override(monkeypatch, tmp_path: Path):
    custom = tmp_path / "custom.json"
    monkeypatch.setenv(config.CONFIG_ENV_VAR, str(custom))
    assert config.default_config_path() == custom


def test_default_config_path_uses_xdg_on_posix(monkeypatch, tmp_path: Path):
    monkeypatch.delenv(config.CONFIG_ENV_VAR, raising=False)
    monkeypatch.setattr(config.sys, "platform", "linux")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert config.default_config_path() == tmp_path / "expo-catalog" / "config.json"


def test_default_config_path_platform_fallbacks(monkeypatch, tmp_path: Path):
    monkeypatch.delenv(config.CONFIG_ENV_VAR, raising=False)
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)

    monkeypatch.setattr(config.sys, "platform", "linux")
    assert config.default_config_path() == tmp_path / ".config" / "expo-catalog" / "config.json"

    monkeypatch.setattr(config.sys, "platform", "darwin")
    assert config.default_config_path() == tmp_path / "Library" / "Application Support" / "expo-catalog" / "config.json"

    monkeypatch.setattr(config.sys, "platform", "win32")
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData"))
    assert config.default_config_path() == tmp_path / "AppData" / "expo-catalog" / "config.json"


def test_load_and_save_round_trip(tmp_path: Path):
    cfg_path = tmp_path / "nested" / "config.json"
    assert config.load_config(cfg_path) == config.UserConfig(theme=None, detail_ratio=None)

    assert config.save_config(config.UserConfig(theme="nord", detail_ratio=0.65), cfg_path) is True
    assert cfg_path.is_file()
    assert config.load_config(cfg_path) == config.UserConfig(theme="nord", detail_ratio=0.65)

    # Unknown keys already in the file are preserved on update.
    raw = json.loads(cfg_path.read_text(encoding="utf-8"))
    raw["future_key"] = 42
    cfg_path.write_text(json.dumps(raw), encoding="utf-8")

    assert config.save_config(config.UserConfig(theme="gruvbox", detail_ratio=0.72), cfg_path) is True
    updated = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert updated == {"detail_ratio": 0.72, "future_key": 42, "theme": "gruvbox"}


def test_load_config_tolerates_corrupt_or_wrong_type(tmp_path: Path):
    cfg_path = tmp_path / "config.json"

    cfg_path.write_text("{not valid json", encoding="utf-8")
    assert config.load_config(cfg_path) == config.UserConfig(theme=None, detail_ratio=None)

    cfg_path.write_text('["not", "an", "object"]', encoding="utf-8")
    assert config.load_config(cfg_path) == config.UserConfig(theme=None, detail_ratio=None)

    cfg_path.write_text('{"theme": 123, "detail_ratio": "big"}', encoding="utf-8")
    assert config.load_config(cfg_path) == config.UserConfig(theme=None, detail_ratio=None)

    cfg_path.write_text('{"theme": "   ", "detail_ratio": true}', encoding="utf-8")
    assert config.load_config(cfg_path) == config.UserConfig(theme=None, detail_ratio=None)

    # Out-of-bounds numeric detail_ratio values are clamped safely.
    cfg_path.write_text('{"detail_ratio": 5.0}', encoding="utf-8")
    assert config.load_config(cfg_path).detail_ratio == config.MAX_DETAIL_RATIO

    cfg_path.write_text('{"detail_ratio": -1}', encoding="utf-8")
    assert config.load_config(cfg_path).detail_ratio == config.MIN_DETAIL_RATIO


def test_save_config_tolerates_unwritable_path(tmp_path: Path):
    # A file where a parent directory would need to be created triggers OSError.
    blocker = tmp_path / "blocker"
    blocker.write_text("x", encoding="utf-8")
    assert config.save_config(config.UserConfig(theme="nord"), blocker / "config.json") is False
