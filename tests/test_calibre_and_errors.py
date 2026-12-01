"""Tests for Calibre discovery precedence, CLI flag construction, and Russian error classification."""

from __future__ import annotations

from pathlib import Path

from kindle_cleaner import calibre
from kindle_cleaner.converter import build_calibre_args
from kindle_cleaner.errors import (
    AccessDeniedError,
    CorruptFileError,
    DiskSpaceError,
    DrmProtectedError,
    classify_calibre_error,
)
from kindle_cleaner.rules import get_profile_rules, write_search_replace_file


def test_find_ebook_convert_respects_order(monkeypatch, tmp_path: Path) -> None:
    # 1. PATH wins first
    path_exe = tmp_path / "path_calibre" / "ebook-convert.exe"
    path_exe.parent.mkdir(parents=True)
    path_exe.write_text("exe", encoding="utf-8")

    monkeypatch.setattr(calibre.shutil, "which", lambda name: str(path_exe) if "ebook-convert" in name else None)
    assert calibre.find_ebook_convert(app_dir=tmp_path) == path_exe

    # 2. Fallback to app_dir when PATH, Program Files, Registry all miss
    monkeypatch.setattr(calibre.shutil, "which", lambda _name: None)
    monkeypatch.setattr(calibre, "_registry_calibre_candidates", lambda: [])
    monkeypatch.setenv("ProgramFiles", str(tmp_path / "no_pf64"))
    monkeypatch.setenv("ProgramFiles(x86)", str(tmp_path / "no_pf86"))

    local_exe = tmp_path / "ebook-convert.exe"
    local_exe.write_text("exe", encoding="utf-8")
    assert calibre.find_ebook_convert(app_dir=tmp_path) == local_exe


def test_build_calibre_args_profiles_and_pdf() -> None:
    rules_normal = get_profile_rules("normal")
    args_epub = build_calibre_args(
        Path("book.fb2"),
        Path("book.azw3"),
        ".fb2",
        rules_normal,
        "normal",
    )
    assert "--enable-heuristics" in args_epub
    assert "--html-unwrap-factor=0.65" in args_epub
    assert "--filter-css=font-family,color,background-color,font-size" in args_epub
    assert "--embed-all-fonts" not in args_epub
    assert "--insert-blank-line" not in args_epub
    assert "--pdf-engine=calibre" not in args_epub

    rules_agg = get_profile_rules("aggressive")
    args_pdf = build_calibre_args(
        Path("scan.pdf"),
        Path("scan.azw3"),
        ".pdf",
        rules_agg,
        "aggressive",
    )
    assert "--pdf-engine=calibre" in args_pdf
    assert "--pdf-header-skip=-1" in args_pdf
    assert "--pdf-footer-skip=-1" in args_pdf
    assert "--unwrap-factor=0.45" in args_pdf
    assert "--remove-first-image" in args_pdf


def test_write_search_replace_file(tmp_path: Path) -> None:
    rules = get_profile_rules("mild")
    sr_path = write_search_replace_file(rules, tmp_path / "sr.txt")
    assert sr_path is not None
    lines = sr_path.read_text(encoding="utf-8").splitlines()
    # Must contain alternating pattern/replacement pairs
    assert len(lines) >= 2
    assert len(lines) % 2 == 0


def test_error_classification_russian_messages() -> None:
    assert isinstance(classify_calibre_error(1, "DRMError: book is locked with DRM"), DrmProtectedError)
    assert isinstance(classify_calibre_error(1, "OSError: [Errno 28] No space left on device"), DiskSpaceError)
    assert isinstance(classify_calibre_error(1, "PermissionError: [WinError 5] Access is denied"), AccessDeniedError)
    assert isinstance(classify_calibre_error(1, "zipfile.BadZipFile: File is not a zip file"), CorruptFileError)
