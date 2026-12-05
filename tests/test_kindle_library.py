"""Tests for KindleLibraryScanner, AZW3/EPUB/FB2 metadata/cover parsing, sorting, and filtering."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

from PIL import Image

from kindle_cleaner.converter import convert_book
from kindle_cleaner.i18n import t
from kindle_cleaner.kindle_device import KindleDeviceInfo
from kindle_cleaner.kindle_library import (
    KindleBookItem,
    KindleLibraryScanner,
    extract_epub_metadata_and_cover,
    extract_fb2_metadata,
    extract_palmdb_metadata_and_cover,
    filter_books,
    format_authors_count_ru,
    format_books_count_ru,
    group_books_by_author,
    pluralize_ru,
    render_cover_thumbnail_png,
    sort_books,
)
from kindle_cleaner.rules import get_profile_rules


def _make_sample_png_bytes(color: tuple[int, int, int] = (70, 95, 120)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (180, 260), color).save(buf, format="PNG")
    return buf.getvalue()


def test_extract_palmdb_metadata_and_cover_from_converted_azw3(tmp_path: Path) -> None:
    src = tmp_path / "Рэй Брэдбери - 451 градус по Фаренгейту.txt"
    src.write_text("Глава 1\n\nБыло приятно сжигать.", encoding="utf-8")

    res = convert_book(
        src,
        profile="mild",
        enabled_rules=get_profile_rules("mild"),
        output_dir=tmp_path,
        custom_title="451 градус по Фаренгейту",
        custom_author="Рэй Брэдбери",
    )
    title, author, raw_cover = extract_palmdb_metadata_and_cover(res.output_path)
    assert "451" in title
    assert "Брэдбери" in author
    assert raw_cover is not None and len(raw_cover) > 100

    thumb = render_cover_thumbnail_png(raw_cover, title, author, "AZW3")
    with Image.open(io.BytesIO(thumb)) as im:
        assert im.size == (120, 174)


def test_extract_epub_and_fb2_metadata_and_fallback_thumb(tmp_path: Path) -> None:
    cover_bytes = _make_sample_png_bytes()
    epub_path = tmp_path / "sample.epub"
    with zipfile.ZipFile(epub_path, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip")
        zf.writestr(
            "META-INF/container.xml",
            '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            "<rootfiles><rootfile full-path=\"OEBPS/content.opf\" media-type=\"application/oebps-package+xml\"/></rootfiles>"
            "</container>",
        )
        zf.writestr(
            "OEBPS/content.opf",
            '<?xml version="1.0" encoding="utf-8"?>'
            '<package xmlns="http://www.idpf.org/2007/opf" version="2.0">'
            '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
            "<dc:title>Мастер и Маргарита</dc:title>"
            "<dc:creator>Михаил Булгаков</dc:creator>"
            '<meta name="cover" content="cov1"/>'
            "</metadata>"
            "<manifest>"
            '<item id="cov1" href="images/cover.png" media-type="image/png"/>'
            "</manifest>"
            "</package>",
        )
        zf.writestr("OEBPS/images/cover.png", cover_bytes)

    e_title, e_author, e_cov = extract_epub_metadata_and_cover(epub_path)
    assert e_title == "Мастер и Маргарита"
    assert e_author == "Михаил Булгаков"
    assert e_cov == cover_bytes

    fb2_path = tmp_path / "crime.fb2"
    fb2_path.write_text(
        '<?xml version="1.0" encoding="utf-8"?>'
        "<FictionBook><description><title-info>"
        "<author><first-name>Фёдор</first-name><last-name>Достоевский</last-name></author>"
        "<book-title>Преступление и наказание</book-title>"
        "</title-info></description></FictionBook>",
        encoding="utf-8",
    )
    f_title, f_author = extract_fb2_metadata(fb2_path)
    assert f_title == "Преступление и наказание"
    assert f_author == "Фёдор Достоевский"

    fallback = render_cover_thumbnail_png(None, "Очень длинное название книги для теста", "Автор", "PDF")
    with Image.open(io.BytesIO(fallback)) as im:
        assert im.size == (120, 174)


def test_kindle_library_scanner_filters_caches_and_author_fallback(tmp_path: Path) -> None:
    docs = tmp_path / "documents"
    dl = docs / "Downloads"
    dl.mkdir(parents=True)
    (docs / "dictionaries").mkdir()
    (docs / "dictionaries" / "dict.azw").write_bytes(b"DICT")
    (docs / "My Clippings.txt").write_text("notes", encoding="utf-8")
    sdr = dl / "Sample.sdr"
    sdr.mkdir()
    (sdr / "Sample.mbp1").write_bytes(b"SDR")

    # Book 1: real converted AZW3 (has author/title + cover)
    src1 = tmp_path / "src1.txt"
    src1.write_text("Текст первой книги.", encoding="utf-8")
    res1 = convert_book(
        src1,
        profile="mild",
        enabled_rules=get_profile_rules("mild"),
        output_dir=dl,
        custom_title="Дюна",
        custom_author="Фрэнк Герберт",
    )
    # Only the AZW3 is sent to Kindle; drop the EPUB twin produced next to it
    if res1.epub_path is not None:
        res1.epub_path.unlink()

    # Book 2: plain filename in "Автор - Название" pattern inside custom subfolder
    sub_dir = docs / "Фантастика"
    sub_dir.mkdir()
    b2 = sub_dir / "Аркадий Стругацкий - Пикник на обочине.txt"
    b2.write_text("Книга 2", encoding="utf-8")

    dev = KindleDeviceInfo(
        mode="usb",
        name="Kindle",
        drive_root=tmp_path,
        target_subdir=r"documents\Downloads",
        target_display=str(dl),
        free_bytes=10_000_000,
        total_bytes=20_000_000,
    )
    scanner = KindleLibraryScanner()
    changed1, books1 = scanner.scan(dev)
    assert changed1 is True
    assert len(books1) == 2

    by_title = {b.title: b for b in books1}
    assert "Дюна" in by_title
    assert by_title["Дюна"].author == "Фрэнк Герберт"
    assert by_title["Дюна"].subfolder == ""
    assert by_title["Пикник на обочине"].author == "Аркадий Стругацкий"
    assert by_title["Пикник на обочине"].subfolder == "Фантастика"

    # Unchanged files must return changed=False and identical items from fingerprint cache
    changed2, books2 = scanner.scan(dev)
    assert changed2 is False
    assert [b.key for b in books2] == [b.key for b in books1]
    assert res1.output_path.exists()


def test_filter_sort_group_and_pluralization_helpers() -> None:
    b1 = KindleBookItem("1", "Ёжик в тумане", "Сергей Козлов", "AZW3", 1000, 100.0, None, "", b"")
    b2 = KindleBookItem("2", "Анна Каренина", "лев толстой", "AZW3", 2000, 300.0, None, "", b"")
    b3 = KindleBookItem("3", "Война и мир", "Лев Толстой", "EPUB", 3000, 200.0, None, "", b"")
    b4 = KindleBookItem("4", "Загадка без автора", "", "PDF", 4000, 50.0, None, "", b"")

    assert [b.key for b in filter_books([b1, b2, b3, b4], "ежик")] == ["1"]
    assert [b.key for b in filter_books([b1, b2, b3, b4], "толстой")] == ["2", "3"]
    assert [b.key for b in sort_books([b1, b2, b3, b4], "recent")] == ["2", "3", "1", "4"]
    assert [b.key for b in sort_books([b1, b2, b3, b4], "title")][0] == "2"

    groups = group_books_by_author([b1, b2, b3, b4], unknown_label=t("meta_unknown_author", "ru"))
    assert len(groups) == 3
    assert groups[0][0].lower() == "лев толстой"
    assert [b.title for b in groups[0][1]] == ["Анна Каренина", "Война и мир"]
    assert groups[-1][0] == t("meta_unknown_author", "ru")
    assert [b.key for b in groups[-1][1]] == ["4"]

    assert pluralize_ru(1, "книга", "книги", "книг") == "книга"
    assert pluralize_ru(2, "книга", "книги", "книг") == "книги"
    assert pluralize_ru(5, "книга", "книги", "книг") == "книг"
    assert pluralize_ru(21, "автор", "автора", "авторов") == "автор"
    assert format_books_count_ru(14) == "14 книг"
    assert format_authors_count_ru(3) == "3 автора"
