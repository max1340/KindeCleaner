"""Two-stage EPUB DOM post-processing using zipfile + lxml without corrupting code, tags, or attributes."""

from __future__ import annotations

import re
import zipfile
from pathlib import Path

from lxml import etree, html as lxml_html

from kindle_cleaner.rules import apply_text_rules

_SKIP_TAGS: frozenset[str] = frozenset(
    {"pre", "code", "style", "script", "svg", "title", "math", "kbd", "samp"}
)

_RE_GARBAGE_BLOCK = re.compile(
    r"^[ \t\u00a0]*(?:[=\-_~#*•·—–]{4,}|(?:[*\-~=_•·][ \t\u00a0]+){3,}[*\-~=_•·]?)[ \t\u00a0]*$"
)


def _local_name(tag: object) -> str:
    if not isinstance(tag, str):
        return ""
    if "}" in tag:
        return tag.split("}", 1)[1].lower()
    return tag.lower()


def _is_empty_paragraph(elem: etree._Element) -> bool:
    """Return True if <p> or <div> has no non-whitespace text and no meaningful child elements like <img>."""
    if _local_name(elem.tag) not in ("p", "div"):
        return False
    # Keep elements containing media, line breaks inside non-empty structures, or children with text
    for child in elem:
        cname = _local_name(child.tag)
        if cname in ("img", "svg", "image", "hr", "table", "ul", "ol", "blockquote", "pre", "h1", "h2", "h3", "h4"):
            return False
        if cname != "br":
            if not _is_empty_paragraph(child):
                return False
        if child.tail and child.tail.replace("\u00a0", " ").strip():
            return False
    text = (elem.text or "").replace("\u00a0", " ").strip()
    return text == ""


def _whole_element_text(elem: etree._Element) -> str:
    return "".join(elem.itertext()).replace("\u00a0", " ").strip()


def _walk_and_clean_text(elem: etree._Element, enabled_rules: dict[str, bool], in_skip: bool = False) -> None:
    """Recursively clean .text and .tail strings while skipping pre/code/style/script/svg subtrees."""
    tag_name = _local_name(elem.tag)
    skip_children = in_skip or (tag_name in _SKIP_TAGS)

    if not skip_children and elem.text:
        elem.text = apply_text_rules(elem.text, enabled_rules)

    for child in elem:
        _walk_and_clean_text(child, enabled_rules, in_skip=skip_children)
        # tail belongs to parent's context, so clean it unless parent itself is skipped
        if not skip_children and child.tail:
            child.tail = apply_text_rules(child.tail, enabled_rules)


def _remove_unwanted_paragraphs(root: etree._Element, enabled_rules: dict[str, bool], profile: str) -> None:
    """Remove garbage separator <p> blocks and excessive empty paragraphs."""
    remove_garbage = enabled_rules.get("remove_garbage_separators", False)
    remove_empty = enabled_rules.get("remove_empty_paragraphs", False)
    if not remove_garbage and not remove_empty:
        return

    for parent in root.iter():
        children = list(parent)
        if not children:
            continue
        consecutive_empty = 0
        for child in children:
            tag = _local_name(child.tag)
            if remove_garbage and tag in ("p", "div") and len(child) == 0:
                txt = _whole_element_text(child)
                if txt and _RE_GARBAGE_BLOCK.match(txt):
                    parent.remove(child)
                    continue

            if remove_empty and tag == "p" and _is_empty_paragraph(child):
                consecutive_empty += 1
                # In 'mild', keep at most 1 empty paragraph (to preserve poetry stanza / scene breaks)
                if profile == "mild":
                    if consecutive_empty > 1:
                        parent.remove(child)
                else:
                    parent.remove(child)
            else:
                consecutive_empty = 0


def clean_xhtml_bytes(raw_bytes: bytes, enabled_rules: dict[str, bool], profile: str) -> bytes:
    """Parse XHTML/HTML bytes, apply enabled DOM/text rules, and serialize back to UTF-8."""
    try:
        parser = etree.XMLParser(recover=True, remove_comments=False)
        root = etree.fromstring(raw_bytes, parser=parser)
        if root is None:
            return raw_bytes
        _walk_and_clean_text(root, enabled_rules)
        _remove_unwanted_paragraphs(root, enabled_rules, profile)
        return etree.tostring(
            root,
            encoding="utf-8",
            xml_declaration=True,
            pretty_print=False,
        )
    except Exception:
        # Fallback to HTML parser for malformed documents
        try:
            doc = lxml_html.fromstring(raw_bytes)
            _walk_and_clean_text(doc, enabled_rules)
            _remove_unwanted_paragraphs(doc, enabled_rules, profile)
            return lxml_html.tostring(doc, encoding="utf-8", method="xml")
        except Exception:
            return raw_bytes


def clean_epub(
    input_epub: Path,
    output_epub: Path,
    enabled_rules: dict[str, bool],
    profile: str,
) -> None:
    """Clean all XHTML/HTML documents inside an EPUB archive into output_epub."""
    output_epub.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(input_epub, "r") as zin, zipfile.ZipFile(output_epub, "w") as zout:
        infos = zin.infolist()

        # EPUB spec requires 'mimetype' to be first and uncompressed (ZIP_STORED)
        mimetype_infos = [i for i in infos if i.filename == "mimetype"]
        other_infos = [i for i in infos if i.filename != "mimetype"]

        for info in mimetype_infos:
            data = zin.read(info.filename)
            zout.writestr(info.filename, data, compress_type=zipfile.ZIP_STORED)

        for info in other_infos:
            data = zin.read(info.filename)
            lower_name = info.filename.lower()
            if lower_name.endswith((".xhtml", ".html", ".htm")):
                data = clean_xhtml_bytes(data, enabled_rules, profile)
            compress = (
                zipfile.ZIP_STORED
                if info.compress_type == zipfile.ZIP_STORED
                else zipfile.ZIP_DEFLATED
            )
            zout.writestr(info.filename, data, compress_type=compress)
