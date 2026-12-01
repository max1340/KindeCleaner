"""Modal Settings dialog: clean sections for Сохранение / Kindle / Проводник + collapsible advanced rules."""

from __future__ import annotations

from pathlib import Path
import threading
from tkinter import filedialog
from typing import Callable

import customtkinter as ctk

from kindle_cleaner import APP_VERSION
from kindle_cleaner.config import AppSettings, CUSTOMIZABLE_PROFILE_IDS
from kindle_cleaner.gui.dialogs import (
    ContrastSegmentedButton,
    SafeScrollableFrame,
    UpdateDialog,
    _apply_window_icon,
    _center_over_parent,
    _get_win_scale,
)
from kindle_cleaner.gui.theme import (
    ThemePalette,
    font_body,
    font_body_bold,
    font_heading,
    font_small,
    font_tiny,
)
from kindle_cleaner.i18n import t
from kindle_cleaner.kindle_device import sanitize_kindle_subdir
from kindle_cleaner.rules import PROFILE_DEFAULTS, PROFILE_IDS, RULE_SPECS
from kindle_cleaner.updater import UpdateInfo, check_for_update_status


class SettingsDialog(ctk.CTkToplevel):
    """Modal settings window with calm 3-card layout and collapsed advanced rules."""

    def __init__(
        self,
        master: ctk.CTkBaseClass,
        settings: AppSettings,
        palette: ThemePalette,
        on_apply: Callable[[AppSettings], None],
        *,
        on_update_found: Callable[[UpdateInfo], None] | None = None,
        has_active_conversions: Callable[[], bool] | None = None,
        on_restart_ready: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(master)
        self._settings = settings
        self._lang = settings.language
        self._palette = palette
        self._on_apply = on_apply
        self._on_update_found = on_update_found
        self._has_active_conversions = has_active_conversions or (lambda: False)
        self._on_restart_ready = on_restart_ready or (lambda: None)

        self.title(t("settings_title", self._lang))
        self.configure(fg_color=palette.bg)
        self.transient(master)
        self.grab_set()
        _apply_window_icon(self)

        scale = _get_win_scale(self)
        max_logical_h = max(460, int((self.winfo_screenheight() - 80) / scale))
        target_h = min(580, max_logical_h)
        min_h = min(480, target_h)
        self.minsize(580, min_h)
        _center_over_parent(self, master, 650, target_h)

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)

        self._scroll = SafeScrollableFrame(
            self,
            fg_color="transparent",
            scrollbar_fg_color="transparent",
            scrollbar_button_color=palette.scrollbar_btn,
            scrollbar_button_hover_color=palette.scrollbar_hover,
        )
        self._scroll.grid(row=0, column=0, sticky="nsew", padx=16, pady=(14, 8))
        self._scroll.grid_columnconfigure(0, weight=1)

        self._preserved_default_profile = (
            settings.default_profile if settings.default_profile in PROFILE_IDS else "mild"
        )
        self._advanced_profile_id: str = self._preserved_default_profile
        self._draft_profile_rules: dict[str, dict[str, bool]] = {
            pid: dict(settings.get_effective_rules(pid))
            for pid in CUSTOMIZABLE_PROFILE_IDS
        }
        self._rule_vars: dict[str, ctk.BooleanVar] = {}
        self._rule_checkboxes: dict[str, ctk.CTkCheckBox] = {}
        self._advanced_expanded = False

        # --- Cards ---
        self._build_save_section()
        self._build_kindle_section()
        self._build_explorer_section()
        self._build_advanced_section()
        self._build_about_section()

        # --- Bottom buttons & inline status ---
        footer = ctk.CTkFrame(self, fg_color="transparent")
        footer.grid(row=1, column=0, sticky="ew", padx=18, pady=(4, 14))

        self._reset_btn = ctk.CTkButton(
            footer,
            text=t("btn_reset_settings", self._lang),
            font=font_small(),
            fg_color="transparent",
            hover_color=palette.error_bg,
            text_color=palette.error_fg,
            corner_radius=8,
            height=36,
            command=self._handle_reset,
        )
        self._reset_btn.pack(side="left")

        self._status_label = ctk.CTkLabel(
            footer,
            text="",
            font=font_tiny(),
            text_color=palette.muted,
            anchor="w",
        )
        self._status_label.pack(side="left", fill="x", expand=True, padx=10)

        self._save_btn = ctk.CTkButton(
            footer,
            text=t("btn_save", self._lang),
            font=font_body_bold(),
            fg_color=palette.accent,
            hover_color=palette.accent_hover,
            text_color=palette.accent_text,
            corner_radius=8,
            height=36,
            width=120,
            command=self._handle_save,
        )
        self._save_btn.pack(side="right")

        self._cancel_btn = ctk.CTkButton(
            footer,
            text=t("btn_cancel", self._lang),
            font=font_body(),
            fg_color=palette.card,
            hover_color=palette.card_hover,
            text_color=palette.text,
            border_color=palette.border,
            border_width=1,
            corner_radius=8,
            height=36,
            width=100,
            command=self._handle_cancel,
        )
        self._cancel_btn.pack(side="right", padx=(0, 8))

        self.bind("<Escape>", lambda _e: self._handle_cancel())
        self.protocol("WM_DELETE_WINDOW", self._handle_cancel)

    def _build_save_section(self) -> None:
        p = self._palette
        lang = self._lang

        card = ctk.CTkFrame(self._scroll, fg_color=p.card, border_color=p.border, border_width=1, corner_radius=12)
        card.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        card.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            card,
            text=t("settings_section_save", lang),
            font=font_heading(),
            text_color=p.text,
            anchor="w",
        ).grid(row=0, column=0, columnspan=2, sticky="w", padx=16, pady=(12, 10))

        ctk.CTkLabel(
            card,
            text=t("settings_output_dir", lang),
            font=font_body(),
            text_color=p.text,
            anchor="w",
        ).grid(row=1, column=0, sticky="nw", padx=16, pady=(2, 4))

        out_box = ctk.CTkFrame(card, fg_color="transparent")
        out_box.grid(row=1, column=1, sticky="ew", padx=16, pady=(0, 6))
        out_box.grid_columnconfigure(0, weight=1)

        self._output_mode_var = ctk.StringVar(value=self._settings.output_mode)
        ctk.CTkRadioButton(
            out_box,
            text=t("output_alongside", lang),
            variable=self._output_mode_var,
            value="alongside",
            font=font_small(),
            fg_color=p.accent,
            hover_color=p.accent_hover,
            border_color=p.border_strong,
            text_color=p.text,
            command=self._sync_custom_dir_state,
        ).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 4))

        ctk.CTkRadioButton(
            out_box,
            text=t("output_custom", lang),
            variable=self._output_mode_var,
            value="custom",
            font=font_small(),
            fg_color=p.accent,
            hover_color=p.accent_hover,
            border_color=p.border_strong,
            text_color=p.text,
            command=self._sync_custom_dir_state,
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(0, 6))

        self._custom_dir_var = ctk.StringVar(value=self._settings.custom_output_dir)
        self._custom_dir_entry = ctk.CTkEntry(
            out_box,
            textvariable=self._custom_dir_var,
            font=font_small(),
            fg_color=p.input_bg,
            border_color=p.border_strong,
            text_color=p.text,
            height=32,
        )
        self._custom_dir_entry.grid(row=2, column=0, sticky="ew", padx=(24, 6))

        self._browse_dir_btn = ctk.CTkButton(
            out_box,
            text=t("btn_browse_folder", lang),
            font=font_small(),
            fg_color=p.accent_soft,
            hover_color=p.border,
            text_color=p.text,
            border_color=p.border,
            border_width=1,
            width=84,
            height=32,
            command=self._pick_output_folder,
        )
        self._browse_dir_btn.grid(row=2, column=1, sticky="e")

        # Compare mode (aligned to same hint margin padx=(44, 16))
        self._compare_var = ctk.BooleanVar(value=self._settings.keep_uncleaned_copy)
        ctk.CTkCheckBox(
            card,
            text=t("settings_compare_mode", lang),
            variable=self._compare_var,
            font=font_body(),
            fg_color=p.accent,
            hover_color=p.accent_hover,
            checkmark_color=p.accent_text,
            border_color=p.border_strong,
            text_color=p.text,
        ).grid(row=2, column=0, columnspan=2, sticky="w", padx=16, pady=(10, 2))
        ctk.CTkLabel(
            card,
            text=t("settings_compare_hint", lang),
            font=font_tiny(),
            text_color=p.muted,
            wraplength=520,
            justify="left",
            anchor="w",
        ).grid(row=3, column=0, columnspan=2, sticky="w", padx=(44, 16), pady=(0, 14))

        self._sync_custom_dir_state()

    def _build_kindle_section(self) -> None:
        p = self._palette
        lang = self._lang

        card = ctk.CTkFrame(self._scroll, fg_color=p.card, border_color=p.border, border_width=1, corner_radius=12)
        card.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        card.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            card,
            text=t("settings_section_kindle", lang),
            font=font_heading(),
            text_color=p.text,
            anchor="w",
        ).grid(row=0, column=0, sticky="w", padx=16, pady=(12, 8))

        self._auto_send_kindle_var = ctk.BooleanVar(value=self._settings.auto_send_to_kindle)
        ctk.CTkCheckBox(
            card,
            text=t("settings_auto_send_kindle", lang),
            variable=self._auto_send_kindle_var,
            font=font_body(),
            fg_color=p.accent,
            hover_color=p.accent_hover,
            checkmark_color=p.accent_text,
            border_color=p.border_strong,
            text_color=p.text,
        ).grid(row=1, column=0, sticky="w", padx=16, pady=(0, 2))
        ctk.CTkLabel(
            card,
            text=t("settings_auto_send_hint", lang),
            font=font_tiny(),
            text_color=p.muted,
            wraplength=520,
            justify="left",
            anchor="w",
        ).grid(row=2, column=0, sticky="w", padx=(44, 16), pady=(0, 14))

    def _build_explorer_section(self) -> None:
        p = self._palette
        lang = self._lang

        card = ctk.CTkFrame(self._scroll, fg_color=p.card, border_color=p.border, border_width=1, corner_radius=12)
        card.grid(row=2, column=0, sticky="ew", pady=(0, 10))
        card.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            card,
            text=t("settings_section_explorer", lang),
            font=font_heading(),
            text_color=p.text,
            anchor="w",
        ).grid(row=0, column=0, sticky="w", padx=16, pady=(12, 8))

        self._autoclose_var = ctk.BooleanVar(value=self._settings.auto_close_context_menu)
        ctk.CTkCheckBox(
            card,
            text=t("settings_auto_close_ctx", lang),
            variable=self._autoclose_var,
            font=font_body(),
            fg_color=p.accent,
            hover_color=p.accent_hover,
            checkmark_color=p.accent_text,
            border_color=p.border_strong,
            text_color=p.text,
        ).grid(row=1, column=0, sticky="w", padx=16, pady=(0, 2))
        ctk.CTkLabel(
            card,
            text=t("settings_auto_close_hint", lang),
            font=font_tiny(),
            text_color=p.muted,
            wraplength=520,
            justify="left",
            anchor="w",
        ).grid(row=2, column=0, sticky="w", padx=(44, 16), pady=(0, 14))

    def _build_advanced_section(self) -> None:
        p = self._palette
        lang = self._lang

        adv_card = ctk.CTkFrame(self._scroll, fg_color=p.card, border_color=p.border, border_width=1, corner_radius=12)
        adv_card.grid(row=3, column=0, sticky="ew", pady=(0, 8))
        adv_card.grid_columnconfigure(0, weight=1)

        header_row = ctk.CTkFrame(adv_card, fg_color="transparent")
        header_row.pack(fill="x", padx=16, pady=12)

        adv_title = ctk.CTkLabel(
            header_row,
            text=t("settings_section_advanced", lang),
            font=font_heading(),
            text_color=p.text,
            anchor="w",
            cursor="hand2",
        )
        adv_title.pack(side="left")
        adv_title.bind("<Button-1>", lambda _e: self._toggle_advanced())

        self._adv_toggle_btn = ctk.CTkButton(
            header_row,
            text=t("btn_expand", lang),
            font=font_small(),
            fg_color=p.accent_soft,
            hover_color=p.border,
            text_color=p.text,
            border_color=p.border,
            border_width=1,
            corner_radius=8,
            width=88,
            height=28,
            command=self._toggle_advanced,
        )
        self._adv_toggle_btn.pack(side="right")

        self._advanced_body = ctk.CTkFrame(adv_card, fg_color="transparent")

        # Kindle target subfolder (clean 2-column alignment, active white entry)
        kindle_row = ctk.CTkFrame(self._advanced_body, fg_color="transparent")
        kindle_row.pack(fill="x", padx=16, pady=(2, 12))
        kindle_row.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            kindle_row,
            text=t("settings_kindle_folder", lang),
            font=font_body(),
            text_color=p.text,
            anchor="w",
        ).grid(row=0, column=0, sticky="w", padx=(0, 12))

        self._kindle_folder_var = ctk.StringVar(value=self._settings.kindle_target_folder)
        self._kindle_folder_entry = ctk.CTkEntry(
            kindle_row,
            textvariable=self._kindle_folder_var,
            font=font_small(),
            fg_color=p.input_bg,
            border_color=p.border_strong,
            text_color=p.text,
            height=32,
        )
        self._kindle_folder_entry.grid(row=0, column=1, sticky="ew")

        ctk.CTkLabel(
            kindle_row,
            text=t("settings_kindle_folder_hint", lang),
            font=font_tiny(),
            text_color=p.muted,
            wraplength=400,
            justify="left",
            anchor="w",
        ).grid(row=1, column=1, sticky="w", pady=(3, 0))

        # Divider
        ctk.CTkFrame(self._advanced_body, height=1, fg_color=p.border).pack(fill="x", padx=16, pady=(0, 12))

        # Profile rules selector row
        prof_row = ctk.CTkFrame(self._advanced_body, fg_color="transparent")
        prof_row.pack(fill="x", padx=16, pady=(0, 4))

        ctk.CTkLabel(
            prof_row,
            text=t("settings_rules_profile_label", lang),
            font=font_body_bold(),
            text_color=p.text,
            anchor="w",
        ).pack(side="left", padx=(0, 10))

        self._profile_map = {t(f"profile_{pid}", lang): pid for pid in PROFILE_IDS}
        self._inv_prof = {v: k for k, v in self._profile_map.items()}
        self._profile_var = ctk.StringVar(
            value=self._inv_prof.get(self._advanced_profile_id, t("profile_mild", lang))
        )
        ContrastSegmentedButton(
            prof_row,
            values=list(self._profile_map.keys()),
            variable=self._profile_var,
            command=self._on_advanced_profile_changed,
            font=font_small(),
            height=32,
            corner_radius=8,
            border_width=3,
            fg_color=p.seg_bg,
            selected_color=p.seg_selected,
            selected_hover_color=p.seg_selected_hover,
            selected_text_color=p.seg_selected_text,
            unselected_color=p.seg_unselected,
            unselected_hover_color=p.seg_unselected_hover,
            text_color=p.seg_text,
        ).pack(side="left")

        reset_row = ctk.CTkFrame(self._advanced_body, fg_color="transparent")
        reset_row.pack(fill="x", padx=16, pady=(6, 8))

        self._rules_hint_label = ctk.CTkLabel(
            reset_row,
            text="",
            font=font_tiny(),
            text_color=p.muted,
            anchor="w",
            wraplength=390,
            justify="left",
        )
        self._rules_hint_label.pack(side="left", fill="x", expand=True)

        self._reset_profile_rules_btn = ctk.CTkButton(
            reset_row,
            text=t("btn_reset_profile_rules", lang),
            font=font_tiny(),
            fg_color="transparent",
            hover_color=p.accent_soft,
            text_color=p.muted,
            border_color=p.border,
            border_width=1,
            corner_radius=7,
            height=28,
            command=self._reset_current_profile_rules,
        )
        self._reset_profile_rules_btn.pack(side="right", padx=(8, 0))

        groups = ("text", "layout", "structure", "pdf")
        for grp in groups:
            ctk.CTkLabel(
                self._advanced_body,
                text=t(f"group_{grp}", lang),
                font=font_body_bold(),
                text_color=p.text,
                anchor="w",
            ).pack(fill="x", padx=16, pady=(8, 4))

            for spec in RULE_SPECS:
                if spec.group != grp:
                    continue
                var = ctk.BooleanVar(value=False)
                self._rule_vars[spec.id] = var

                item = ctk.CTkFrame(self._advanced_body, fg_color="transparent")
                item.pack(fill="x", padx=16, pady=3)
                chk = ctk.CTkCheckBox(
                    item,
                    text=t(spec.title_key, lang),
                    variable=var,
                    font=font_body(),
                    fg_color=p.accent,
                    hover_color=p.accent_hover,
                    checkmark_color=p.accent_text,
                    border_color=p.border_strong,
                    text_color=p.text,
                    text_color_disabled=p.disabled_fg,
                )
                chk.pack(anchor="w")
                self._rule_checkboxes[spec.id] = chk

                ctk.CTkLabel(
                    item,
                    text=t(spec.hint_key, lang),
                    font=font_tiny(),
                    text_color=p.muted,
                    wraplength=520,
                    justify="left",
                    anchor="w",
                ).pack(anchor="w", padx=(28, 0))

        ctk.CTkLabel(self._advanced_body, text="", height=8).pack()
        self._sync_rules_ui_for_profile(self._advanced_profile_id)

    def _build_about_section(self) -> None:
        p = self._palette
        lang = self._lang

        about_card = ctk.CTkFrame(self._scroll, fg_color=p.card, border_color=p.border, border_width=1, corner_radius=12)
        about_card.grid(row=4, column=0, sticky="ew", pady=(0, 8))
        about_card.grid_columnconfigure(0, weight=1)

        row = ctk.CTkFrame(about_card, fg_color="transparent")
        row.pack(fill="x", padx=16, pady=12)

        ctk.CTkLabel(
            row,
            text=t("settings_version_label", lang, version=APP_VERSION),
            font=font_small(),
            text_color=p.muted,
            anchor="w",
        ).pack(side="left")

        self._check_updates_btn = ctk.CTkButton(
            row,
            text=t("btn_check_updates", lang),
            font=font_small(),
            fg_color=p.accent_soft,
            hover_color=p.border,
            text_color=p.text,
            border_color=p.border,
            border_width=1,
            corner_radius=8,
            height=30,
            command=self._handle_check_updates,
        )
        self._check_updates_btn.pack(side="right")

    def _handle_check_updates(self) -> None:
        self._check_updates_btn.configure(
            text=t("settings_checking_updates", self._lang),
            state="disabled",
        )

        def _worker() -> None:
            status, info = check_for_update_status()
            if self.winfo_exists():
                self.after(0, lambda s=status, i=info: self._on_manual_update_result(s, i))

        threading.Thread(target=_worker, daemon=True, name="manual_update_check").start()

    def _on_manual_update_result(self, status: str, info: UpdateInfo | None) -> None:
        if not self.winfo_exists():
            return
        self._check_updates_btn.configure(
            text=t("btn_check_updates", self._lang),
            state="normal",
        )
        if status == "update" and info is not None:
            if self._on_update_found is not None:
                self._on_update_found(info)
            UpdateDialog(
                self,
                self._palette,
                self._lang,
                update_info=info,
                has_active_conversions=self._has_active_conversions,
                on_restart_ready=self._on_restart_ready,
            )
        elif status == "up_to_date":
            self._status_label.configure(
                text=t("toast_up_to_date", self._lang, version=APP_VERSION),
                text_color=self._palette.muted,
            )
        else:
            self._status_label.configure(
                text=t("toast_update_check_failed", self._lang),
                text_color=self._palette.warning_fg,
            )

    def _toggle_advanced(self) -> None:
        self._advanced_expanded = not self._advanced_expanded
        if self._advanced_expanded:
            self._advanced_body.pack(fill="x")
            self._adv_toggle_btn.configure(text=t("btn_collapse", self._lang))
        else:
            self._advanced_body.pack_forget()
            self._adv_toggle_btn.configure(text=t("btn_expand", self._lang))

    def _snapshot_current_profile_rules(self) -> None:
        if self._advanced_profile_id in CUSTOMIZABLE_PROFILE_IDS:
            self._draft_profile_rules[self._advanced_profile_id] = {
                rule_id: bool(var.get()) for rule_id, var in self._rule_vars.items()
            }

    def _sync_rules_ui_for_profile(self, pid: str) -> None:
        p = self._palette
        lang = self._lang
        if pid == "none":
            self._rules_hint_label.configure(text=t("settings_rules_none_hint", lang))
            self._reset_profile_rules_btn.configure(state="disabled", text_color=p.disabled_fg)
            for rule_id, var in self._rule_vars.items():
                var.set(False)
                self._rule_checkboxes[rule_id].configure(state="disabled")
        else:
            self._rules_hint_label.configure(text=t("settings_rules_hint", lang))
            self._reset_profile_rules_btn.configure(state="normal", text_color=p.muted)
            active_map = self._draft_profile_rules.get(pid, PROFILE_DEFAULTS[pid])
            for rule_id, var in self._rule_vars.items():
                self._rule_checkboxes[rule_id].configure(state="normal")
                var.set(bool(active_map.get(rule_id, False)))

    def _on_advanced_profile_changed(self, label: str) -> None:
        new_pid = self._profile_map.get(label, "mild")
        if new_pid == self._advanced_profile_id:
            return
        self._snapshot_current_profile_rules()
        self._advanced_profile_id = new_pid
        self._sync_rules_ui_for_profile(new_pid)

    def _reset_current_profile_rules(self) -> None:
        pid = self._advanced_profile_id
        if pid not in CUSTOMIZABLE_PROFILE_IDS:
            return
        self._draft_profile_rules[pid] = dict(PROFILE_DEFAULTS[pid])
        self._sync_rules_ui_for_profile(pid)

    def _sync_custom_dir_state(self) -> None:
        p = self._palette
        is_custom = self._output_mode_var.get() == "custom"
        if is_custom:
            self._custom_dir_entry.configure(
                state="normal",
                fg_color=p.input_bg,
                text_color=p.text,
                border_color=p.border_strong,
            )
        else:
            self._custom_dir_entry.configure(
                state="disabled",
                fg_color=p.disabled_bg,
                text_color=p.disabled_fg,
                border_color=p.border,
            )
            self._clear_status_if_error()

    def _clear_status_if_error(self) -> None:
        if not hasattr(self, "_status_label"):
            return
        if self._status_label.cget("text") == t("err_invalid_custom_dir", self._lang):
            self._status_label.configure(text="")

    def _pick_output_folder(self) -> None:
        chosen = filedialog.askdirectory(parent=self, title=t("settings_output_dir", self._lang))
        if chosen:
            self._custom_dir_var.set(chosen)
            self._output_mode_var.set("custom")
            self._sync_custom_dir_state()
            self._clear_status_if_error()

    def _handle_reset(self) -> None:
        fresh = AppSettings(language=self._lang)
        self._preserved_default_profile = fresh.default_profile
        self._draft_profile_rules = {
            pid: dict(PROFILE_DEFAULTS[pid]) for pid in CUSTOMIZABLE_PROFILE_IDS
        }
        self._advanced_profile_id = fresh.default_profile
        self._profile_var.set(self._inv_prof.get(fresh.default_profile, t("profile_mild", self._lang)))
        self._output_mode_var.set(fresh.output_mode)
        self._custom_dir_var.set(fresh.custom_output_dir)
        self._compare_var.set(fresh.keep_uncleaned_copy)
        self._autoclose_var.set(fresh.auto_close_context_menu)
        self._auto_send_kindle_var.set(fresh.auto_send_to_kindle)
        self._kindle_folder_var.set(fresh.kindle_target_folder)
        self._sync_custom_dir_state()
        self._sync_rules_ui_for_profile(self._advanced_profile_id)
        self._status_label.configure(
            text=t("settings_reset_pending_hint", self._lang),
            text_color=self._palette.muted,
        )

    def _handle_save(self) -> None:
        p = self._palette
        output_mode = self._output_mode_var.get()
        custom_dir = self._custom_dir_var.get().strip().strip('"').strip("'")

        if output_mode == "custom":
            is_valid = False
            if custom_dir:
                try:
                    candidate = Path(custom_dir)
                    if candidate.is_absolute():
                        candidate.mkdir(parents=True, exist_ok=True)
                        if candidate.is_dir():
                            is_valid = True
                except (OSError, ValueError):
                    is_valid = False
            if not is_valid:
                self._custom_dir_entry.configure(border_color=p.error_fg)
                self._status_label.configure(
                    text=t("err_invalid_custom_dir", self._lang),
                    text_color=p.error_fg,
                )
                try:
                    self._scroll._parent_canvas.yview_moveto(0.0)
                except Exception:
                    pass
                return

        self._snapshot_current_profile_rules()
        profile_overrides: dict[str, dict[str, bool]] = {}
        for pid in CUSTOMIZABLE_PROFILE_IDS:
            defaults = PROFILE_DEFAULTS[pid]
            draft = self._draft_profile_rules.get(pid, defaults)
            diff = {
                rule_id: bool(val)
                for rule_id, val in draft.items()
                if bool(val) != defaults.get(rule_id, False)
            }
            if diff:
                profile_overrides[pid] = diff

        sanitized_kindle = sanitize_kindle_subdir(self._kindle_folder_var.get())

        updated = AppSettings(
            language=self._lang,
            default_profile=self._preserved_default_profile,
            profile_overrides=profile_overrides,
            output_mode=output_mode,
            custom_output_dir=custom_dir,
            keep_uncleaned_copy=bool(self._compare_var.get()),
            auto_close_context_menu=bool(self._autoclose_var.get()),
            auto_send_to_kindle=bool(self._auto_send_kindle_var.get()),
            kindle_target_folder=sanitized_kindle,
            window_geometry=self._settings.window_geometry,
            window_maximized=self._settings.window_maximized,
            ui_theme_version=2,
        )
        self._on_apply(updated)
        self.destroy()

    def _handle_cancel(self) -> None:
        self.destroy()
