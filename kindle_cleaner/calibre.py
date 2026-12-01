"""Calibre discovery (PATH -> standard folders -> Registry -> app dir) and metadata probing."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

from kindle_cleaner.errors import classify_calibre_error
from kindle_cleaner.logging_setup import get_logger
from kindle_cleaner.metadata import BookMetadata
from kindle_cleaner.paths import get_executable_dir

logger = get_logger()

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)


def _registry_calibre_candidates() -> list[Path]:
    """Query Windows Registry for installed Calibre paths without failing on non-Windows."""
    candidates: list[Path] = []
    try:
        import winreg
    except ImportError:
        return candidates

    reg_queries = [
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Calibre", ""),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Calibre", "InstallLocation"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Calibre", ""),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Calibre", "InstallLocation"),
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Calibre", ""),
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Calibre", "InstallLocation"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\calibre.exe", ""),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\ebook-convert.exe", ""),
    ]

    for root, subkey, value_name in reg_queries:
        try:
            with winreg.OpenKey(root, subkey) as key:
                val, _ = winreg.QueryValueEx(key, value_name)
                if isinstance(val, str) and val.strip():
                    p = Path(val.strip().strip('"'))
                    if p.suffix.lower() == ".exe":
                        candidates.append(p.parent / "ebook-convert.exe")
                    else:
                        candidates.append(p / "ebook-convert.exe")
        except OSError:
            continue

    # Also scan Uninstall keys for Calibre InstallLocation
    uninstall_roots = [
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
    ]
    for root, subkey in uninstall_roots:
        try:
            with winreg.OpenKey(root, subkey) as uninstall_key:
                count = winreg.QueryInfoKey(uninstall_key)[0]
                for idx in range(count):
                    try:
                        child_name = winreg.EnumKey(uninstall_key, idx)
                        with winreg.OpenKey(uninstall_key, child_name) as item:
                            display_name, _ = winreg.QueryValueEx(item, "DisplayName")
                            if isinstance(display_name, str) and "calibre" in display_name.lower():
                                loc, _ = winreg.QueryValueEx(item, "InstallLocation")
                                if isinstance(loc, str) and loc.strip():
                                    candidates.append(Path(loc.strip().strip('"')) / "ebook-convert.exe")
                    except OSError:
                        continue
        except OSError:
            continue

    return candidates


def find_ebook_convert(app_dir: Path | None = None) -> Path | None:
    """Locate ebook-convert.exe strictly in order:
    1. PATH
    2. C:\\Program Files\\Calibre2\\
    3. C:\\Program Files (x86)\\Calibre2\\
    4. Windows Registry
    5. Directory next to the application
    6. Per-user / portable Calibre folders
    """
    # 1. PATH
    from_path = shutil.which("ebook-convert") or shutil.which("ebook-convert.exe")
    if from_path:
        p = Path(from_path)
        if p.is_file():
            return p

    # 2. C:\Program Files\Calibre2\
    pf64 = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Calibre2" / "ebook-convert.exe"
    if pf64.is_file():
        return pf64

    # 3. C:\Program Files (x86)\Calibre2\
    pf86 = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Calibre2" / "ebook-convert.exe"
    if pf86.is_file():
        return pf86

    # 4. Windows Registry
    for reg_candidate in _registry_calibre_candidates():
        if reg_candidate.is_file():
            return reg_candidate

    # 5. Folder next to the program
    base_dir = app_dir or get_executable_dir()
    for local_candidate in (
        base_dir / "ebook-convert.exe",
        base_dir / "calibre" / "ebook-convert.exe",
        base_dir / "Calibre2" / "ebook-convert.exe",
    ):
        if local_candidate.is_file():
            return local_candidate

    # 6. Per-user / portable Calibre locations
    local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
    user_profile = os.environ.get("USERPROFILE", "").strip()
    extra_candidates: list[Path] = []
    if local_app_data:
        lad = Path(local_app_data)
        extra_candidates.extend(
            [
                lad / "Calibre2" / "ebook-convert.exe",
                lad / "Programs" / "Calibre2" / "ebook-convert.exe",
                lad / "KindleCleaner" / "Calibre Portable" / "Calibre" / "ebook-convert.exe",
            ]
        )
    if user_profile:
        extra_candidates.append(Path(user_profile) / "Calibre Portable" / "Calibre" / "ebook-convert.exe")
    for extra in extra_candidates:
        if extra.is_file():
            return extra

    return None


def find_ebook_meta(ebook_convert_path: Path) -> Path | None:
    """Find sibling ebook-meta.exe next to ebook-convert.exe."""
    candidate = ebook_convert_path.parent / "ebook-meta.exe"
    if candidate.is_file():
        return candidate
    from_path = shutil.which("ebook-meta")
    return Path(from_path) if from_path else None


def probe_metadata(
    ebook_meta_path: Path | None,
    source_path: Path,
    tmp_dir: Path,
) -> BookMetadata:
    """Read title, author, and cover availability using ebook-meta without modifying source."""
    meta = BookMetadata()
    if ebook_meta_path is None or not ebook_meta_path.is_file():
        return meta

    cover_probe = tmp_dir / "_probe_cover.jpg"
    cmd = [
        str(ebook_meta_path),
        str(source_path),
        f"--get-cover={cover_probe}",
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
            creationflags=CREATE_NO_WINDOW,
        )
        output = (proc.stdout or "") + "\n" + (proc.stderr or "")
        for line in output.splitlines():
            if ":" not in line:
                continue
            key, val = line.split(":", 1)
            key_l = key.strip().lower()
            val_s = val.strip()
            if key_l in ("title", "название"):
                meta.title = val_s
            elif key_l in ("author(s)", "authors", "автор(ы)", "авторы"):
                # Calibre outputs "Unknown" / "Неизвестный" when empty
                if val_s.lower() not in ("unknown", "неизвестный", "неизвестен", ""):
                    meta.authors = val_s.split("[", 1)[0].strip()
        meta.has_cover = cover_probe.is_file() and cover_probe.stat().st_size > 100
    except Exception as exc:
        logger.debug("ebook-meta probe failed for %s: %s", source_path, exc)
    finally:
        if cover_probe.exists():
            try:
                cover_probe.unlink()
            except OSError:
                pass

    return meta


def write_ebook_metadata(
    ebook_meta_path: Path,
    ebook_path: Path,
    *,
    title: str,
    authors: str,
    cover_path: Path | None = None,
) -> None:
    """Write title, authors, and optional cover into an existing e-book via ebook-meta.exe."""
    cmd = [
        str(ebook_meta_path),
        str(ebook_path),
        f"--title={title}",
        f"--authors={authors}",
    ]
    if cover_path is not None and cover_path.is_file():
        cmd.append(f"--cover={cover_path}")

    logger.info("Updating metadata with ebook-meta: %s", " ".join(cmd))
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        creationflags=CREATE_NO_WINDOW,
    )
    if proc.returncode != 0:
        output = (proc.stdout or "") + "\n" + (proc.stderr or "")
        logger.error("ebook-meta failed (code %s) for %s:\n%s", proc.returncode, ebook_path, output)
        raise classify_calibre_error(proc.returncode or 1, output, ebook_path)
