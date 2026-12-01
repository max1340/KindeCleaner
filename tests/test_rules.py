"""Before/after unit tests for all named cleaning rules and profile presets."""

from __future__ import annotations

from kindle_cleaner.rules import (
    apply_text_rules,
    collapse_spaces,
    fix_glued_sentences,
    fix_punctuation_spaces,
    get_profile_rules,
    get_unwrap_factors,
    normalize_dialogue_dashes,
    normalize_nbsp,
    remove_garbage_separators,
    remove_invisible_chars,
    smart_punctuation,
)


def test_remove_invisible_chars() -> None:
    before = "\ufeffСлово\u00adпере\u200bнос\u200cи\u200dтекс\u2060т"
    after = remove_invisible_chars(before)
    assert after == "Словопереноситекст"


def test_normalize_nbsp() -> None:
    before = "Глава\u00a01.\u202fТекст\u2007дальше"
    after = normalize_nbsp(before)
    assert after == "Глава 1. Текст дальше"


def test_collapse_spaces() -> None:
    before = "   Первая   строка\t\tс пробелами   \n  Вторая   строка\n"
    after = collapse_spaces(before)
    assert after == "Первая строка с пробелами\nВторая строка\n"


def test_fix_punctuation_spaces() -> None:
    before = "Привет , мир ! Как дела ? Всё хорошо ; да : вот ."
    after = fix_punctuation_spaces(before)
    assert after == "Привет, мир! Как дела? Всё хорошо; да: вот."


def test_fix_glued_sentences_preserves_safe_tokens() -> None:
    before = (
        "Первое предложение.Второе предложение. "
        "См. т.д. и т.п. или e.g.Пример. "
        "Версия 3.14 вышла на www.example.com и https://site.ru/Test. "
        "Многоточие...Слово и инициалы А.С.Пушкин."
    )
    after = fix_glued_sentences(before)
    assert "Первое предложение. Второе предложение." in after
    assert "т.д." in after
    assert "т.п." in after
    assert "3.14" in after
    assert "www.example.com" in after
    assert "https://site.ru/Test" in after
    assert "...Слово" in after
    assert "А.С.Пушкин" in after


def test_remove_garbage_separators_and_blank_lines() -> None:
    before = "Абзац 1\n\n\n\n=====\n-----  \n* * * *\n\n\nАбзац 2\n"
    after = remove_garbage_separators(before)
    assert after == "Абзац 1\n\nАбзац 2\n"


def test_normalize_dialogue_dashes() -> None:
    before = "- Привет!\n  -- Как дела?\nОн сказал - и ушёл."
    after = normalize_dialogue_dashes(before)
    assert after == "— Привет!\n  — Как дела?\nОн сказал — и ушёл."


def test_smart_punctuation_cyrillic_and_latin() -> None:
    before_ru = 'Он сказал: "Привет -- как дела?"'
    after_ru = smart_punctuation(before_ru)
    assert after_ru == "Он сказал: «Привет — как дела?»"

    before_en = 'He said: "Hello -- world"'
    after_en = smart_punctuation(before_en)
    assert after_en == "He said: “Hello — world”"


def test_apply_text_rules_respects_toggles() -> None:
    raw = "  Привет , мир.Начало  "
    no_glued = apply_text_rules(raw, {"collapse_spaces": True, "fix_punctuation_spaces": True, "fix_glued_sentences": False})
    assert no_glued == "Привет, мир.Начало"

    with_glued = apply_text_rules(raw, {"collapse_spaces": True, "fix_punctuation_spaces": True, "fix_glued_sentences": True})
    assert with_glued == "Привет, мир. Начало"


def test_profiles_protect_poetry() -> None:
    none_rules = get_profile_rules("none")
    assert not any(none_rules.values())

    mild_rules = get_profile_rules("mild")
    assert mild_rules["unwrap_lines"] is False
    assert mild_rules["dehyphenate"] is False
    assert mild_rules["filter_css"] is False
    assert mild_rules["fix_glued_sentences"] is True

    normal_rules = get_profile_rules("normal")
    assert normal_rules["unwrap_lines"] is True
    assert normal_rules["filter_css"] is True
    assert normal_rules["pdf_clean_headers"] is False
    html_factor, _ = get_unwrap_factors("normal")
    assert float(html_factor) >= 0.6

    aggressive_rules = get_profile_rules("aggressive")
    assert all(aggressive_rules.values())
