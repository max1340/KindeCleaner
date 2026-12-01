"""Cleaning rule catalog, profile presets, pure regex rules, and --search-replace builder."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

PROFILE_IDS: tuple[str, ...] = ("none", "mild", "normal", "aggressive")


@dataclass(frozen=True)
class RuleSpec:
    id: str
    group: str  # "text" | "layout" | "structure" | "pdf"
    title_key: str
    hint_key: str
    tier: str  # "epub_text" | "search_replace" | "calibre" | "metadata" | "pdf"


RULE_SPECS: tuple[RuleSpec, ...] = (
    # Text & spacing rules (Tier 3 / Tier 2)
    RuleSpec("remove_invisible_chars", "text", "rule_remove_invisible_chars", "rule_remove_invisible_chars_hint", "epub_text"),
    RuleSpec("normalize_nbsp", "text", "rule_normalize_nbsp", "rule_normalize_nbsp_hint", "epub_text"),
    RuleSpec("collapse_spaces", "text", "rule_collapse_spaces", "rule_collapse_spaces_hint", "epub_text"),
    RuleSpec("fix_punctuation_spaces", "text", "rule_fix_punctuation_spaces", "rule_fix_punctuation_spaces_hint", "epub_text"),
    RuleSpec("fix_glued_sentences", "text", "rule_fix_glued_sentences", "rule_fix_glued_sentences_hint", "epub_text"),
    RuleSpec("remove_garbage_separators", "text", "rule_remove_garbage_separators", "rule_remove_garbage_separators_hint", "epub_text"),
    RuleSpec("normalize_dialogue_dashes", "text", "rule_normalize_dialogue_dashes", "rule_normalize_dialogue_dashes_hint", "epub_text"),
    RuleSpec("smart_punctuation", "text", "rule_smart_punctuation", "rule_smart_punctuation_hint", "calibre"),
    # Layout, lines & margins (Tier 1 Calibre)
    RuleSpec("unwrap_lines", "layout", "rule_unwrap_lines", "rule_unwrap_lines_hint", "calibre"),
    RuleSpec("dehyphenate", "layout", "rule_dehyphenate", "rule_dehyphenate_hint", "calibre"),
    RuleSpec("remove_empty_paragraphs", "layout", "rule_remove_empty_paragraphs", "rule_remove_empty_paragraphs_hint", "calibre"),
    RuleSpec("normalize_indents", "layout", "rule_normalize_indents", "rule_normalize_indents_hint", "calibre"),
    RuleSpec("fix_margins", "layout", "rule_fix_margins", "rule_fix_margins_hint", "calibre"),
    # Structure, fonts & metadata (Tier 1 Calibre + metadata)
    RuleSpec("filter_css", "structure", "rule_filter_css", "rule_filter_css_hint", "calibre"),
    RuleSpec("build_toc", "structure", "rule_build_toc", "rule_build_toc_hint", "calibre"),
    RuleSpec("remove_first_image", "structure", "rule_remove_first_image", "rule_remove_first_image_hint", "calibre"),
    RuleSpec("fill_metadata", "structure", "rule_fill_metadata", "rule_fill_metadata_hint", "metadata"),
    # PDF specific
    RuleSpec("pdf_clean_headers", "pdf", "rule_pdf_clean_headers", "rule_pdf_clean_headers_hint", "pdf"),
)

ALL_RULE_IDS: tuple[str, ...] = tuple(spec.id for spec in RULE_SPECS)

PROFILE_DEFAULTS: dict[str, dict[str, bool]] = {
    "none": {rule_id: False for rule_id in ALL_RULE_IDS},
    "mild": {
        "remove_invisible_chars": True,
        "normalize_nbsp": True,
        "collapse_spaces": True,
        "fix_punctuation_spaces": True,
        "fix_glued_sentences": True,
        "remove_garbage_separators": True,
        "normalize_dialogue_dashes": True,
        "smart_punctuation": True,
        "unwrap_lines": False,
        "dehyphenate": False,
        "remove_empty_paragraphs": True,
        "normalize_indents": False,
        "fix_margins": False,
        "filter_css": False,
        "build_toc": True,
        "remove_first_image": False,
        "fill_metadata": True,
        "pdf_clean_headers": False,
    },
    "normal": {
        "remove_invisible_chars": True,
        "normalize_nbsp": True,
        "collapse_spaces": True,
        "fix_punctuation_spaces": True,
        "fix_glued_sentences": True,
        "remove_garbage_separators": True,
        "normalize_dialogue_dashes": True,
        "smart_punctuation": True,
        "unwrap_lines": True,
        "dehyphenate": True,
        "remove_empty_paragraphs": True,
        "normalize_indents": True,
        "fix_margins": True,
        "filter_css": True,
        "build_toc": True,
        "remove_first_image": False,
        "fill_metadata": True,
        "pdf_clean_headers": False,
    },
    "aggressive": {rule_id: True for rule_id in ALL_RULE_IDS},
}


def get_profile_rules(profile: str, overrides: dict[str, bool] | None = None) -> dict[str, bool]:
    """Return effective rule map for a profile with optional user overrides."""
    base = dict(PROFILE_DEFAULTS.get(profile, PROFILE_DEFAULTS["mild"]))
    if profile == "none" and not overrides:
        return base
    if overrides:
        for rule_id, enabled in overrides.items():
            if rule_id in base:
                base[rule_id] = bool(enabled)
    return base


def get_unwrap_factors(profile: str) -> tuple[str, str]:
    """Return (html_unwrap_factor, pdf_unwrap_factor) tuned to protect poetry in Mild/Normal."""
    if profile == "aggressive":
        return ("0.40", "0.45")
    # 0.65 preserves short lines (poetry, dialogue, epigraphs) while joining full-width wrapped prose
    return ("0.65", "0.55")


# ---------------------------------------------------------------------------
# Pure named text-cleaning rules
# ---------------------------------------------------------------------------

_RE_INVISIBLE = re.compile(r"[\ufeff\u200b\u200c\u200d\u2060\u00ad]")
_RE_NBSP = re.compile(r"[\u00a0\u202f\u2007\u2009]")
_RE_MULTI_SPACE = re.compile(r"[ \t]{2,}")
_RE_SPACE_BEFORE_PUNCT = re.compile(r"[ \t]+([,.;:!?])")
_RE_ELLIPSIS_SPACE = re.compile(r"\.\.\.(?=[А-ЯЁA-Zа-яёa-z])")
_RE_GARBAGE_LINE = re.compile(
    r"^[ \t]*(?:[=\-_~#*•·—–]{4,}|(?:[*\-~=_•·][ \t]+){3,}[*\-~=_•·]?)[ \t]*$"
)
_RE_THREE_BLANKS = re.compile(r"\n{3,}")
_RE_DIALOGUE_START = re.compile(r"^([ \t]*)(?:--?|–)(?=[ \t]+\S)", re.MULTILINE)
_RE_SPACED_HYPHEN = re.compile(r"(?<=\S)[ \t]+-[ \t]+(?=\S)")
_RE_DOUBLE_HYPHEN = re.compile(r"(?<!-)-{2,3}(?!-)")
_RE_CYRILLIC = re.compile(r"[А-Яа-яЁё]")

# Known abbreviations / short tokens before '.' where no space should be inserted
_PROTECTED_ABBREVS: frozenset[str] = frozenset(
    {
        "т.д",
        "т.п",
        "т.е",
        "н.э",
        "д.н",
        "к.ф",
        "e.g",
        "i.e",
        "etc",
        "mr",
        "mrs",
        "ms",
        "dr",
        "prof",
        "st",
        "vs",
        "inc",
        "ltd",
        "co",
        "г",
        "гг",
        "в",
        "вв",
        "ул",
        "пер",
        "пр",
        "стр",
        "рис",
        "табл",
        "гл",
        "см",
        "ср",
        "др",
        "им",
        "руб",
        "коп",
        "млн",
        "млрд",
        "тыс",
        "мин",
        "сек",
        "ч",
        "www",
        "http",
        "https",
    }
)

_PROTECTED_TLDS: frozenset[str] = frozenset(
    {"ru", "com", "org", "net", "edu", "gov", "io", "info", "biz", "ua", "by", "kz", "de", "uk", "html", "htm", "pdf", "epub", "azw3"}
)

_RE_GLUED_DOT = re.compile(
    r"([A-Za-zА-Яа-яЁё0-9._-]+)\.([А-ЯЁA-Z][а-яёa-z]+)"
)


def remove_invisible_chars(text: str) -> str:
    """Strip BOM, zero-width characters, and soft hyphens."""
    return _RE_INVISIBLE.sub("", text)


def normalize_nbsp(text: str) -> str:
    """Replace non-breaking and thin/figure spaces with standard ASCII spaces."""
    return _RE_NBSP.sub(" ", text)


def collapse_spaces(text: str) -> str:
    """Collapse repeated horizontal spaces and trim line-edge whitespace."""
    lines = text.splitlines()
    had_trailing_nl = text.endswith("\n")
    cleaned: list[str] = []
    for line in lines:
        stripped = _RE_MULTI_SPACE.sub(" ", line.strip(" \t"))
        cleaned.append(stripped)
    result = "\n".join(cleaned)
    if had_trailing_nl and not result.endswith("\n"):
        result += "\n"
    return result


def fix_punctuation_spaces(text: str) -> str:
    """Remove stray whitespace before punctuation marks (, . ; : ! ?)."""
    # Protect space after ellipsis or before dash by only removing spaces directly before , . ; : ! ?
    return _RE_SPACE_BEFORE_PUNCT.sub(r"\1", text)


def fix_glued_sentences(text: str) -> str:
    """Insert missing space after period in glued sentences without breaking URLs, numbers, or abbreviations."""

    def _replace(match: re.Match[str]) -> str:
        left = match.group(1)
        right = match.group(2)

        # Skip ellipses like "...Слово" (left ends with '.' or empty)
        if left.endswith("."):
            return match.group(0)

        # Skip URLs / emails / domains
        lower_left = left.lower()
        if "://" in lower_left or "@" in lower_left or lower_left.startswith("www"):
            return match.group(0)
        if right.lower() in _PROTECTED_TLDS:
            return match.group(0)

        # Skip numbers / version numbers like 3.14 or v1.2Beta
        if left[-1].isdigit():
            return match.group(0)

        # Skip single-letter initials like "А.С.Пушкин" -> wait: "А.С." has 1-letter segments
        last_segment = left.rsplit(".", 1)[-1]
        if len(last_segment) <= 1:
            return match.group(0)

        # Skip known abbreviations (check full token and last segment)
        if lower_left in _PROTECTED_ABBREVS or last_segment.lower() in _PROTECTED_ABBREVS:
            return match.group(0)

        return f"{left}. {right}"

    return _RE_GLUED_DOT.sub(_replace, text)


def remove_garbage_separators(text: str) -> str:
    """Remove decorative/garbage separator lines and collapse 3+ blank lines to 2 newlines."""
    lines = text.splitlines()
    had_trailing_nl = text.endswith("\n")
    kept: list[str] = []
    for line in lines:
        if _RE_GARBAGE_LINE.match(line):
            kept.append("")
        else:
            kept.append(line)
    result = "\n".join(kept)
    result = _RE_THREE_BLANKS.sub("\n\n", result)
    if had_trailing_nl and not result.endswith("\n"):
        result += "\n"
    return result.strip("\n") + ("\n" if had_trailing_nl and result.strip("\n") else "")


def normalize_dialogue_dashes(text: str) -> str:
    """Normalize dialogue-leading hyphens and spaced hyphens into em-dashes."""
    result = _RE_DIALOGUE_START.sub(r"\1—", text)
    result = _RE_SPACED_HYPHEN.sub(" — ", result)
    return result


def smart_punctuation(text: str) -> str:
    """Convert '--'/'---' to em-dash and straight quotes to Russian «ёлочки» (for Cyrillic text) or curly quotes."""
    result = _RE_DOUBLE_HYPHEN.sub("—", text)
    has_cyrillic = bool(_RE_CYRILLIC.search(result))
    open_q = "«" if has_cyrillic else "“"
    close_q = "»" if has_cyrillic else "”"

    # Replace straight double quotes contextually
    out: list[str] = []
    depth = 0
    length = len(result)
    for i, ch in enumerate(result):
        if ch != '"':
            out.append(ch)
            continue
        prev_ch = result[i - 1] if i > 0 else ""
        next_ch = result[i + 1] if i + 1 < length else ""
        is_opening = (
            i == 0
            or prev_ch in " \t\n\r([{\u00a0—–-"
            or (depth == 0 and next_ch not in " \t\n\r.,;:!?)]}»”")
        )
        if is_opening:
            if has_cyrillic and depth > 0:
                out.append("„")
            else:
                out.append(open_q)
            depth += 1
        else:
            if has_cyrillic and depth > 1:
                out.append("“")
            else:
                out.append(close_q)
            depth = max(0, depth - 1)
    return "".join(out)


TEXT_RULE_FUNCTIONS: dict[str, Callable[[str], str]] = {
    "remove_invisible_chars": remove_invisible_chars,
    "normalize_nbsp": normalize_nbsp,
    "collapse_spaces": collapse_spaces,
    "fix_punctuation_spaces": fix_punctuation_spaces,
    "fix_glued_sentences": fix_glued_sentences,
    "remove_garbage_separators": remove_garbage_separators,
    "normalize_dialogue_dashes": normalize_dialogue_dashes,
    "smart_punctuation": smart_punctuation,
}

# Deterministic execution order for text rules
TEXT_RULE_ORDER: tuple[str, ...] = (
    "remove_invisible_chars",
    "normalize_nbsp",
    "collapse_spaces",
    "fix_punctuation_spaces",
    "fix_glued_sentences",
    "remove_garbage_separators",
    "normalize_dialogue_dashes",
    "smart_punctuation",
)


def apply_text_rules(text: str, enabled_rules: dict[str, bool]) -> str:
    """Apply enabled pure text cleaning rules in deterministic order."""
    result = text
    for rule_id in TEXT_RULE_ORDER:
        if enabled_rules.get(rule_id, False):
            func = TEXT_RULE_FUNCTIONS[rule_id]
            result = func(result)
    return result


def needs_epub_postprocessing(enabled_rules: dict[str, bool], profile: str) -> bool:
    """Return True if any Tier-3 EPUB DOM text rule is enabled."""
    if profile == "none" and not any(enabled_rules.values()):
        return False
    return any(
        enabled_rules.get(spec.id, False)
        for spec in RULE_SPECS
        if spec.tier == "epub_text"
    )


def build_search_replace_rules(enabled_rules: dict[str, bool]) -> list[tuple[str, str]]:
    """Build Calibre --search-replace regex pairs for HTML-level cleanup."""
    pairs: list[tuple[str, str]] = []
    if enabled_rules.get("remove_invisible_chars", False):
        pairs.append((r"[\ufeff\u200b\u200c\u200d\u2060\u00ad]+", ""))
    if enabled_rules.get("remove_garbage_separators", False):
        pairs.append(
            (
                r"<p[^>]*>\s*(?:[=\-_~#*•·—–]{4,}|(?:[*\-~=_•·]\s+){3,}[*\-~=_•·]?)\s*</p>",
                "",
            )
        )
    if enabled_rules.get("collapse_spaces", False):
        pairs.append((r" {2,}", " "))
    return pairs


def write_search_replace_file(
    enabled_rules: dict[str, bool],
    dest_path: Path,
) -> Path | None:
    """Write alternating search/replace lines to UTF-8 file for Calibre, or return None."""
    pairs = build_search_replace_rules(enabled_rules)
    if not pairs:
        return None
    lines: list[str] = []
    for pattern, replacement in pairs:
        lines.append(pattern)
        lines.append(replacement)
    dest_path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return dest_path
