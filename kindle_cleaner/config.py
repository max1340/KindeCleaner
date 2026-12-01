"""Application settings persistence in %APPDATA%\\KindleCleaner\\settings.json."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

from kindle_cleaner.kindle_device import sanitize_kindle_subdir
from kindle_cleaner.logging_setup import get_logger
from kindle_cleaner.paths import get_app_data_dir
from kindle_cleaner.rules import ALL_RULE_IDS, PROFILE_DEFAULTS, PROFILE_IDS, get_profile_rules

logger = get_logger()

CUSTOMIZABLE_PROFILE_IDS: tuple[str, ...] = ("mild", "normal", "aggressive")


@dataclass
class AppSettings:
    language: str = "ru"
    default_profile: str = "mild"  # "none" | "mild" | "normal" | "aggressive"
    profile_overrides: dict[str, dict[str, bool]] = field(default_factory=dict)
    output_mode: str = "alongside"  # "alongside" | "custom"
    custom_output_dir: str = ""
    keep_uncleaned_copy: bool = False
    auto_close_context_menu: bool = True
    auto_send_to_kindle: bool = False
    kindle_target_folder: str = r"documents\Downloads"
    window_geometry: str = ""
    window_maximized: bool = False
    ui_theme_version: int = 2

    def get_effective_rules(self, profile: str | None = None) -> dict[str, bool]:
        """Return effective rule flags for the specified or default profile."""
        active_profile = profile if profile in PROFILE_IDS else self.default_profile
        if active_profile == "none":
            return get_profile_rules("none")
        return get_profile_rules(active_profile, self.profile_overrides.get(active_profile))

    def resolve_output_dir(self, source_path: Path) -> Path | None:
        """Return custom output directory if configured and valid, else None (alongside source)."""
        cleaned = self.custom_output_dir.strip().strip('"').strip("'")
        if self.output_mode == "custom" and cleaned:
            return Path(cleaned)
        return None


def get_settings_path() -> Path:
    """Return path to settings.json."""
    return get_app_data_dir() / "settings.json"


def _clean_profile_overrides(raw_map: object) -> dict[str, dict[str, bool]]:
    cleaned: dict[str, dict[str, bool]] = {}
    if not isinstance(raw_map, dict):
        return cleaned
    for pid, rule_map in raw_map.items():
        if pid not in CUSTOMIZABLE_PROFILE_IDS or not isinstance(rule_map, dict):
            continue
        defaults = PROFILE_DEFAULTS[pid]
        diff: dict[str, bool] = {}
        for k, v in rule_map.items():
            if k in ALL_RULE_IDS:
                bval = bool(v)
                if bval != defaults.get(k, False):
                    diff[k] = bval
        if diff:
            cleaned[pid] = diff
    return cleaned


def _sanitize_settings(data: dict) -> AppSettings:
    defaults = AppSettings()

    profile = data.get("default_profile", defaults.default_profile)
    if profile not in PROFILE_IDS:
        profile = defaults.default_profile

    output_mode = data.get("output_mode", defaults.output_mode)
    if output_mode not in ("alongside", "custom"):
        output_mode = defaults.output_mode

    if "profile_overrides" in data:
        profile_overrides = _clean_profile_overrides(data.get("profile_overrides"))
    else:
        # Migrate legacy flat rule_overrides onto the saved default profile (or mild)
        raw_legacy = data.get("rule_overrides", {})
        target_pid = profile if profile in CUSTOMIZABLE_PROFILE_IDS else "mild"
        profile_overrides = _clean_profile_overrides({target_pid: raw_legacy})

    custom_dir = str(data.get("custom_output_dir", "") or "").strip().strip('"').strip("'")
    if output_mode == "custom" and not custom_dir:
        output_mode = "alongside"

    window_geometry = str(data.get("window_geometry", "") or "")
    window_maximized = bool(data.get("window_maximized", False))

    try:
        ui_ver = int(data.get("ui_theme_version", 1))
    except (TypeError, ValueError):
        ui_ver = 1

    if ui_ver < 2:
        window_geometry = ""
        window_maximized = False

    kindle_folder = sanitize_kindle_subdir(
        str(data.get("kindle_target_folder", defaults.kindle_target_folder) or defaults.kindle_target_folder)
    )

    return AppSettings(
        language=str(data.get("language", defaults.language) or "ru"),
        default_profile=profile,
        profile_overrides=profile_overrides,
        output_mode=output_mode,
        custom_output_dir=custom_dir,
        keep_uncleaned_copy=bool(data.get("keep_uncleaned_copy", False)),
        auto_close_context_menu=bool(data.get("auto_close_context_menu", True)),
        auto_send_to_kindle=bool(data.get("auto_send_to_kindle", False)),
        kindle_target_folder=kindle_folder,
        window_geometry=window_geometry,
        window_maximized=window_maximized,
        ui_theme_version=2,
    )


def load_settings(path: Path | None = None) -> AppSettings:
    """Load settings from JSON, falling back cleanly to defaults if missing or invalid."""
    target = path or get_settings_path()
    if not target.exists():
        return AppSettings()
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            return _sanitize_settings(raw)
    except Exception as exc:
        logger.warning("Failed to read settings from %s: %s", target, exc)
    return AppSettings()


def save_settings(settings: AppSettings, path: Path | None = None) -> None:
    """Persist settings as formatted UTF-8 JSON."""
    target = path or get_settings_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(asdict(settings), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def reset_settings(path: Path | None = None) -> AppSettings:
    """Reset settings to defaults and save immediately."""
    fresh = AppSettings()
    save_settings(fresh, path=path)
    return fresh
