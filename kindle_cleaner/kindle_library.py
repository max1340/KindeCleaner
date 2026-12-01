"""Fast native Kindle library scanner, e-book header/cover extractor, and grouping helpers."""

from __future__ import annotations

import io
import os
import posixpath
import re
import struct
import subprocess
import textwrap
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps

from kindle_cleaner.calibre import CREATE_NO_WINDOW
from kindle_cleaner.i18n import t
from kindle_cleaner.kindle_device import (
    DEFAULT_KINDLE_SUBDIR,
    KindleDeviceInfo,
    _normalize_subdir_parts,
    canonical_book_stem,
    find_ebook_device,
)
from kindle_cleaner.logging_setup import get_logger
from kindle_cleaner.metadata import _load_font, parse_author_title_from_filename

logger = get_logger()

_LIBRARY_BOOK_EXTENSIONS = frozenset({".azw3", ".azw", ".mobi", ".kfx", ".prc", ".epub", ".pdf", ".fb2", ".txt"})
_PALMDB_EXTENSIONS = frozenset({".azw3", ".azw", ".mobi", ".prc"})
_SKIP_DIR_NAMES = frozenset({"dictionaries", ".active_content_sandbox", "system"})
_SKIP_FILE_NAMES = frozenset({"my clippings.txt", "мои вырезки.txt"})
_UNKNOWN_AUTHORS = frozenset({"unknown", "неизвестный", "неизвестен", "не указан", ""})

_RE_AUTHOR_TITLE = re.compile(r"^\s*(.+?)\s+[—–-]\s+(.+?)\s*$")
_RE_UNDERSCORES = re.compile(r"_+")
_RE_MULTI_WS = re.compile(r"\s+")
_RE_FB2_TITLE_INFO = re.compile(rb"<title-info\b[^>]*>(.*?)</title-info>", re.IGNORECASE | re.DOTALL)
_RE_FB2_BOOK_TITLE = re.compile(rb"<book-title\b[^>]*>(.*?)</book-title>", re.IGNORECASE | re.DOTALL)
_RE_FB2_AUTHOR = re.compile(rb"<author\b[^>]*>(.*?)</author>", re.IGNORECASE | re.DOTALL)
_RE_FB2_TAG = re.compile(rb"<[^>]+>")
_RE_XML_ENC = re.compile(rb'encoding=["\']([A-Za-z0-9_.:-]+)["\']', re.IGNORECASE)

_COVER_W = 120
_COVER_H = 174
_MAX_COVER_BYTES = 10 * 1024 * 1024
_RU_MONTHS = ("янв", "фев", "мар", "апр", "май", "июн", "июл", "авг", "сен", "окт", "ноя", "дек")


@dataclass(frozen=True)
class KindleBookItem:
    """Book entry discovered on a connected Kindle device."""

    key: str
    title: str
    author: str
    format_label: str
    size_bytes: int
    mtime: float
    usb_path: Path | None
    subfolder: str
    cover_png_bytes: bytes


def _clean_text(text: str) -> str:
    cleaned = _RE_UNDERSCORES.sub(" ", text or "")
    return _RE_MULTI_WS.sub(" ", cleaned).strip()


def _normalize_search_text(text: str) -> str:
    return _RE_MULTI_WS.sub(" ", (text or "").replace("ё", "е").replace("Ё", "Е")).strip().lower()


def _strip_role_bracket(author: str) -> str:
    return author.split("[", 1)[0].strip()


def _decode_palmdb_bytes(raw: bytes, encoding: str) -> str:
    if not raw:
        return ""
    for enc in (encoding, "utf-8", "cp1251", "cp1252"):
        try:
            return raw.decode(enc).strip("\x00 ").strip()
        except Exception:
            continue
    return raw.decode("utf-8", errors="replace").strip("\x00 ").strip()


def extract_palmdb_metadata_and_cover(path: Path) -> tuple[str, str, bytes | None]:
    """Read title, author, and cover image directly from AZW3/MOBI/AZW/PRC headers."""
    try:
        with path.open("rb") as fh:
            fh.seek(0, os.SEEK_END)
            file_size = fh.tell()
            if file_size < 160:
                return "", "", None

            fh.seek(0)
            header = fh.read(78)
            if len(header) < 78 or header[60:68] not in (b"BOOKMOBI", b"TEXtREAd"):
                return "", "", None

            num_records = struct.unpack_from(">H", header, 76)[0]
            if num_records < 1 or num_records > 30000:
                return "", "", None

            table_bytes = fh.read(num_records * 8)
            if len(table_bytes) < num_records * 8:
                return "", "", None

            offsets = [struct.unpack_from(">I", table_bytes, i * 8)[0] for i in range(num_records)]
            offsets.append(file_size)

            rec0_start = offsets[0]
            rec0_len = min(max(0, offsets[1] - rec0_start), 131072)
            if rec0_len < 32 or rec0_start >= file_size:
                return "", "", None

            fh.seek(rec0_start)
            rec0 = fh.read(rec0_len)
            if len(rec0) < 32 or rec0[16:20] != b"MOBI":
                return "", "", None

            hlen = struct.unpack_from(">I", rec0, 20)[0]
            enc_code = struct.unpack_from(">I", rec0, 28)[0]
            encoding = "utf-8" if enc_code == 65001 else ("cp1252" if enc_code == 1252 else "utf-8")

            title = ""
            if len(rec0) >= 92:
                fn_off, fn_len = struct.unpack_from(">II", rec0, 84)
                if 0 < fn_len <= 4096 and fn_off + fn_len <= len(rec0):
                    title = _decode_palmdb_bytes(rec0[fn_off : fn_off + fn_len], encoding)

            first_img_idx = struct.unpack_from(">I", rec0, 108)[0] if len(rec0) >= 112 else 0xFFFFFFFF
            exth_flags = struct.unpack_from(">I", rec0, 128)[0] if len(rec0) >= 132 else 0

            authors: list[str] = []
            seen_authors: set[str] = set()
            exth_title = ""
            cover_offset: int | None = None
            thumb_offset: int | None = None

            exth_pos = 16 + hlen
            if (exth_flags & 0x40) and exth_pos + 12 <= len(rec0) and rec0[exth_pos : exth_pos + 4] == b"EXTH":
                ecount = struct.unpack_from(">I", rec0, exth_pos + 8)[0]
                pos = exth_pos + 12
                for _ in range(min(ecount, 512)):
                    if pos + 8 > len(rec0):
                        break
                    rec_type, rec_len = struct.unpack_from(">II", rec0, pos)
                    if rec_len < 8 or pos + rec_len > len(rec0):
                        break
                    val_bytes = rec0[pos + 8 : pos + rec_len]
                    pos += rec_len

                    if rec_type == 100:
                        cand = _strip_role_bracket(_decode_palmdb_bytes(val_bytes, encoding))
                        cand_l = cand.lower()
                        if cand_l not in _UNKNOWN_AUTHORS and cand_l not in seen_authors:
                            seen_authors.add(cand_l)
                            authors.append(cand)
                    elif rec_type == 503:
                        cand_title = _decode_palmdb_bytes(val_bytes, encoding)
                        if cand_title:
                            exth_title = cand_title
                    elif rec_type == 201 and len(val_bytes) == 4:
                        cover_offset = struct.unpack(">I", val_bytes)[0]
                    elif rec_type == 202 and len(val_bytes) == 4:
                        thumb_offset = struct.unpack(">I", val_bytes)[0]

            if exth_title:
                title = exth_title

            raw_cover: bytes | None = None
            if first_img_idx != 0xFFFFFFFF:
                for offset_val in (cover_offset, thumb_offset):
                    if offset_val is None or offset_val == 0xFFFFFFFF:
                        continue
                    idx = first_img_idx + offset_val
                    if 0 <= idx < num_records:
                        rec_start = offsets[idx]
                        rec_end = offsets[idx + 1]
                        rec_size = rec_end - rec_start
                        if 64 <= rec_size <= _MAX_COVER_BYTES and rec_start < file_size:
                            fh.seek(rec_start)
                            raw_cover = fh.read(rec_size)
                            break

            return title, ", ".join(authors), raw_cover
    except Exception as exc:
        logger.debug("PalmDB metadata probe failed for %s: %s", path, exc)
        return "", "", None


def _local_tag_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def extract_epub_metadata_and_cover(path: Path) -> tuple[str, str, bytes | None]:
    """Read title, author, and cover image from EPUB OPF metadata."""
    try:
        with zipfile.ZipFile(path, "r") as zf:
            names_map = {n.lower(): n for n in zf.namelist()}
            container_name = names_map.get("meta-inf/container.xml")
            opf_path: str | None = None
            if container_name:
                root = ET.fromstring(zf.read(container_name))
                for elem in root.iter():
                    if _local_tag_name(elem.tag) == "rootfile":
                        full_path = elem.attrib.get("full-path", "").strip()
                        if full_path:
                            opf_path = full_path
                            break
            if opf_path is None:
                opf_path = next((n for n in zf.namelist() if n.lower().endswith(".opf")), None)
            if opf_path is None or opf_path not in zf.namelist():
                return "", "", None

            opf_dir = posixpath.dirname(opf_path)
            opf_root = ET.fromstring(zf.read(opf_path))

            title = ""
            authors: list[str] = []
            seen_authors: set[str] = set()
            cover_id = ""
            manifest: dict[str, tuple[str, str]] = {}

            for elem in opf_root.iter():
                tag = _local_tag_name(elem.tag)
                if tag == "title" and not title:
                    txt = _clean_text("".join(elem.itertext()))
                    if txt:
                        title = txt
                elif tag == "creator":
                    txt = _strip_role_bracket(_clean_text("".join(elem.itertext())))
                    txt_l = txt.lower()
                    if txt_l not in _UNKNOWN_AUTHORS and txt_l not in seen_authors:
                        seen_authors.add(txt_l)
                        authors.append(txt)
                elif tag == "meta" and elem.attrib.get("name", "").lower() == "cover" and not cover_id:
                    cover_id = elem.attrib.get("content", "").strip()
                elif tag == "item":
                    item_id = elem.attrib.get("id", "").strip()
                    href = elem.attrib.get("href", "").strip()
                    props = elem.attrib.get("properties", "").strip()
                    if item_id or href:
                        manifest[item_id or href] = (href, props)

            cover_href: str | None = None
            for href, props in manifest.values():
                if "cover-image" in props.split():
                    cover_href = href
                    break
            if cover_href is None and cover_id and cover_id in manifest:
                cover_href = manifest[cover_id][0]

            raw_cover: bytes | None = None
            if cover_href:
                joined = posixpath.normpath(posixpath.join(opf_dir, cover_href)) if opf_dir else posixpath.normpath(cover_href)
                resolved_name = joined if joined in zf.namelist() else names_map.get(joined.lower())
                if resolved_name is not None:
                    info = zf.getinfo(resolved_name)
                    if 64 <= info.file_size <= _MAX_COVER_BYTES:
                        raw_cover = zf.read(resolved_name)

            return title, ", ".join(authors), raw_cover
    except Exception as exc:
        logger.debug("EPUB metadata probe failed for %s: %s", path, exc)
        return "", "", None


def extract_fb2_metadata(path: Path) -> tuple[str, str]:
    """Read title and authors quickly from the first 64 KB of an FB2 XML file."""
    try:
        with path.open("rb") as fh:
            chunk = fh.read(65536)
        enc_m = _RE_XML_ENC.search(chunk[:512])
        encoding = enc_m.group(1).decode("ascii", errors="ignore") if enc_m else "utf-8"

        section_m = _RE_FB2_TITLE_INFO.search(chunk)
        scope = section_m.group(1) if section_m else chunk

        title = ""
        tm = _RE_FB2_BOOK_TITLE.search(scope)
        if tm:
            title = _decode_palmdb_bytes(_RE_FB2_TAG.sub(b" ", tm.group(1)), encoding)

        authors: list[str] = []
        seen: set[str] = set()
        for am in _RE_FB2_AUTHOR.finditer(scope):
            ablock = am.group(1)
            parts: list[str] = []
            for sub in (b"first-name", b"middle-name", b"last-name", b"nickname"):
                sm = re.search(rb"<" + sub + rb"\b[^>]*>(.*?)</" + sub + rb">", ablock, re.IGNORECASE | re.DOTALL)
                if sm:
                    val = _clean_text(_decode_palmdb_bytes(_RE_FB2_TAG.sub(b" ", sm.group(1)), encoding))
                    if val:
                        parts.append(val)
            full_author = _clean_text(" ".join(parts))
            full_l = full_author.lower()
            if full_author and full_l not in _UNKNOWN_AUTHORS and full_l not in seen:
                seen.add(full_l)
                authors.append(full_author)

        return _clean_text(title), ", ".join(authors)
    except Exception as exc:
        logger.debug("FB2 metadata probe failed for %s: %s", path, exc)
        return "", ""


def resolve_title_and_author(path: Path, raw_title: str, raw_author: str) -> tuple[str, str]:
    """Normalize extracted title/author and fall back to 'Автор - Название' filename parsing."""
    title = _clean_text(raw_title)
    author = _strip_role_bracket(_clean_text(raw_author))
    if author.lower() in _UNKNOWN_AUTHORS:
        author = ""

    file_author, file_title = parse_author_title_from_filename(path)

    if not author and title:
        m = _RE_AUTHOR_TITLE.match(title)
        if m:
            cand_a = _clean_text(m.group(1))
            cand_t = _clean_text(m.group(2))
            if cand_a and cand_t and cand_a.lower() not in _UNKNOWN_AUTHORS:
                author = cand_a
                title = cand_t

    if not author and file_author and file_author.lower() not in _UNKNOWN_AUTHORS:
        author = file_author
        if not title:
            title = file_title

    if not title:
        title = file_title

    return title or path.stem, author


def render_cover_thumbnail_png(raw_image: bytes | None, title: str, author: str, fmt: str) -> bytes:
    """Render a crisp 120x174 RGB PNG cover thumbnail (or calm linen fallback) for KindleLibraryView."""
    if raw_image:
        try:
            with Image.open(io.BytesIO(raw_image)) as src_img:
                rgb_img = src_img.convert("RGB")
                fitted = ImageOps.fit(
                    rgb_img,
                    (_COVER_W, _COVER_H),
                    method=Image.Resampling.LANCZOS,
                    centering=(0.5, 0.5),
                )
                draw = ImageDraw.Draw(fitted)
                draw.rectangle([0, 0, _COVER_W - 1, _COVER_H - 1], outline=(216, 216, 208), width=1)
                buf = io.BytesIO()
                fitted.save(buf, format="PNG")
                return buf.getvalue()
        except Exception:
            pass

    img = Image.new("RGB", (_COVER_W, _COVER_H), (244, 243, 238))
    draw = ImageDraw.Draw(img)

    top_rgb = (246, 245, 240)
    bot_rgb = (232, 231, 224)
    for y in range(_COVER_H):
        frac = y / max(1, _COVER_H - 1)
        r = int(top_rgb[0] + (bot_rgb[0] - top_rgb[0]) * frac)
        g = int(top_rgb[1] + (bot_rgb[1] - top_rgb[1]) * frac)
        b = int(top_rgb[2] + (bot_rgb[2] - top_rgb[2]) * frac)
        draw.line([(0, y), (_COVER_W, y)], fill=(r, g, b))

    draw.rectangle([0, 0, _COVER_W - 1, _COVER_H - 1], outline=(207, 207, 199), width=1)
    draw.rectangle([8, 8, _COVER_W - 9, _COVER_H - 9], outline=(223, 223, 215), width=1)
    draw.rectangle([16, 18, 44, 20], fill=(74, 74, 70))

    title_font = _load_font(13, bold=True)
    fmt_font = _load_font(10, bold=False)

    wrapped_title = textwrap.wrap((title or "").strip() or "Без названия", width=11)[:3]
    y_cur = 30
    for line in wrapped_title:
        draw.text((16, y_cur), line, font=title_font, fill=(38, 38, 36))
        y_cur += 16

    if fmt:
        draw.text((16, _COVER_H - 24), fmt.upper()[:6], font=fmt_font, fill=(138, 138, 132))

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _format_from_suffix(suffix: str) -> str:
    clean = suffix.lstrip(".").upper()
    return clean or "BOOK"


def _compute_subfolder_badge(path: Path, docs_dir: Path, target_subdir: str) -> str:
    try:
        rel_parent = path.parent.relative_to(docs_dir)
    except ValueError:
        return ""
    parts = [p for p in rel_parent.parts if p and p != "."]
    if not parts:
        return ""
    joined = "\\".join(parts)
    norm_target = target_subdir.strip("\\/ ")
    if norm_target.lower().startswith("documents\\"):
        norm_target = norm_target[len("documents\\") :]
    if joined.lower() == "downloads" or (norm_target and joined.lower() == norm_target.lower()):
        return ""
    return joined


def _parse_usb_book(path: Path, docs_dir: Path, target_subdir: str, st: os.stat_result) -> KindleBookItem:
    ext = path.suffix.lower()
    raw_title = ""
    raw_author = ""
    raw_cover: bytes | None = None

    if ext in _PALMDB_EXTENSIONS:
        raw_title, raw_author, raw_cover = extract_palmdb_metadata_and_cover(path)
    elif ext == ".epub":
        raw_title, raw_author, raw_cover = extract_epub_metadata_and_cover(path)
    elif ext == ".fb2":
        raw_title, raw_author = extract_fb2_metadata(path)

    title, author = resolve_title_and_author(path, raw_title, raw_author)
    fmt = _format_from_suffix(ext)
    cover_png = render_cover_thumbnail_png(raw_cover, title, author, fmt)
    subfolder = _compute_subfolder_badge(path, docs_dir, target_subdir)

    try:
        key = os.path.normcase(str(path.resolve()))
    except OSError:
        key = os.path.normcase(str(path))

    return KindleBookItem(
        key=key,
        title=title,
        author=author,
        format_label=fmt,
        size_bytes=int(st.st_size),
        mtime=float(st.st_mtime),
        usb_path=path,
        subfolder=subfolder,
        cover_png_bytes=cover_png,
    )


def _walk_usb_book_files(
    directory: Path,
    *,
    max_depth: int,
    seen_paths: set[str],
    out_files: list[tuple[Path, str, os.stat_result]],
) -> None:
    if not directory.is_dir():
        return
    try:
        entries = sorted(directory.iterdir(), key=lambda p: p.name.lower())
    except OSError:
        return

    for entry in entries:
        name_l = entry.name.lower()
        if entry.name.startswith("."):
            continue
        try:
            if entry.is_file():
                if entry.suffix.lower() not in _LIBRARY_BOOK_EXTENSIONS:
                    continue
                if name_l in _SKIP_FILE_NAMES:
                    continue
                norm = os.path.normcase(str(entry.resolve()))
                if norm in seen_paths:
                    continue
                seen_paths.add(norm)
                out_files.append((entry, norm, entry.stat()))
            elif entry.is_dir() and max_depth > 0:
                if name_l.endswith(".sdr") or name_l in _SKIP_DIR_NAMES:
                    continue
                _walk_usb_book_files(
                    entry,
                    max_depth=max_depth - 1,
                    seen_paths=seen_paths,
                    out_files=out_files,
                )
        except OSError:
            continue


class KindleLibraryScanner:
    """Fingerprint-cached scanner for books stored on a connected USB or MTP Kindle."""

    def __init__(self) -> None:
        self._last_usb_fingerprint: tuple[tuple[str, int, int], ...] | None = None
        self._book_cache: dict[tuple[str, int, int], KindleBookItem] = {}
        self._last_books: list[KindleBookItem] = []
        self._last_mtp_books: list[KindleBookItem] | None = None

    def invalidate(self) -> None:
        """Force full re-scan on next scan() call (keeps per-file parsed item cache)."""
        self._last_usb_fingerprint = None
        self._last_mtp_books = None

    def scan(
        self,
        device: KindleDeviceInfo,
        *,
        target_subdir: str = DEFAULT_KINDLE_SUBDIR,
        ebook_convert_path: Path | None = None,
        force: bool = False,
    ) -> tuple[bool, list[KindleBookItem]]:
        """Scan connected Kindle and return (changed, books)."""
        if device.mode == "usb" and device.drive_root is not None:
            docs_dir = device.drive_root / "documents"
            raw_files: list[tuple[Path, str, os.stat_result]] = []
            _walk_usb_book_files(docs_dir, max_depth=3, seen_paths=set(), out_files=raw_files)

            fp = tuple((norm, int(st.st_size), int(st.st_mtime_ns)) for _, norm, st in raw_files)
            if not force and self._last_usb_fingerprint is not None and fp == self._last_usb_fingerprint:
                return False, list(self._last_books)

            books: list[KindleBookItem] = []
            active_cache_keys: set[tuple[str, int, int]] = set()
            for entry, norm, st in raw_files:
                cache_key = (norm, int(st.st_size), int(st.st_mtime_ns))
                active_cache_keys.add(cache_key)
                item = self._book_cache.get(cache_key)
                if item is None:
                    item = _parse_usb_book(entry, docs_dir, target_subdir, st)
                    self._book_cache[cache_key] = item
                books.append(item)

            stale_keys = [k for k in self._book_cache if k not in active_cache_keys]
            for sk in stale_keys:
                self._book_cache.pop(sk, None)

            self._last_usb_fingerprint = fp
            self._last_books = list(books)
            return True, books

        # MTP scan via ebook-device.exe ls
        if not force and self._last_mtp_books is not None:
            return False, list(self._last_mtp_books)

        dev_exe = find_ebook_device(ebook_convert_path)
        if dev_exe is None or not dev_exe.is_file():
            self._last_mtp_books = []
            return True, []

        parts = _normalize_subdir_parts(target_subdir)
        if parts[0].lower() != "documents":
            parts = ["documents", *parts]
        target_posix = "dev:/" + "/".join(parts)

        mtp_dirs = ["dev:/documents"]
        if target_posix != "dev:/documents":
            mtp_dirs.append(target_posix)

        seen_stems: set[str] = set()
        mtp_books: list[KindleBookItem] = []

        for posix_dir in mtp_dirs:
            try:
                proc = subprocess.run(
                    [str(dev_exe), "ls", posix_dir],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=15,
                    creationflags=CREATE_NO_WINDOW,
                )
                if proc.returncode != 0:
                    continue
                for raw_line in (proc.stdout or "").splitlines():
                    line = raw_line.strip()
                    if not line:
                        continue
                    fname = line.rsplit("/", 1)[-1].rsplit("\\", 1)[-1].strip()
                    fpath = Path(fname)
                    if fpath.suffix.lower() not in _LIBRARY_BOOK_EXTENSIONS or fname.lower() in _SKIP_FILE_NAMES:
                        continue
                    stem_key = canonical_book_stem(fname) or fname.lower()
                    if stem_key in seen_stems:
                        continue
                    seen_stems.add(stem_key)
                    title, author = resolve_title_and_author(fpath, "", "")
                    fmt = _format_from_suffix(fpath.suffix.lower())
                    cover_png = render_cover_thumbnail_png(None, title, author, fmt)
                    sub = ""
                    if posix_dir != "dev:/documents":
                        rel = posix_dir[len("dev:/documents/") :]
                        if rel.lower() != "downloads":
                            sub = rel.replace("/", "\\")
                    mtp_books.append(
                        KindleBookItem(
                            key=f"{posix_dir}/{fname}".lower(),
                            title=title,
                            author=author,
                            format_label=fmt,
                            size_bytes=0,
                            mtime=0.0,
                            usb_path=None,
                            subfolder=sub,
                            cover_png_bytes=cover_png,
                        )
                    )
            except Exception as exc:
                logger.debug("MTP library scan error in %s: %s", posix_dir, exc)

        self._last_mtp_books = list(mtp_books)
        return True, mtp_books


def pluralize_ru(count: int, one: str, few: str, many: str) -> str:
    """Return Russian plural form for non-negative integer count."""
    n = abs(int(count)) % 100
    n1 = n % 10
    if 11 <= n <= 19:
        return many
    if n1 == 1:
        return one
    if 2 <= n1 <= 4:
        return few
    return many


def format_books_count_ru(count: int, lang: str = "ru") -> str:
    word = pluralize_ru(count, t("book_one", lang), t("book_few", lang), t("book_many", lang))
    return f"{count} {word}"


def format_authors_count_ru(count: int, lang: str = "ru") -> str:
    word = pluralize_ru(count, t("author_one", lang), t("author_few", lang), t("author_many", lang))
    return f"{count} {word}"


def format_short_date_ru(mtime: float) -> str:
    """Format POSIX timestamp as compact Russian date (e.g. '1 дек 2026')."""
    if mtime <= 0:
        return ""
    try:
        dt = datetime.fromtimestamp(mtime)
        mon = _RU_MONTHS[dt.month - 1]
        return f"{dt.day} {mon} {dt.year}"
    except Exception:
        return ""


def count_unique_authors(books: list[KindleBookItem]) -> int:
    keys = {_normalize_search_text(b.author) for b in books if b.author.strip()}
    return len(keys)


def filter_books(books: list[KindleBookItem], query: str) -> list[KindleBookItem]:
    """Filter Kindle books case-insensitively across title, author, format, and subfolder."""
    q = _normalize_search_text(query)
    if not q:
        return list(books)
    out: list[KindleBookItem] = []
    for book in books:
        haystack = " ".join(
            (
                _normalize_search_text(book.title),
                _normalize_search_text(book.author),
                _normalize_search_text(book.format_label),
                _normalize_search_text(book.subfolder),
            )
        )
        if q in haystack:
            out.append(book)
    return out


def sort_books(books: list[KindleBookItem], mode: str) -> list[KindleBookItem]:
    """Sort Kindle books by 'author', 'recent', or 'title'."""
    if mode == "recent":
        return sorted(books, key=lambda b: (-b.mtime, b.title.lower(), b.author.lower()))
    if mode == "title":
        return sorted(books, key=lambda b: (b.title.lower(), b.author.lower()))
    return sorted(books, key=lambda b: (b.author == "", _normalize_search_text(b.author), b.title.lower()))


def group_books_by_author(
    books: list[KindleBookItem],
    unknown_label: str,
) -> list[tuple[str, list[KindleBookItem]]]:
    """Group books case-insensitively by author, sorting named authors A-Z and unknown last."""
    buckets: dict[str, list[KindleBookItem]] = {}
    display_names: dict[str, str] = {}

    for book in books:
        raw_author = book.author.strip()
        if not raw_author:
            norm_key = ""
        else:
            norm_key = _normalize_search_text(raw_author)
            if norm_key not in display_names:
                display_names[norm_key] = raw_author
        buckets.setdefault(norm_key, []).append(book)

    named_keys = sorted(
        (k for k in buckets if k != ""),
        key=lambda k: display_names[k].lower(),
    )
    groups: list[tuple[str, list[KindleBookItem]]] = []
    for k in named_keys:
        items = sorted(buckets[k], key=lambda b: b.title.lower())
        groups.append((display_names[k], items))

    if "" in buckets:
        items = sorted(buckets[""], key=lambda b: b.title.lower())
        groups.append((unknown_label, items))

    return groups
