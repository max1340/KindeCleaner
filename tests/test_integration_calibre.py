"""Real end-to-end integration tests using the local Calibre ebook-convert.exe."""

from __future__ import annotations

from pathlib import Path
import pytest

from kindle_cleaner.calibre import find_ebook_convert
from kindle_cleaner.converter import convert_book
from kindle_cleaner.errors import AlreadyAzw3Error, UnsupportedFormatError

CALIBRE_EXE = find_ebook_convert()


@pytest.mark.skipif(CALIBRE_EXE is None, reason="Calibre ebook-convert.exe not installed")
def test_end_to_end_cp1251_txt_with_compare_mode(tmp_path: Path) -> None:
    src = tmp_path / "Лев Толстой - Тестовый рассказ.txt"
    raw_bytes = (
        "Глава 1. Начало\n\n"
        "- Привет , как твои дела ? Сказал он.Ответила она.\n\n\n\n"
        "=====\n\n"
        'Он подумал: "Какой чудесный день -- прямо праздник!"\n'
    ).encode("cp1251")
    src.write_bytes(raw_bytes)
    original_mtime = src.stat().st_mtime_ns

    res = convert_book(
        src,
        profile="mild",
        keep_uncleaned_copy=True,
        ebook_convert_path=CALIBRE_EXE,
    )

    assert res.output_path.is_file()
    assert res.output_path.suffix == ".azw3"
    assert res.output_path.stat().st_size > 2000

    assert res.uncleaned_path is not None
    assert res.uncleaned_path.is_file()
    assert "(без чистки)" in res.uncleaned_path.name

    # Source file must never be altered
    assert src.read_bytes() == raw_bytes
    assert src.stat().st_mtime_ns == original_mtime


@pytest.mark.skipif(CALIBRE_EXE is None, reason="Calibre ebook-convert.exe not installed")
def test_end_to_end_html_normal_profile(tmp_path: Path) -> None:
    src = tmp_path / "Пушкин - Стих и проза.html"
    src.write_text(
        """<!DOCTYPE html>
<html lang="ru">
<head><meta charset="utf-8"><title></title></head>
<body style="font-family: Comic Sans MS; color: #ff0000; background-color: #ffff00;">
  <h1>Глава 1</h1>
  <p>Первая строка   с пробелами ,и точкой.Следующая мысль.</p>
  <p>- Диалог , да ? </p>
</body>
</html>""",
        encoding="utf-8",
    )

    res = convert_book(src, profile="normal", ebook_convert_path=CALIBRE_EXE)
    assert res.output_path.is_file()
    assert res.output_path.stat().st_size > 2000


@pytest.mark.skipif(CALIBRE_EXE is None, reason="Calibre ebook-convert.exe not installed")
def test_reconvert_same_source_overwrites_without_numbered_copies(tmp_path: Path) -> None:
    src = tmp_path / "Антон Чехов - Хамелеон.txt"
    src.write_text("Через базарную площадь шёл полицейский надзиратель Очумелов.", encoding="utf-8")

    res1 = convert_book(src, profile="mild", output_dir=tmp_path, ebook_convert_path=CALIBRE_EXE)
    res2 = convert_book(src, profile="normal", output_dir=tmp_path, ebook_convert_path=CALIBRE_EXE)

    assert res1.output_path == res2.output_path
    assert res2.output_path.name == "Антон Чехов - Хамелеон.azw3"
    assert len(list(tmp_path.glob("*.azw3"))) == 1

    # EPUB twin is produced alongside AZW3 and is overwritten in-place too
    assert res2.epub_path is not None
    assert res2.epub_path.name == "Антон Чехов - Хамелеон.epub"
    assert res2.epub_path.read_bytes()[:2] == b"PK"
    assert len(list(tmp_path.glob("*.epub"))) == 1


def test_rejects_azw3_and_unsupported(tmp_path: Path) -> None:
    azw = tmp_path / "already.azw3"
    azw.write_bytes(b"AZW3")
    with pytest.raises(AlreadyAzw3Error):
        convert_book(azw, ebook_convert_path=CALIBRE_EXE)

    exe = tmp_path / "file.exe"
    exe.write_bytes(b"MZ")
    with pytest.raises(UnsupportedFormatError):
        convert_book(exe, ebook_convert_path=CALIBRE_EXE)
