"""Filename metadata parsing and clean fallback cover generation."""

from __future__ import annotations

import re
import textwrap
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from kindle_cleaner.paths import get_effective_stem

_RE_AUTHOR_TITLE = re.compile(r"^\s*(.+?)\s+[—–-]\s+(.+?)\s*$")
_RE_UNDERSCORES = re.compile(r"_+")
_RE_MULTI_WS = re.compile(r"\s{2,}")


@dataclass
class BookMetadata:
    title: str = ""
    authors: str = ""
    has_cover: bool = False


def _clean_meta_part(text: str) -> str:
    cleaned = _RE_UNDERSCORES.sub(" ", text)
    cleaned = _RE_MULTI_WS.sub(" ", cleaned)
    return cleaned.strip(" -–—\t")


def parse_author_title_from_filename(path: Path) -> tuple[str | None, str]:
    """Extract (author, title) from 'Автор - Название' filename pattern."""
    stem = get_effective_stem(path)
    normalized = _RE_UNDERSCORES.sub(" ", stem).strip()

    match = _RE_AUTHOR_TITLE.match(normalized)
    if match:
        author = _clean_meta_part(match.group(1))
        title = _clean_meta_part(match.group(2))
        if author and title:
            return author, title

    return None, _clean_meta_part(normalized) or "Без названия"


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        [
            r"C:\Windows\Fonts\segoeuib.ttf",
            r"C:\Windows\Fonts\arialbd.ttf",
        ]
        if bold
        else [
            r"C:\Windows\Fonts\segoeui.ttf",
            r"C:\Windows\Fonts\arial.ttf",
        ]
    )
    for font_path in candidates:
        p = Path(font_path)
        if p.exists():
            try:
                return ImageFont.truetype(str(p), size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def generate_fallback_cover(
    title: str,
    author: str | None,
    output_path: Path,
    width: int = 600,
    height: int = 900,
) -> Path:
    """Generate a minimalist high-contrast book cover PNG for books missing a cover."""
    img = Image.new("RGB", (width, height), (244, 243, 238))
    draw = ImageDraw.Draw(img)

    # Subtle warm-linen vertical gradient
    top_rgb = (246, 245, 240)
    bot_rgb = (232, 231, 224)
    for y in range(height):
        t = y / max(1, height - 1)
        r = int(top_rgb[0] + (bot_rgb[0] - top_rgb[0]) * t)
        g = int(top_rgb[1] + (bot_rgb[1] - top_rgb[1]) * t)
        b = int(top_rgb[2] + (bot_rgb[2] - top_rgb[2]) * t)
        draw.line([(0, y), (width, y)], fill=(r, g, b))

    # Crisp frame & muted graphite accent bar
    margin = 48
    draw.rectangle(
        [margin, margin, width - margin, height - margin],
        outline=(180, 180, 172),
        width=2,
    )
    draw.rectangle(
        [margin + 28, margin + 40, margin + 120, margin + 46],
        fill=(70, 70, 66),
    )

    title_font = _load_font(42, bold=True)
    author_font = _load_font(28, bold=False)
    footer_font = _load_font(18, bold=False)

    # Wrap title safely
    wrapped_title = textwrap.wrap(title.strip() or "Без названия", width=20)[:6]
    y_cursor = margin + 110
    for line in wrapped_title:
        draw.text((margin + 28, y_cursor), line, font=title_font, fill=(34, 34, 32))
        y_cursor += 54

    if author and author.strip():
        wrapped_author = textwrap.wrap(author.strip(), width=28)[:3]
        y_author = max(y_cursor + 48, height - margin - 180)
        for line in wrapped_author:
            draw.text((margin + 28, y_author), line, font=author_font, fill=(102, 102, 96))
            y_author += 38

    draw.text(
        (margin + 28, height - margin - 46),
        "AZW3 • KINDLE",
        font=footer_font,
        fill=(140, 140, 134),
    )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(output_path, format="PNG")
    return output_path
