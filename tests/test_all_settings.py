"""Comprehensive end-to-end tests covering every setting in SettingsDialog & AppSettings."""

from __future__ import annotations

import json
import types
from pathlib import Path
from types import SimpleNamespace

import pytest

import main as app_main
from kindle_cleaner.calibre import find_ebook_convert
from kindle_cleaner.config import AppSettings, load_settings, save_settings
from kindle_cleaner.converter import build_calibre_args, convert_book
from kindle_cleaner.i18n import t
from kindle_cleaner.kindle_device import sanitize_kindle_subdir
from kindle_cleaner.rules import (
    ALL_RULE_IDS,
    PROFILE_DEFAULTS,
    apply_text_rules,
    build_search_replace_rules,
    needs_epub_postprocessing,
)


def _wait_ui(root, ms: int = 160) -> None:
    done = False

    def _mark() -> None:
        nonlocal done
        done = True

    root.after(ms, _mark)
    while not done:
        root.update()


def test_all_settings_fields_persistence_and_sanitization(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path))

    assert sanitize_kindle_subdir(r' "E:\documents\Downloads" ') == r"documents\Downloads"
    assert sanitize_kindle_subdir("Downloads") == r"documents\Downloads"
    assert sanitize_kindle_subdir("documents/Books:2026?*") == r"documents\Books2026"
    assert sanitize_kindle_subdir(r"..\..") == r"documents\Downloads"

    custom_dir = tmp_path / "MyBooksOut"
    cfg = AppSettings(
        default_profile="aggressive",
        profile_overrides={
            "mild": {"unwrap_lines": True},
            "aggressive": {"pdf_clean_headers": False, "smart_punctuation": False},
        },
        output_mode="custom",
        custom_output_dir=str(custom_dir),
        keep_uncleaned_copy=True,
        auto_close_context_menu=False,
        auto_send_to_kindle=True,
        kindle_target_folder="Книги/Фантастика",
        window_geometry="880x640+100+100",
        window_maximized=False,
    )
    save_settings(cfg)
    loaded = load_settings()

    assert loaded.default_profile == "aggressive"
    assert loaded.output_mode == "custom"
    assert loaded.resolve_output_dir(tmp_path / "book.fb2") == custom_dir
    assert loaded.keep_uncleaned_copy is True
    assert loaded.auto_close_context_menu is False
    assert loaded.auto_send_to_kindle is True
    assert loaded.kindle_target_folder == r"documents\Книги\Фантастика"

    # Per-profile override isolation
    assert loaded.get_effective_rules("none") == {rid: False for rid in ALL_RULE_IDS}
    assert loaded.get_effective_rules("mild")["unwrap_lines"] is True
    assert loaded.get_effective_rules("normal")["unwrap_lines"] is True
    assert loaded.get_effective_rules("normal")["pdf_clean_headers"] is False
    assert loaded.get_effective_rules("aggressive")["pdf_clean_headers"] is False
    assert loaded.get_effective_rules("aggressive")["smart_punctuation"] is False

    # Empty custom_output_dir falls back safely to alongside
    bad_cfg = tmp_path / "bad_custom.json"
    bad_cfg.write_text(
        json.dumps({"output_mode": "custom", "custom_output_dir": "   ", "ui_theme_version": 2}),
        encoding="utf-8",
    )
    sanitized = load_settings(bad_cfg)
    assert sanitized.output_mode == "alongside"
    assert sanitized.resolve_output_dir(tmp_path / "book.fb2") is None


def test_every_individual_rule_toggle_has_concrete_effect(tmp_path: Path) -> None:
    assert len(ALL_RULE_IDS) == 18

    sample_text = (
        "\ufeffПривет\u00ad,\u00a0\u00a0мир !Конец.Начало  \n"
        "=====\n"
        '- Привет - сказал "он".'
    )
    # Toggling each Tier-3 EPUB text rule changes cleaned output vs disabled state
    text_rule_inputs = {
        "remove_invisible_chars": "abc\u00ad\u200bdef",
        "normalize_nbsp": "слово\u00a0текст",
        "collapse_spaces": "два  пробела",
        "fix_punctuation_spaces": "привет , мир !",
        "fix_glued_sentences": "Конец.Начало",
        "remove_garbage_separators": "абзац 1\n=====\nабзац 2",
        "normalize_dialogue_dashes": "- Привет — да - ответил он",
        "smart_punctuation": 'Привет "мир"--тест',
    }
    for rule_id, text_in in text_rule_inputs.items():
        off_rules = {rid: False for rid in ALL_RULE_IDS}
        on_rules = {rid: (rid == rule_id) for rid in ALL_RULE_IDS}
        assert apply_text_rules(text_in, off_rules) == text_in
        assert apply_text_rules(text_in, on_rules) != text_in
        if rule_id != "smart_punctuation":
            assert needs_epub_postprocessing(on_rules, "mild") is True
            assert needs_epub_postprocessing(off_rules, "mild") is False

    # Search-replace pairs respond to their specific rules
    sr_on = build_search_replace_rules({"collapse_spaces": True, "remove_invisible_chars": True, "remove_garbage_separators": True})
    assert len(sr_on) == 3
    assert build_search_replace_rules({rid: False for rid in ALL_RULE_IDS}) == []

    # Calibre CLI flags & metadata respond to all remaining rules
    src = tmp_path / "Книга.fb2"
    out = tmp_path / "Книга.azw3"
    pdf_src = tmp_path / "Сканы.pdf"

    base_off = {rid: False for rid in ALL_RULE_IDS}
    args_off = build_calibre_args(src, out, ".fb2", base_off, "normal")
    assert "--smarten-punctuation" not in args_off
    assert "--filter-css=font-family,color,background-color,font-size" not in args_off
    assert "--remove-first-image" not in args_off
    assert "--disable-remove-fake-margins" in args_off
    assert "--enable-heuristics" not in args_off

    for flag_rule, expected_substr in (
        ("smart_punctuation", "--smarten-punctuation"),
        ("unwrap_lines", "--html-unwrap-factor="),
        ("dehyphenate", "--enable-heuristics"),
        ("remove_empty_paragraphs", "--remove-paragraph-spacing"),
        ("normalize_indents", "--change-justification=justify"),
        ("fix_margins", "--margin-top=5"),
        ("filter_css", "--filter-css="),
        ("build_toc", "--chapter="),
        ("remove_first_image", "--remove-first-image"),
    ):
        rules = {rid: (rid == flag_rule) for rid in ALL_RULE_IDS}
        built = build_calibre_args(src, out, ".fb2", rules, "normal")
        assert any(expected_substr in a for a in built), f"{flag_rule} missing {expected_substr}: {built}"

    # Verify dehyphenate off vs on explicitly differs via --disable-dehyphenate
    dehyph_on = build_calibre_args(src, out, ".fb2", {"unwrap_lines": True, "dehyphenate": True}, "normal")
    dehyph_off = build_calibre_args(src, out, ".fb2", {"unwrap_lines": True, "dehyphenate": False}, "normal")
    assert "--disable-dehyphenate" not in dehyph_on
    assert "--disable-dehyphenate" in dehyph_off

    # Verify fill_metadata toggle
    meta_on = build_calibre_args(src, out, ".fb2", {"fill_metadata": True}, "mild")
    meta_off = build_calibre_args(src, out, ".fb2", {"fill_metadata": False}, "mild")
    assert any(a.startswith("--title=") for a in meta_on)
    assert not any(a.startswith("--title=") for a in meta_off)

    # Verify pdf_clean_headers toggle
    pdf_on = build_calibre_args(pdf_src, out, ".pdf", {"pdf_clean_headers": True}, "aggressive")
    pdf_off = build_calibre_args(pdf_src, out, ".pdf", {"pdf_clean_headers": False}, "aggressive")
    assert "--pdf-header-skip=-1" in pdf_on
    assert "--pdf-header-skip=-1" not in pdf_off

    # Verify 'none' profile returns empty text changes & minimal Calibre args
    assert apply_text_rules(sample_text, {rid: False for rid in ALL_RULE_IDS}) == sample_text


def test_real_conversion_custom_output_dir_and_compare_mode(tmp_path: Path) -> None:
    calibre = find_ebook_convert()
    if calibre is None:
        pytest.skip("Calibre ebook-convert.exe is not installed")

    src_dir = tmp_path / "src"
    out_dir = tmp_path / "custom_out"
    src_dir.mkdir()
    src = src_dir / "Тестовый Автор - Пользовательская Папка.fb2"
    src.write_text(
        """<?xml version="1.0" encoding="utf-8"?>
<FictionBook xmlns="http://www.gribuser.ru/xml/fictionbook/2.0">
  <description><title-info><book-title></book-title></title-info></description>
  <body><section><p>Первый   абзац ,проверка.</p></section></body>
</FictionBook>
""",
        encoding="utf-8",
    )

    cfg = AppSettings(
        default_profile="mild",
        output_mode="custom",
        custom_output_dir=str(out_dir),
        keep_uncleaned_copy=True,
    )
    resolved_out = cfg.resolve_output_dir(src)
    assert resolved_out == out_dir

    result = convert_book(
        src,
        profile=cfg.default_profile,
        enabled_rules=cfg.get_effective_rules(),
        output_dir=resolved_out,
        keep_uncleaned_copy=cfg.keep_uncleaned_copy,
        ebook_convert_path=calibre,
    )

    assert result.output_path.parent == out_dir
    assert result.output_path.is_file()
    assert result.uncleaned_path is not None
    assert result.uncleaned_path.parent == out_dir
    assert result.uncleaned_path.is_file()
    assert " (без чистки)" in result.uncleaned_path.stem
    assert list(src_dir.glob("*.azw3")) == []


def test_auto_close_context_menu_branching(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path))
    book = tmp_path / "book.fb2"
    book.write_text("<FictionBook/>", encoding="utf-8")

    # Case 1: auto_close_context_menu=True -> headless run, GUI not opened
    save_settings(AppSettings(auto_close_context_menu=True))
    headless_calls: list[list[Path]] = []
    monkeypatch.setattr(app_main, "_run_headless_context_menu", lambda files: headless_calls.append(files) or 0)
    rc = app_main.main([str(book)])
    assert rc == 0
    assert headless_calls == [[book]]

    # Case 2: auto_close_context_menu=False -> GUI opened with initial_files
    save_settings(AppSettings(auto_close_context_menu=False))
    gui_opened: list[list[Path] | None] = []

    class _FakeApp:
        def __init__(self, initial_files=None) -> None:
            gui_opened.append(initial_files)

        def mainloop(self) -> None:
            pass

    monkeypatch.setattr("kindle_cleaner.gui.app.KindleCleanerApp", _FakeApp)
    rc2 = app_main.main([str(book)])
    assert rc2 == 0
    assert gui_opened == [[book]]


def test_gui_settings_dialog_walkthrough_and_no_emojis(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path))
    # Never probe live hardware Kindle E:\ during automated GUI walkthrough
    monkeypatch.setattr("kindle_cleaner.gui.app.detect_kindle", lambda **_kw: None)
    monkeypatch.setattr("kindle_cleaner.gui.app.find_ebook_convert", lambda: None)
    monkeypatch.setattr("kindle_cleaner.gui.app.check_for_update", lambda: None)

    from kindle_cleaner.gui import dialogs as gui_dialogs
    from kindle_cleaner.gui.app import KindleCleanerApp
    from kindle_cleaner.gui.dialogs import CalibreMissingDialog, ProfileHelpDialog, UpdateDialog
    from kindle_cleaner.gui.queue_card import QueueCard, QueueItemState
    from kindle_cleaner.gui.settings_dialog import SettingsDialog
    from kindle_cleaner.updater import UpdateInfo

    monkeypatch.setattr(KindleCleanerApp, "_show_calibre_missing_dialog", lambda _self: None)
    app = KindleCleanerApp()
    app.update()

    try:
        # 0. Verify empty state: DropZone is expanded hero, queue & empty counter hidden, auto-send hidden when disconnected
        assert app._drop_zone.is_compact is False
        assert not app._queue_container.winfo_ismapped()
        assert not app._counter_label.winfo_ismapped()
        assert not app._clear_done_btn.winfo_ismapped()
        assert not app._auto_send_chk.winfo_ismapped()

        # ContrastSegmentedButton gives white text on active dark graphite pill
        mild_lbl = t("profile_mild", "ru")
        normal_lbl = t("profile_normal", "ru")
        assert app._profile_selector._buttons_dict[mild_lbl].cget("text_color") == app._palette.seg_selected_text
        app._profile_selector._buttons_dict[normal_lbl].invoke()
        assert load_settings().default_profile == "normal"
        assert app._profile_selector._buttons_dict[normal_lbl].cget("text_color") == app._palette.seg_selected_text
        assert app._profile_selector._buttons_dict[mild_lbl].cget("text_color") == app._palette.seg_text

        # Reset back to mild for the rest of the walkthrough
        app._profile_selector._buttons_dict[mild_lbl].invoke()
        assert load_settings().default_profile == "mild"

        # 1. Open SettingsDialog and verify clean collapsed initial layout on HiDPI
        dlg = SettingsDialog(
            app,
            settings=app._settings,
            palette=app._palette,
            on_apply=app._apply_new_settings,
        )
        _wait_ui(app, 200)
        dlg_h = dlg.winfo_height()
        assert dlg._advanced_expanded is False
        assert not dlg._advanced_body.winfo_ismapped()
        assert dlg._save_btn.winfo_height() >= 30
        assert dlg._save_btn.winfo_rooty() + dlg._save_btn.winfo_height() <= dlg.winfo_rooty() + dlg_h + 2
        assert dlg._reset_btn.winfo_height() >= 30

        # Expand advanced section ("Тонкая настройка чистки") and verify white active Kindle folder entry
        dlg._toggle_advanced()
        app.update_idletasks()
        assert dlg._advanced_expanded is True
        assert dlg._advanced_body.winfo_ismapped()
        assert dlg._kindle_folder_entry.cget("fg_color") == app._palette.input_bg

        # 2. Custom output validation rejects empty custom path without closing
        dlg._output_mode_var.set("custom")
        dlg._sync_custom_dir_state()
        assert dlg._custom_dir_entry.cget("fg_color") == app._palette.input_bg
        dlg._custom_dir_var.set("   ")
        dlg._handle_save()
        app.update_idletasks()
        assert dlg.winfo_exists()
        assert dlg._status_label.cget("text") == t("err_invalid_custom_dir", "ru")

        # 3. Switching profiles in advanced block: 'none' disables & unchecks all 18 rules; edits per profile persist
        dlg._rule_vars["unwrap_lines"].set(True)
        assert dlg._rule_checkboxes["unwrap_lines"].cget("state") == "normal"

        dlg._profile_var.set(t("profile_none", "ru"))
        dlg._on_advanced_profile_changed(t("profile_none", "ru"))
        for rid in ALL_RULE_IDS:
            assert dlg._rule_vars[rid].get() is False
            assert dlg._rule_checkboxes[rid].cget("state") == "disabled"

        dlg._profile_var.set(t("profile_aggressive", "ru"))
        dlg._on_advanced_profile_changed(t("profile_aggressive", "ru"))
        assert dlg._rule_checkboxes["pdf_clean_headers"].cget("state") == "normal"
        dlg._rule_vars["pdf_clean_headers"].set(False)

        dlg._profile_var.set(t("profile_mild", "ru"))
        dlg._on_advanced_profile_changed(t("profile_mild", "ru"))
        assert dlg._rule_vars["unwrap_lines"].get() is True

        # Set valid custom output dir + options and Save (main window default_profile remains 'mild')
        out_dir = tmp_path / "BooksOut"
        dlg._custom_dir_var.set(str(out_dir))
        dlg._compare_var.set(True)
        dlg._autoclose_var.set(False)
        dlg._auto_send_kindle_var.set(True)
        dlg._kindle_folder_var.set(r"E:\documents\МояПолка")
        dlg._handle_save()
        app.update()

        assert out_dir.is_dir()
        reloaded = load_settings()
        assert reloaded.default_profile == "mild"
        assert reloaded.output_mode == "custom"
        assert reloaded.custom_output_dir == str(out_dir)
        assert reloaded.keep_uncleaned_copy is True
        assert reloaded.auto_close_context_menu is False
        assert reloaded.auto_send_to_kindle is True
        assert reloaded.kindle_target_folder == r"documents\МояПолка"
        assert reloaded.profile_overrides["mild"]["unwrap_lines"] is True
        assert reloaded.profile_overrides["aggressive"]["pdf_clean_headers"] is False
        assert app._auto_send_var.get() is True

        # 4. Reset in dialog + Cancel must NOT wipe saved settings!
        dlg2 = SettingsDialog(
            app,
            settings=app._settings,
            palette=app._palette,
            on_apply=app._apply_new_settings,
        )
        _wait_ui(app, 180)
        dlg2._handle_reset()
        assert dlg2._output_mode_var.get() == "alongside"
        dlg2._handle_cancel()
        app.update()

        still_saved = load_settings()
        assert still_saved.output_mode == "custom"
        assert still_saved.keep_uncleaned_copy is True

        # 5. Reset in dialog + Save DOES reset saved settings cleanly!
        dlg3 = SettingsDialog(
            app,
            settings=app._settings,
            palette=app._palette,
            on_apply=app._apply_new_settings,
        )
        _wait_ui(app, 180)
        dlg3._handle_reset()
        dlg3._handle_save()
        app.update()

        reset_saved = load_settings()
        assert reset_saved.default_profile == "mild"
        assert reset_saved.output_mode == "alongside"
        assert reset_saved.keep_uncleaned_copy is False
        assert reset_saved.auto_close_context_menu is True
        assert reset_saved.auto_send_to_kindle is False
        assert reset_saved.kindle_target_folder == r"documents\Downloads"
        assert reset_saved.profile_overrides == {}

        # 6. ProfileHelpDialog marks active profile dynamically + UpdateDialog renders changelog cleanly
        help_dlg = ProfileHelpDialog(app, app._palette, "ru", active_profile="normal")
        _wait_ui(app, 120)
        help_dlg.destroy()
        app.update()
        app._queue_scroll._mouse_wheel_all(SimpleNamespace(widget="stale_tk_path", delta=-120))

        fake_update = UpdateInfo(
            version="1.2.0",
            tag_name="v1.2.0",
            changelog="— Улучшена склейка диалогов\n— Добавлен просмотр обновлений",
            download_url="https://github.com/max1340/KindeCleaner/releases/download/v1.2.0/KindleCleaner.exe",
            asset_name="KindleCleaner.exe",
            asset_size=27_000_000,
            sha256="0" * 64,
            html_url="https://github.com/max1340/KindeCleaner/releases/tag/v1.2.0",
        )
        app._set_available_update(fake_update, auto_popup=True)
        _wait_ui(app, 120)
        assert app._update_btn.cget("text") == t("btn_update_available", "ru", version="1.2.0")
        assert app._update_btn.winfo_ismapped()
        assert app._update_dialog is not None and app._update_dialog.winfo_exists()
        changelog_text = app._update_dialog._changelog_box.get("1.0", "end").strip()
        assert "Улучшена склейка диалогов" in changelog_text
        app._update_dialog.destroy()
        app.update()
        assert app._update_btn.winfo_ismapped()

        # Calling again with auto_popup=True for the same version must NOT re-open the dialog
        app._set_available_update(fake_update, auto_popup=True)
        _wait_ui(app, 60)
        assert app._update_dialog is None or not app._update_dialog.winfo_exists()
        app._set_available_update(None)
        app.update()

        # 7. Verify DropZone becomes compact on QueueCard addition, card height stays compact during 'converting',
        #    and action button labels match Kindle connected / duplicate / disconnected states.
        try:
            scale = max(1.0, float(app._get_window_scaling()))
        except Exception:
            scale = 1.0
        src = tmp_path / "garri-potter-i-filosofskij-kamen_RuLit_Net_85297.fb2"
        src.write_text("dummy", encoding="utf-8")
        out = tmp_path / "garri-potter-i-filosofskij-kamen_RuLit_Net_85297.azw3"
        out.write_bytes(b"AZW3")
        st = QueueItemState(
            item_id="card1",
            source_path=src,
            status="waiting",
            title=src.stem,
            author="",
        )
        card = QueueCard(
            app._queue_scroll,
            state=st,
            palette=app._palette,
            lang="ru",
            on_select=lambda _i: None,
            on_remove=lambda _i: None,
            on_show_in_folder=lambda _p: None,
            on_open_file=lambda _p: None,
            on_edit_meta=lambda _i: None,
            on_send_to_kindle=lambda _i: None,
            kindle_connected=False,
        )
        card.pack(fill="x", padx=6, pady=5)
        app._items["card1"] = st
        app._cards["card1"] = card
        app._refresh_empty_and_counter()
        _wait_ui(app, 100)
        assert app._drop_zone.is_compact is True
        assert app._queue_container.winfo_ismapped()
        assert app._counter_label.winfo_ismapped()
        waiting_h = card.winfo_height()

        st.status = "converting"
        card.refresh_state()
        _wait_ui(app, 100)
        converting_h = card.winfo_height()

        st.status = "done"
        st.output_path = out
        st.title = "Гарри Поттер и философский камень"
        st.author = "Джоанн Кэтлин Роулинг"
        card.refresh_state()
        _wait_ui(app, 100)
        done_h = card.winfo_height()

        # When Kindle disconnected, primary accent button is 'Превью' and 'Показать в папке' is secondary
        assert card._preview_btn.cget("text") == t("btn_preview", "ru")
        assert card._preview_btn.cget("fg_color") == app._palette.accent

        # When Kindle connected and already_on_kindle=True, primary button reads 'Заменить на Kindle' and 'Превью' is secondary
        st.already_on_kindle = True
        card.set_kindle_connected(True)
        _wait_ui(app, 60)
        assert card._kindle_btn.cget("text") == t("btn_replace_on_kindle", "ru")
        assert card._preview_btn.cget("fg_color") == app._palette.card

        assert converting_h <= waiting_h + int(24 * scale), f"converting={converting_h} vs waiting={waiting_h}"
        assert converting_h <= done_h + int(24 * scale), f"converting={converting_h} vs done={done_h}"
        assert converting_h < int(120 * scale), f"card inflated to {converting_h}px at scale {scale}"

        # 7b. CalibreMissingDialog fits on HiDPI, runs auto-install flow cleanly, and triggers on_installed
        fake_calibre_exe = tmp_path / "MockCalibre" / "ebook-convert.exe"
        fake_calibre_exe.parent.mkdir(parents=True)
        fake_calibre_exe.write_text("exe", encoding="utf-8")
        installed_results: list[Path] = []

        def _fake_auto_install(stage_cb=None, cancel_event=None) -> Path:
            if stage_cb is not None:
                stage_cb("preparing", 0, 0)
                stage_cb("downloading", 1024, 2048)
                stage_cb("installing", 0, 0)
            return fake_calibre_exe

        monkeypatch.setattr(gui_dialogs, "install_calibre_automatically", _fake_auto_install)
        cal_dlg = CalibreMissingDialog(
            app,
            app._palette,
            "ru",
            on_recheck=lambda: None,
            on_installed=lambda p: installed_results.append(p),
        )
        _wait_ui(app, 140)
        cal_w = cal_dlg.winfo_width()
        cal_h = cal_dlg.winfo_height()
        assert cal_dlg._auto_btn.winfo_rootx() + cal_dlg._auto_btn.winfo_width() <= cal_dlg.winfo_rootx() + cal_w
        assert cal_dlg._close_btn.winfo_rootx() + cal_dlg._close_btn.winfo_width() <= cal_dlg.winfo_rootx() + cal_w
        assert cal_dlg._auto_btn.winfo_rooty() + cal_dlg._auto_btn.winfo_height() <= cal_dlg.winfo_rooty() + cal_h + 2

        cal_dlg._auto_btn.invoke()
        _wait_ui(app, 220)
        assert installed_results == [fake_calibre_exe]
        assert not cal_dlg.winfo_exists()

        # Queuing books while Calibre is absent records them in _pending_files_after_calibre
        app._calibre_path = None
        monkeypatch.setattr(app, "_show_calibre_missing_dialog", lambda: None)
        app.enqueue_files([src])
        assert app._pending_files_after_calibre == [src]
        app._pending_files_after_calibre.clear()

        # 7c. Kindle Library View switcher & grouping/search/sort on mock USB Kindle
        from kindle_cleaner.kindle_device import KindleDeviceInfo

        assert not app._view_bar.winfo_ismapped()
        mock_kindle_root = tmp_path / "MockKindle"
        mock_dl = mock_kindle_root / "documents" / "Downloads"
        mock_dl.mkdir(parents=True)
        (mock_dl / "Михаил Булгаков - Собачье сердце.txt").write_text("Book A", encoding="utf-8")
        (mock_dl / "Братья Стругацкие - Трудно быть богом.txt").write_text("Book B", encoding="utf-8")
        mock_dev = KindleDeviceInfo(
            mode="usb",
            name="Kindle",
            drive_root=mock_kindle_root,
            target_subdir=r"documents\Downloads",
            target_display=str(mock_dl),
            free_bytes=4_000_000_000,
            total_bytes=8_000_000_000,
        )
        # Prevent periodic background _poll_kindle_device from overwriting mock_dev with None
        monkeypatch.setattr("kindle_cleaner.gui.app.detect_kindle", lambda **_kw: mock_dev)
        app._apply_kindle_device_state(mock_dev)
        # Wait for real background scan -> _events queue -> _poll_events dispatch!
        for _ in range(30):
            if app._library_scanned_once:
                break
            _wait_ui(app, 60)

        # Must stay in 'convert' view automatically when Kindle connects (user choice!)
        assert app._library_scanned_once is True
        assert len(app._library_books) == 2
        assert app._view_bar.winfo_ismapped()
        assert app._active_view == "convert"
        assert app._tab_library_btn.cget("text") == t("tab_kindle_lib_count", "ru", count=2)

        # Switch to 'На Kindle' view manually
        app._tab_library_btn.invoke()
        _wait_ui(app, 120)
        assert app._active_view == "library"
        assert app._library_view.winfo_ismapped()
        assert not app._drop_zone.winfo_ismapped()
        assert len(app._library_view._card_frames) == 2
        assert app._library_view._search_entry.cget("placeholder_text") == t("lib_search_placeholder", "ru")

        # Filter search and clear search
        app._library_view.set_search_query("Булгаков")
        _wait_ui(app, 80)
        assert len(app._library_view._card_frames) == 1
        app._library_view._clear_search()
        _wait_ui(app, 80)
        assert len(app._library_view._card_frames) == 2

        # Switch sort modes cleanly
        app._library_view._sort_selector._buttons_dict[t("lib_sort_recent", "ru")].invoke()
        _wait_ui(app, 80)
        assert app._library_view.sort_mode == "recent"
        app._library_view._sort_selector._buttons_dict[t("lib_sort_title", "ru")].invoke()
        _wait_ui(app, 80)
        assert app._library_view.sort_mode == "title"
        app._library_view._sort_selector._buttons_dict[t("lib_sort_author", "ru")].invoke()
        _wait_ui(app, 80)
        assert app._library_view.sort_mode == "author"

        # Disconnecting returns automatically to 'convert' and hides switcher
        monkeypatch.setattr("kindle_cleaner.gui.app.detect_kindle", lambda **_kw: None)
        app._apply_kindle_device_state(None)
        _wait_ui(app, 80)
        assert app._active_view == "convert"
        assert not app._view_bar.winfo_ismapped()
        assert not app._library_view.winfo_ismapped()

        # 7d. Changing cleaning level shows reconvert banner and allows re-converting in-place
        assert not app._reconvert_banner.winfo_ismapped()
        app._profile_selector._buttons_dict[normal_lbl].invoke()
        _wait_ui(app, 80)
        assert app._reconvert_banner.winfo_ismapped()
        assert app._reconvert_all_btn.cget("text") == t("btn_reconvert_one", "ru")

        app._profile_selector._buttons_dict[mild_lbl].invoke()
        _wait_ui(app, 80)
        assert not app._reconvert_banner.winfo_ismapped()

        submitted_jobs: list[tuple] = []
        orig_submit = app._executor.submit
        monkeypatch.setattr(app._executor, "submit", lambda *a, **kw: submitted_jobs.append((a, kw)))
        st.sent_to_kindle = True
        app._calibre_path = Path(r"C:\Program Files\Calibre2\ebook-convert.exe")
        app._reconvert_item("card1", "normal")
        assert st.profile == "normal"
        assert st.status == "waiting"
        assert st.sent_to_kindle is False
        assert len(submitted_jobs) == 1
        assert submitted_jobs[0][0][3] == "normal"
        st.status = "done"
        monkeypatch.setattr(app._executor, "submit", orig_submit)
    finally:
        app.shutdown()

    # 8. Ensure zero forbidden emojis / cheap decorative Unicode characters anywhere in code/docs
    forbidden = ("✔", "✓", "✎", "⚙", "⚠", "✕", "📖", "●", "🟢", "🔴", "🟡", "▼", "▶", "▾", "▸", "⋮")
    root_dir = Path(r"C:\Users\Maxim\Documents\KindleCleaner")
    for p in list((root_dir / "kindle_cleaner").rglob("*.py")) + [root_dir / "main.py", root_dir / "README.md"]:
        content = p.read_text(encoding="utf-8")
        for sym in forbidden:
            assert sym not in content, f"Forbidden symbol {sym!r} found in {p}"
