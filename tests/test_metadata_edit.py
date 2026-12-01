"""Tests for safe book naming, custom metadata conversion, and post-conversion editing."""

from __future__ import annotations

from pathlib import Path
import pytest

from kindle_cleaner.calibre import find_ebook_convert, find_ebook_meta, probe_metadata
from kindle_cleaner.converter import convert_book, update_converted_book_metadata
from kindle_cleaner.paths import (
    build_named_output_path,
    compose_book_stem,
    sanitize_filename_stem,
)

CALIBRE_EXE = find_ebook_convert()


def test_sanitize_and_compose_book_stem() -> None:
    assert sanitize_filename_stem('Книга: "Часть 1"? / Тест*') == "Книга Часть 1 Тест"
    assert sanitize_filename_stem("...") == "Книга"
    assert compose_book_stem("Рэй Брэдбери", "451 градус по Фаренгейту") == "Рэй Брэдбери - 451 градус по Фаренгейту"
    assert compose_book_stem("", "Название без автора") == "Название без автора"


def test_build_named_output_path_in_place_rename(tmp_path: Path) -> None:
    src = tmp_path / "book.txt"
    existing = tmp_path / "Автор - Книга.azw3"
    existing.write_bytes(b"azw3")

    # Without exclude_existing, avoids collision with (1)
    p1 = build_named_output_path(src, "Автор - Книга")
    assert p1 == tmp_path / "Автор - Книга (1).azw3"

    # With exclude_existing pointing to same path, keeps original path
    p2 = build_named_output_path(src, "Автор - Книга", exclude_existing=existing)
    assert p2 == existing


@pytest.mark.skipif(CALIBRE_EXE is None, reason="Calibre ebook-convert.exe not installed")
def test_custom_metadata_on_convert_and_post_edit(tmp_path: Path) -> None:
    src = tmp_path / "непонятное_имя_файла_123.txt"
    src.write_text("Глава 1\n\nПростой текст для проверки метаданных.\n", encoding="utf-8")

    # 1. Convert with custom title, author, and custom output stem
    res = convert_book(
        src,
        profile="mild",
        ebook_convert_path=CALIBRE_EXE,
        custom_title="451 градус по Фаренгейту",
        custom_author="Рэй Брэдбери",
        custom_output_stem="Рэй Брэдбери - 451 градус по Фаренгейту",
    )
    assert res.output_path.name == "Рэй Брэдбери - 451 градус по Фаренгейту.azw3"
    assert res.output_path.is_file()

    meta_exe = find_ebook_meta(CALIBRE_EXE)
    probed = probe_metadata(meta_exe, res.output_path, tmp_path)
    assert probed.title == "451 градус по Фаренгейту"
    assert "Рэй Брэдбери" in probed.authors

    # 2. Update metadata and rename .azw3 after conversion
    old_path = res.output_path
    updated = update_converted_book_metadata(
        source_path=src,
        output_path=old_path,
        title="Вино из одуванчиков",
        authors="Рэй Брэдбери",
        had_source_cover=res.had_source_cover,
        rename_file=True,
        ebook_convert_path=CALIBRE_EXE,
    )
    assert not old_path.exists()
    assert updated.output_path.name == "Рэй Брэдбери - Вино из одуванчиков.azw3"
    assert updated.output_path.is_file()

    probed2 = probe_metadata(meta_exe, updated.output_path, tmp_path)
    assert probed2.title == "Вино из одуванчиков"
    assert "Рэй Брэдбери" in probed2.authors
    # Original source file remains untouched
    assert src.is_file()
