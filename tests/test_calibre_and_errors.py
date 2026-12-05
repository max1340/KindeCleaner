"""Tests for Calibre discovery precedence, CLI flag construction, and Russian error classification."""

from __future__ import annotations

from pathlib import Path
import sys

from kindle_cleaner import calibre
from kindle_cleaner.converter import _run_ebook_convert, build_calibre_args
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


def test_find_ebook_viewer_and_launch_preview_uses_temp_copy_and_clean_env(monkeypatch, tmp_path: Path) -> None:
    calibre_dir = tmp_path / "Calibre2"
    calibre_dir.mkdir()
    fake_conv = calibre_dir / "ebook-convert.exe"
    fake_viewer = calibre_dir / "ebook-viewer.exe"
    fake_conv.write_text("conv", encoding="utf-8")
    fake_viewer.write_text("viewer", encoding="utf-8")

    assert calibre.find_ebook_viewer(fake_conv) == fake_viewer

    book_src = tmp_path / "Test Book.azw3"
    book_src.write_bytes(b"BOOKMOBI_DATA")

    monkeypatch.setattr(calibre.tempfile, "tempdir", str(tmp_path / "tmp"))
    monkeypatch.setenv("_MEIPASS2", "C:\\fake_mei")
    monkeypatch.setenv("TCL_LIBRARY", "C:\\fake_tcl")

    popen_calls: list[tuple[list[str], dict]] = []

    def _fake_popen(cmd, **kwargs):
        popen_calls.append((cmd, kwargs))

    monkeypatch.setattr(calibre.subprocess, "Popen", _fake_popen)
    ok = calibre.launch_ebook_preview(book_src, ebook_convert_path=fake_conv, use_temp_copy=True)
    assert ok is True
    assert len(popen_calls) == 1
    cmd, kwargs = popen_calls[0]
    assert cmd[0] == str(fake_viewer)
    staged_path = Path(cmd[1])
    assert staged_path.resolve() != book_src.resolve()
    assert staged_path.read_bytes() == b"BOOKMOBI_DATA"
    assert "_MEIPASS2" not in kwargs["env"]
    assert "TCL_LIBRARY" not in kwargs["env"]


def test_run_ebook_convert_does_not_deadlock_on_large_output(tmp_path: Path) -> None:
    _run_ebook_convert(
        Path(sys.executable),
        ["-c", "print('x' * 200000)"],
        tmp_path / "dummy.fb2",
    )
