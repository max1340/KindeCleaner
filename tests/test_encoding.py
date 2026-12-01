"""Tests for TXT encoding auto-detection (cp1251, utf-8-sig, utf-8, koi8-r)."""

from __future__ import annotations

from pathlib import Path

from kindle_cleaner.encoding import detect_txt_encoding


def test_detect_utf8_sig(tmp_path: Path) -> None:
    p = tmp_path / "bom.txt"
    p.write_bytes("Привет, мир! Это тестовая книга на русском языке.".encode("utf-8-sig"))
    assert detect_txt_encoding(p) == "utf-8-sig"


def test_detect_cp1251(tmp_path: Path) -> None:
    p = tmp_path / "win1251.txt"
    sample = (
        "Глава 1. В далёкой галактике жил маленький ёжик, который очень любил читать книги.\n" * 10
    )
    p.write_bytes(sample.encode("cp1251"))
    assert detect_txt_encoding(p) == "cp1251"


def test_detect_utf8(tmp_path: Path) -> None:
    p = tmp_path / "utf8.txt"
    sample = "Глава первая. Обычная книга в кодировке UTF-8 без BOM.\n" * 10
    p.write_bytes(sample.encode("utf-8"))
    assert detect_txt_encoding(p) == "utf-8"


def test_detect_koi8r(tmp_path: Path) -> None:
    p = tmp_path / "koi8.txt"
    sample = "Замечательный текст в старой русской кодировке KOI8-R для проверки.\n" * 10
    p.write_bytes(sample.encode("koi8-r"))
    assert detect_txt_encoding(p) in ("koi8-r", "koi8_r")
