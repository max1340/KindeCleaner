"""Automatic text file encoding detection using charset-normalizer."""

from __future__ import annotations

from pathlib import Path

from charset_normalizer import from_bytes


def detect_txt_encoding(path: Path, sample_bytes: int = 512 * 1024) -> str:
    """Detect encoding for TXT/HTML files (handling utf-8-sig, cp1251, koi8-r, utf-16, etc.)."""
    with path.open("rb") as fh:
        raw = fh.read(sample_bytes)

    if not raw:
        return "utf-8"

    # Explicit BOM checks first
    if raw.startswith(b"\xef\xbb\xbf"):
        return "utf-8-sig"
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return "utf-16"

    best = from_bytes(raw).best()
    if best is not None and best.encoding:
        enc = best.encoding.lower()
        # Normalize common aliases for Calibre
        if enc in ("utf_8", "utf8"):
            return "utf-8"
        if enc in ("cp1251", "windows-1251", "windows_1251"):
            return "cp1251"
        if enc in ("ascii",):
            return "utf-8"
        return enc

    return "utf-8"
