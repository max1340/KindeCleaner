"""Tests for path handling, unique naming, Cyrillic/long paths, metadata parsing, and cover generation."""

from __future__ import annotations

import ctypes
import os
from pathlib import Path

from kindle_cleaner.metadata import generate_fallback_cover, parse_author_title_from_filename
from kindle_cleaner.paths import (
    MAX_SAFE_WINDOWS_PATH,
    build_named_output_path,
    build_unique_output_path,
    get_format_label,
    is_azw3_file,
    is_supported_file,
    reveal_in_explorer,
)


def test_supported_and_azw3_guards() -> None:
    assert is_supported_file(Path("книга.fb2"))
    assert is_supported_file(Path("archive.fb2.zip"))
    assert is_supported_file(Path("документ.pdf"))
    assert not is_supported_file(Path("уже.azw3"))
    assert is_azw3_file(Path("уже.AZW3"))
    assert not is_supported_file(Path("вирус.exe"))
    assert get_format_label(Path("book.fb2.zip")) == "FB2"


def test_unique_output_path_never_overwrites(tmp_path: Path) -> None:
    src = tmp_path / "Книга с пробелами.fb2"
    src.write_text("dummy", encoding="utf-8")

    out1 = build_unique_output_path(src)
    assert out1 == tmp_path / "Книга с пробелами.azw3"
    out1.write_text("existing", encoding="utf-8")

    out2 = build_unique_output_path(src)
    assert out2 == tmp_path / "Книга с пробелами (1).azw3"
    out2.write_text("existing2", encoding="utf-8")

    out3 = build_unique_output_path(src)
    assert out3 == tmp_path / "Книга с пробелами (2).azw3"

    # overwrite=True must target exact clean path without creating (1)/(2) copies
    out_overwrite = build_named_output_path(src, None, overwrite=True)
    assert out_overwrite == tmp_path / "Книга с пробелами.azw3"


def test_long_filename_is_clamped_safely(tmp_path: Path) -> None:
    long_name = "Очень_длинное_название_" * 15 + ".epub"
    src = tmp_path / long_name
    out = build_unique_output_path(src)
    assert len(str(out)) <= MAX_SAFE_WINDOWS_PATH
    assert out.suffix == ".azw3"


def test_parse_author_title_from_filename() -> None:
    author, title = parse_author_title_from_filename(Path("Фёдор Достоевский - Преступление и наказание.fb2"))
    assert author == "Фёдор Достоевский"
    assert title == "Преступление и наказание"

    author2, title2 = parse_author_title_from_filename(Path("просто_книга_без_автора.epub"))
    assert author2 is None
    assert title2 == "просто книга без автора"


def test_generate_fallback_cover(tmp_path: Path) -> None:
    cover = generate_fallback_cover("Мастер и Маргарита", "Михаил Булгаков", tmp_path / "cover.png")
    assert cover.is_file()
    assert cover.stat().st_size > 1000


def test_reveal_in_explorer_handles_spaces_commas_and_missing_file(tmp_path: Path, monkeypatch) -> None:
    target = tmp_path / "Толстой, Лев — Война и мир (4).azw3"
    target.write_bytes(b"AZW3")
    resolved = Path(os.path.normpath(str(target.resolve())))

    # 1. Native SHOpenFolderAndSelectItems receives valid non-null 64-bit PIDL
    sh_calls: list[tuple[int, int, object, int]] = []
    monkeypatch.setattr(
        ctypes.windll.shell32,
        "SHOpenFolderAndSelectItems",
        lambda pidl, cidl, apidl, flags: sh_calls.append((pidl, cidl, apidl, flags)) or 0,
    )
    assert reveal_in_explorer(target) is True
    assert len(sh_calls) == 1
    assert sh_calls[0][0] not in (0, None)

    # 2. If SHOpenFolderAndSelectItems fails, fallback uses explorer.exe /select,"<path>" string
    monkeypatch.setattr(ctypes.windll.shell32, "SHOpenFolderAndSelectItems", lambda *_a: -1)
    popen_calls: list[object] = []
    monkeypatch.setattr("kindle_cleaner.paths.subprocess.Popen", lambda cmd, **_kw: popen_calls.append(cmd))
    assert reveal_in_explorer(target) is True
    assert popen_calls == [f'explorer.exe /select,"{resolved}"']

    # 3. Missing file with existing parent opens parent folder via os.startfile
    missing = tmp_path / "missing.azw3"
    startfile_calls: list[str] = []
    monkeypatch.setattr("kindle_cleaner.paths.os.startfile", lambda p: startfile_calls.append(p))
    assert reveal_in_explorer(missing) is True
    assert startfile_calls == [os.path.normpath(str(tmp_path.resolve()))]
