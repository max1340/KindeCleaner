"""Tests for AppSettings defaults, migration, and locked calm light palette."""

from __future__ import annotations

import json
from pathlib import Path

import kindle_cleaner.gui.theme as theme_mod
from kindle_cleaner.config import AppSettings, load_settings, save_settings
from kindle_cleaner.gui.theme import LIGHT_PALETTE


def test_default_settings_use_calm_light_theme(tmp_path: Path) -> None:
    cfg = load_settings(tmp_path / "missing.json")
    assert not hasattr(cfg, "theme")
    assert cfg.default_profile == "mild"
    assert cfg.profile_overrides == {}
    assert cfg.output_mode == "alongside"
    assert cfg.custom_output_dir == ""
    assert cfg.keep_uncleaned_copy is False
    assert cfg.auto_close_context_menu is True
    assert cfg.auto_send_to_kindle is False
    assert cfg.kindle_target_folder == r"documents\Downloads"
    assert cfg.window_maximized is False
    assert cfg.ui_theme_version == 2


def test_v1_and_legacy_theme_settings_migrate_cleanly(tmp_path: Path) -> None:
    cfg_path = tmp_path / "settings.json"
    cfg_path.write_text(
        json.dumps(
            {
                "theme": "dark",
                "default_profile": "normal",
                "rule_overrides": {"pdf_clean_headers": True, "unwrap_lines": False},
                "window_geometry": "1560x1018+796+303",
                "keep_uncleaned_copy": True,
            }
        ),
        encoding="utf-8",
    )
    migrated = load_settings(cfg_path)
    assert not hasattr(migrated, "theme")
    assert migrated.window_geometry == ""
    assert migrated.window_maximized is False
    assert migrated.ui_theme_version == 2
    assert migrated.default_profile == "normal"
    assert migrated.keep_uncleaned_copy is True
    # Legacy rule_overrides migrated cleanly to normal profile only
    assert migrated.profile_overrides == {
        "normal": {"pdf_clean_headers": True, "unwrap_lines": False}
    }
    assert migrated.get_effective_rules("normal")["pdf_clean_headers"] is True
    assert migrated.get_effective_rules("mild")["pdf_clean_headers"] is False

    # Subsequent v2 saves preserve user choices and omit legacy theme
    migrated.window_maximized = True
    save_settings(migrated, cfg_path)
    raw = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert "theme" not in raw

    reloaded = load_settings(cfg_path)
    assert reloaded.window_maximized is True
    assert reloaded.ui_theme_version == 2


def test_only_light_palette_exists() -> None:
    assert LIGHT_PALETTE.mode == "light"
    assert LIGHT_PALETTE.seg_selected == "#3A3A37"
    assert LIGHT_PALETTE.seg_selected_text == "#FFFFFF"
    assert LIGHT_PALETTE.seg_text == "#222220"
    assert LIGHT_PALETTE.input_bg == "#FFFFFF"
    assert not hasattr(theme_mod, "DARK_PALETTE")
    assert not hasattr(theme_mod, "detect_windows_theme")
