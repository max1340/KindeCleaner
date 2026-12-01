"""Tests for two-stage EPUB DOM cleaner (preserving mimetype, tags, and code blocks)."""

from __future__ import annotations

import zipfile
from pathlib import Path

from kindle_cleaner.epub_cleaner import clean_epub
from kindle_cleaner.rules import get_profile_rules


def _make_sample_epub(path: Path) -> None:
    xhtml = """<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml">
<head><title>Тест</title></head>
<body>
  <p>- Привет , мир ! Конец.Начало</p>
  <p>     </p>
  <p>\u00a0</p>
  <p>======</p>
  <p>Второй абзац.</p>
  <pre><code>x  =  1   # keep   spaces , untouched.Here</code></pre>
</body>
</html>
""".encode("utf-8")

    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("mimetype", b"application/epub+zip", compress_type=zipfile.ZIP_STORED)
        zf.writestr("OEBPS/chapter1.xhtml", xhtml, compress_type=zipfile.ZIP_DEFLATED)


def test_clean_epub_preserves_mimetype_and_code_blocks(tmp_path: Path) -> None:
    src_epub = tmp_path / "in.epub"
    out_epub = tmp_path / "out.epub"
    _make_sample_epub(src_epub)

    rules = get_profile_rules("mild")
    clean_epub(src_epub, out_epub, rules, profile="mild")

    with zipfile.ZipFile(out_epub, "r") as zf:
        infos = zf.infolist()
        assert infos[0].filename == "mimetype"
        assert infos[0].compress_type == zipfile.ZIP_STORED

        cleaned_html = zf.read("OEBPS/chapter1.xhtml").decode("utf-8")
        assert "— Привет, мир! Конец. Начало" in cleaned_html
        assert "======" not in cleaned_html
        # Mild keeps at most 1 empty paragraph between paragraphs (for poetry stanza safety), not 2+
        assert cleaned_html.count("<p>     </p>") == 0 or cleaned_html.count("<p>\u00a0</p>") == 0
        # <pre><code> must remain completely untouched
        assert "x  =  1   # keep   spaces , untouched.Here" in cleaned_html
