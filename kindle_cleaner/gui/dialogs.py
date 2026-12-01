"""Secondary modal dialogs: ProfileHelpDialog, CalibreMissingDialog, ConfirmCloseDialog."""

from __future__ import annotations

import math
import queue
import sys
import threading
import webbrowser
from pathlib import Path
from typing import Callable

import customtkinter as ctk

from kindle_cleaner import APP_VERSION, CALIBRE_DOWNLOAD_URL
from kindle_cleaner.calibre_installer import CalibreInstallError, install_calibre_automatically
from kindle_cleaner.gui.theme import (
    LIGHT_PALETTE,
    ThemePalette,
    font_body,
    font_body_bold,
    font_heading,
    font_small,
    font_tiny,
)
from kindle_cleaner.i18n import t
from kindle_cleaner.paths import ellipsize_middle_or_end, format_file_size, get_resource_path
from kindle_cleaner.updater import (
    UpdateError,
    UpdateInfo,
    apply_downloaded_update_and_restart,
    download_and_verify_update,
)


def _apply_window_icon(win: ctk.CTkToplevel) -> None:
    ico = get_resource_path("assets/app.ico")
    if ico.is_file():
        try:
            win.after(150, lambda: win.iconbitmap(str(ico)))
        except Exception:
            pass


def _get_win_scale(win: ctk.CTkToplevel) -> float:
    try:
        return max(1.0, float(win._get_window_scaling()))
    except Exception:
        return 1.0


def _center_over_parent(win: ctk.CTkToplevel, parent: ctk.CTkBaseClass, width: int, height: int) -> None:
    win.update_idletasks()
    scale = _get_win_scale(win)
    sw = win.winfo_screenwidth()
    sh = win.winfo_screenheight()

    max_logical_w = max(400, int((sw - 40) / scale))
    max_logical_h = max(360, int((sh - 80) / scale))
    clamped_w = min(width, max_logical_w)
    clamped_h = min(height, max_logical_h)

    phys_w = int(clamped_w * scale)
    phys_h = int(clamped_h * scale)

    px = parent.winfo_rootx()
    py = parent.winfo_rooty()
    pw = parent.winfo_width()
    ph = parent.winfo_height()

    x = px + (pw - phys_w) // 2
    y = py + (ph - phys_h) // 2
    x = max(20, min(x, max(20, sw - phys_w - 20)))
    y = max(20, min(y, max(20, sh - phys_h - 40)))
    win.geometry(f"{clamped_w}x{clamped_h}+{x}+{y}")


class SafeScrollableFrame(ctk.CTkScrollableFrame):
    """CTkScrollableFrame with slim scrollbar and safe mousewheel handling."""

    def __init__(self, master, **kwargs) -> None:
        kwargs.setdefault("scrollbar_fg_color", "transparent")
        kwargs.setdefault("scrollbar_button_color", LIGHT_PALETTE.scrollbar_btn)
        kwargs.setdefault("scrollbar_button_hover_color", LIGHT_PALETTE.scrollbar_hover)
        super().__init__(master, **kwargs)
        try:
            self._scrollbar.configure(width=8)
        except Exception:
            pass

    def _mouse_wheel_all(self, event) -> None:  # type: ignore[override]
        try:
            if not self.winfo_exists():
                return
            widget = getattr(event, "widget", None)
            if widget is None or isinstance(widget, str):
                return
            if not widget.winfo_exists():
                return
            super()._mouse_wheel_all(event)
        except Exception:
            return


class ContrastSegmentedButton(ctk.CTkSegmentedButton):
    """CTkSegmentedButton with distinct selected vs unselected text colors."""

    def __init__(self, *args, selected_text_color: str = "#FFFFFF", **kwargs) -> None:
        self._selected_text_color = self._check_color_type(selected_text_color)
        base_text = kwargs.get("text_color", LIGHT_PALETTE.seg_text)
        self._unselected_text_color = self._check_color_type(base_text)
        super().__init__(*args, **kwargs)

    def _unselect_button_by_value(self, value: str) -> None:
        super()._unselect_button_by_value(value)
        if value in self._buttons_dict:
            self._buttons_dict[value].configure(text_color=self._unselected_text_color)

    def _select_button_by_value(self, value: str) -> None:
        super()._select_button_by_value(value)
        if value in self._buttons_dict:
            self._buttons_dict[value].configure(text_color=self._selected_text_color)


def _fit_and_center_over_parent(
    win: ctk.CTkToplevel,
    parent: ctk.CTkBaseClass,
    width: int,
    min_height: int = 200,
    content_frame: ctk.CTkBaseClass | None = None,
) -> None:
    """Measure required child height after layout on HiDPI, set minsize, and center over parent."""
    win.geometry(f"{width}x{min_height}")
    win.update_idletasks()
    scale = _get_win_scale(win)
    req_phys_h = win.winfo_reqheight()
    if content_frame is not None:
        content_frame.update_idletasks()
        req_phys_h = max(req_phys_h, content_frame.winfo_reqheight() + int(32 * scale))
    logical_h = max(min_height, math.ceil(req_phys_h / scale) + 8)
    win.minsize(width, logical_h)
    _center_over_parent(win, parent, width, logical_h)


class ProfileHelpDialog(ctk.CTkToplevel):
    """Explains all 4 cleaning profiles with inline poetry/PDF notes and dynamic active badge."""

    def __init__(
        self,
        master: ctk.CTkBaseClass,
        palette: ThemePalette,
        lang: str,
        active_profile: str = "mild",
    ) -> None:
        super().__init__(master)
        self.title(t("help_title", lang))
        self.configure(fg_color=palette.bg)
        self.resizable(False, False)
        self.transient(master)
        self.grab_set()
        _apply_window_icon(self)

        scale = _get_win_scale(self)
        max_logical_h = max(460, int((self.winfo_screenheight() - 80) / scale))
        target_h = min(650, max_logical_h)
        _center_over_parent(self, master, 560, target_h)

        scroll = SafeScrollableFrame(
            self,
            fg_color="transparent",
            scrollbar_fg_color="transparent",
            scrollbar_button_color=palette.scrollbar_btn,
            scrollbar_button_hover_color=palette.scrollbar_hover,
        )
        scroll.pack(fill="both", expand=True, padx=18, pady=(16, 8))

        ctk.CTkLabel(
            scroll,
            text=t("help_intro", lang),
            font=font_body(),
            text_color=palette.text,
            wraplength=490,
            justify="left",
            anchor="w",
        ).pack(fill="x", pady=(0, 10))

        cards = [
            ("none", "help_none_title", "help_none_desc", None),
            ("mild", "help_mild_title", "help_mild_desc", None),
            ("normal", "help_normal_title", "help_normal_desc", "help_normal_note"),
            ("aggressive", "help_aggressive_title", "help_aggressive_desc", "help_aggressive_note"),
        ]
        for pid, title_k, desc_k, note_k in cards:
            is_active = pid == active_profile
            card = ctk.CTkFrame(
                scroll,
                fg_color=palette.card,
                border_color=palette.border_strong if is_active else palette.border,
                border_width=1.5 if is_active else 1,
                corner_radius=10,
            )
            card.pack(fill="x", pady=5)

            title_txt = t(title_k, lang) + (t("help_active_suffix", lang) if is_active else "")
            ctk.CTkLabel(card, text=title_txt, font=font_body_bold(), text_color=palette.text, anchor="w").pack(
                fill="x", padx=12, pady=(10, 3)
            )
            ctk.CTkLabel(
                card,
                text=t(desc_k, lang),
                font=font_small(),
                text_color=palette.muted,
                wraplength=480,
                justify="left",
                anchor="w",
            ).pack(fill="x", padx=12, pady=(0, 8 if note_k else 10))

            if note_k is not None:
                note = ctk.CTkFrame(card, fg_color=palette.warning_bg, corner_radius=7)
                note.pack(fill="x", padx=12, pady=(0, 10))
                ctk.CTkLabel(
                    note,
                    text=t(note_k, lang),
                    font=font_tiny(),
                    text_color=palette.warning_fg,
                    wraplength=456,
                    justify="left",
                    anchor="w",
                ).pack(fill="x", padx=10, pady=7)

        ctk.CTkButton(
            self,
            text=t("btn_close", lang),
            font=font_body_bold(),
            fg_color=palette.accent,
            hover_color=palette.accent_hover,
            text_color=palette.accent_text,
            corner_radius=8,
            height=36,
            command=self.destroy,
        ).pack(pady=(4, 16))
        self.bind("<Escape>", lambda _e: self.destroy())
        self.protocol("WM_DELETE_WINDOW", self.destroy)


class CalibreMissingDialog(ctk.CTkToplevel):
    """Friendly non-technical prompt with one-click automatic Calibre download and silent install."""

    def __init__(
        self,
        master: ctk.CTkBaseClass,
        palette: ThemePalette,
        lang: str,
        on_recheck: Callable[[], Path | None],
        on_installed: Callable[[Path], None] | None = None,
    ) -> None:
        super().__init__(master)
        self._on_recheck = on_recheck
        self._on_installed = on_installed
        self._palette = palette
        self._lang = lang
        self._dialog_width = 540
        self._busy_stage: str | None = None
        self._cancel_event = threading.Event()
        self._progress_running = False
        self._worker_events: queue.Queue[tuple] = queue.Queue()
        self._poll_after_id: str | None = None

        self.title(t("calibre_missing_title", lang))
        self.configure(fg_color=palette.bg)
        self.resizable(False, False)
        self.transient(master)
        self.grab_set()
        _apply_window_icon(self)

        self._box = ctk.CTkFrame(
            self,
            fg_color=palette.card,
            border_color=palette.border,
            border_width=1,
            corner_radius=12,
        )
        self._box.pack(fill="both", expand=True, padx=16, pady=16)
        self._box.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            self._box,
            text=t("calibre_missing_heading", lang),
            font=font_heading(),
            text_color=palette.text,
            anchor="w",
        ).grid(row=0, column=0, sticky="ew", padx=16, pady=(16, 8))

        ctk.CTkLabel(
            self._box,
            text=t("calibre_missing_body", lang),
            font=font_body(),
            text_color=palette.muted,
            wraplength=468,
            justify="left",
            anchor="w",
        ).grid(row=1, column=0, sticky="ew", padx=16, pady=(0, 12))

        self._progress_frame = ctk.CTkFrame(self._box, fg_color="transparent")
        self._progress_bar = ctk.CTkProgressBar(
            self._progress_frame,
            mode="determinate",
            height=6,
            corner_radius=3,
            progress_color=palette.accent,
            fg_color=palette.border,
        )
        self._progress_bar.set(0.0)
        self._progress_bar.pack(fill="x", pady=(2, 4))

        self._status_label = ctk.CTkLabel(
            self._box,
            text="",
            font=font_small(),
            text_color=palette.muted,
            wraplength=468,
            justify="left",
            anchor="w",
        )

        btn_row = ctk.CTkFrame(self._box, fg_color="transparent")
        btn_row.grid(row=4, column=0, sticky="ew", padx=16, pady=(4, 16))

        self._auto_btn = ctk.CTkButton(
            btn_row,
            text=t("btn_auto_install_calibre", lang),
            font=font_body_bold(),
            fg_color=palette.accent,
            hover_color=palette.accent_hover,
            text_color=palette.accent_text,
            text_color_disabled=palette.disabled_fg,
            corner_radius=8,
            height=36,
            command=self._start_auto_install,
        )
        self._auto_btn.pack(side="left")

        self._site_btn = ctk.CTkButton(
            btn_row,
            text=t("btn_download_calibre", lang),
            font=font_small(),
            fg_color=palette.surface,
            hover_color=palette.border,
            text_color=palette.text,
            border_color=palette.border,
            border_width=1,
            corner_radius=8,
            height=36,
            command=lambda: webbrowser.open(CALIBRE_DOWNLOAD_URL),
        )
        self._site_btn.pack(side="left", padx=(8, 0))

        self._recheck_btn = ctk.CTkButton(
            btn_row,
            text=t("btn_recheck_calibre", lang),
            font=font_small(),
            fg_color=palette.accent_soft,
            hover_color=palette.border,
            text_color=palette.text,
            text_color_disabled=palette.disabled_fg,
            corner_radius=8,
            height=36,
            command=self._handle_recheck,
        )
        self._recheck_btn.pack(side="left", padx=(8, 0))

        self._close_btn = ctk.CTkButton(
            btn_row,
            text=t("btn_exit", lang),
            font=font_small(),
            fg_color="transparent",
            hover_color=palette.border,
            text_color=palette.muted,
            text_color_disabled=palette.disabled_fg,
            corner_radius=8,
            height=36,
            width=76,
            command=self._handle_close,
        )
        self._close_btn.pack(side="right")

        self.bind("<Escape>", lambda _e: self._handle_close())
        self.protocol("WM_DELETE_WINDOW", self._handle_close)
        _fit_and_center_over_parent(
            self,
            master,
            width=self._dialog_width,
            min_height=240,
            content_frame=self._box,
        )

    def _refit_height(self) -> None:
        if not self.winfo_exists():
            return
        self.update_idletasks()
        self._box.update_idletasks()
        scale = _get_win_scale(self)
        sw = self.winfo_screenwidth()
        sh = self.winfo_screenheight()
        max_logical_w = max(400, int((sw - 40) / scale))
        clamped_w = min(self._dialog_width, max_logical_w)
        req_phys_h = max(self.winfo_reqheight(), self._box.winfo_reqheight() + int(32 * scale))
        logical_h = max(240, math.ceil(req_phys_h / scale) + 8)
        max_logical_h = max(300, int((sh - 80) / scale))
        logical_h = min(logical_h, max_logical_h)
        cur_x = max(20, min(self.winfo_x(), max(20, sw - int(clamped_w * scale) - 20)))
        cur_y = max(20, min(self.winfo_y(), max(20, sh - int(logical_h * scale) - 40)))
        self.minsize(clamped_w, logical_h)
        self.geometry(f"{clamped_w}x{logical_h}+{cur_x}+{cur_y}")

    def _stop_progress_safely(self) -> None:
        if self._progress_running:
            self._progress_running = False
            try:
                self._progress_bar.stop()
            except Exception:
                pass

    def _start_auto_install(self) -> None:
        if self._busy_stage is not None:
            return
        self._cancel_event = threading.Event()
        self._worker_events = queue.Queue()
        self._busy_stage = "preparing"
        self._auto_btn.configure(state="disabled")
        self._recheck_btn.configure(state="disabled")
        self._stop_progress_safely()
        self._progress_bar.configure(mode="determinate")
        self._progress_bar.set(0.0)
        self._progress_frame.grid(row=2, column=0, sticky="ew", padx=16, pady=(0, 4))
        self._status_label.configure(text=t("calibre_dl_preparing", self._lang), text_color=self._palette.muted)
        self._status_label.grid(row=3, column=0, sticky="ew", padx=16, pady=(0, 8))
        self._refit_height()
        threading.Thread(target=self._install_worker, daemon=True, name="calibre_auto_install").start()
        self._schedule_worker_poll()

    def _schedule_worker_poll(self) -> None:
        if self._poll_after_id is not None:
            try:
                self.after_cancel(self._poll_after_id)
            except Exception:
                pass
            self._poll_after_id = None
        if self.winfo_exists():
            self._poll_after_id = self.after(40, self._poll_worker_events)

    def _poll_worker_events(self) -> None:
        self._poll_after_id = None
        if not self.winfo_exists():
            return
        keep_polling = True
        while True:
            try:
                ev = self._worker_events.get_nowait()
            except queue.Empty:
                break
            kind = ev[0]
            if kind == "stage":
                self._on_worker_stage(ev[1], ev[2], ev[3])
            elif kind == "success":
                keep_polling = False
                self._on_install_success(ev[1])
                return
            elif kind == "error":
                keep_polling = False
                self._on_install_error(ev[1], cancelled=ev[2])
        if keep_polling and self._busy_stage is not None and self.winfo_exists():
            self._schedule_worker_poll()

    def _install_worker(self) -> None:
        def _on_stage(stage: str, done: int, total: int) -> None:
            if self._cancel_event.is_set() and stage != "installing":
                return
            self._worker_events.put(("stage", stage, done, total))

        try:
            found_path = install_calibre_automatically(
                stage_cb=_on_stage,
                cancel_event=self._cancel_event,
            )
            self._worker_events.put(("success", found_path))
        except CalibreInstallError as exc:
            self._worker_events.put(("error", exc.user_message, exc.cancelled))
        except Exception:
            self._worker_events.put(("error", t("err_calibre_install_failed", self._lang), False))

    def _on_worker_stage(self, stage: str, done: int, total: int) -> None:
        if not self.winfo_exists():
            return
        self._busy_stage = stage
        if stage == "preparing":
            self._status_label.configure(text=t("calibre_dl_preparing", self._lang), text_color=self._palette.muted)
        elif stage == "downloading":
            if total > 0:
                frac = max(0.0, min(1.0, done / total))
                pct = int(frac * 100)
                self._progress_bar.set(frac)
                txt = t(
                    "calibre_dl_progress",
                    self._lang,
                    done=format_file_size(done),
                    total=format_file_size(total),
                    pct=pct,
                )
            else:
                txt = t("calibre_dl_progress_nosize", self._lang, done=format_file_size(done))
            self._status_label.configure(text=txt, text_color=self._palette.muted)
        elif stage == "installing":
            self._close_btn.configure(state="disabled")
            self._progress_bar.configure(mode="indeterminate")
            if not self._progress_running:
                self._progress_running = True
                self._progress_bar.start()
            self._status_label.configure(
                text=t("calibre_installing_wait", self._lang),
                text_color=self._palette.text,
            )
            self._refit_height()

    def _on_install_success(self, found_path: Path) -> None:
        self._busy_stage = None
        self._stop_progress_safely()
        if self.winfo_exists():
            self.destroy()
        if self._on_installed is not None:
            self._on_installed(found_path)
        else:
            self._on_recheck()

    def _on_install_error(self, message: str, *, cancelled: bool) -> None:
        self._busy_stage = None
        self._stop_progress_safely()
        if not self.winfo_exists():
            return
        self._progress_bar.configure(mode="determinate")
        self._progress_bar.set(0.0)
        self._progress_frame.grid_remove()
        self._auto_btn.configure(state="normal")
        self._recheck_btn.configure(state="normal")
        self._close_btn.configure(state="normal")
        self._status_label.configure(
            text=message,
            text_color=self._palette.muted if cancelled else self._palette.error_fg,
        )
        self._status_label.grid(row=3, column=0, sticky="ew", padx=16, pady=(0, 8))
        self._refit_height()

    def _handle_recheck(self) -> None:
        if self._busy_stage is not None:
            return
        if self._on_recheck() is not None:
            self.destroy()

    def _handle_close(self) -> None:
        if self._busy_stage == "installing":
            return
        if self._poll_after_id is not None:
            try:
                self.after_cancel(self._poll_after_id)
            except Exception:
                pass
            self._poll_after_id = None
        self._cancel_event.set()
        self._busy_stage = None
        self._stop_progress_safely()
        self.destroy()


class ConfirmCloseDialog(ctk.CTkToplevel):
    """Ask user before aborting active background conversions."""

    def __init__(self, master: ctk.CTkBaseClass, palette: ThemePalette, lang: str, active_count: int) -> None:
        super().__init__(master)
        self.confirmed = False
        self.title(t("confirm_close_title", lang))
        self.configure(fg_color=palette.bg)
        self.resizable(False, False)
        self.transient(master)
        self.grab_set()
        _apply_window_icon(self)

        box = ctk.CTkFrame(self, fg_color=palette.card, border_color=palette.border, border_width=1, corner_radius=12)
        box.pack(fill="both", expand=True, padx=16, pady=16)

        ctk.CTkLabel(
            box,
            text=t("confirm_close_body", lang, count=active_count),
            font=font_body(),
            text_color=palette.text,
            wraplength=370,
            justify="left",
            anchor="w",
        ).pack(fill="x", padx=16, pady=(18, 18))

        btns = ctk.CTkFrame(box, fg_color="transparent")
        btns.pack(fill="x", padx=16, pady=(0, 16))

        ctk.CTkButton(
            btns,
            text=t("btn_continue_work", lang),
            font=font_body_bold(),
            fg_color=palette.accent,
            hover_color=palette.accent_hover,
            text_color=palette.accent_text,
            corner_radius=8,
            height=36,
            command=self._cancel,
        ).pack(side="right")

        ctk.CTkButton(
            btns,
            text=t("btn_stop_and_close", lang),
            font=font_body(),
            fg_color=palette.error_bg,
            hover_color=palette.border,
            text_color=palette.error_fg,
            corner_radius=8,
            height=36,
            command=self._confirm,
        ).pack(side="right", padx=(0, 8))

        self.protocol("WM_DELETE_WINDOW", self._cancel)
        _fit_and_center_over_parent(self, master, width=440, min_height=180, content_frame=box)

    def _confirm(self) -> None:
        self.confirmed = True
        self.destroy()

    def _cancel(self) -> None:
        self.confirmed = False
        self.destroy()


class EditMetadataDialog(ctk.CTkToplevel):
    """Modal dialog to edit book title, author, and optional output .azw3 filename."""

    def __init__(
        self,
        master: ctk.CTkBaseClass,
        palette: ThemePalette,
        lang: str,
        *,
        source_filename: str,
        initial_title: str,
        initial_author: str,
        initial_rename: bool = True,
    ) -> None:
        super().__init__(master)
        self._lang = lang
        self._palette = palette
        self.result: tuple[str, str, bool] | None = None

        self.title(t("edit_meta_title", lang))
        self.configure(fg_color=palette.bg)
        self.resizable(False, False)
        self.transient(master)
        self.grab_set()
        _apply_window_icon(self)

        box = ctk.CTkFrame(
            self,
            fg_color=palette.card,
            border_color=palette.border,
            border_width=1,
            corner_radius=12,
        )
        box.pack(fill="both", expand=True, padx=16, pady=16)
        box.grid_columnconfigure(0, weight=1)

        short_name = ellipsize_middle_or_end(source_filename, 46)
        ctk.CTkLabel(
            box,
            text=t("edit_meta_file_label", lang, name=short_name),
            font=font_tiny(),
            text_color=palette.muted,
            anchor="w",
        ).grid(row=0, column=0, sticky="ew", padx=16, pady=(16, 10))

        ctk.CTkLabel(
            box,
            text=t("edit_meta_book_title", lang),
            font=font_body_bold(),
            text_color=palette.text,
            anchor="w",
        ).grid(row=1, column=0, sticky="ew", padx=16, pady=(0, 4))

        self._title_var = ctk.StringVar(value=initial_title)
        self._title_entry = ctk.CTkEntry(
            box,
            textvariable=self._title_var,
            font=font_body(),
            fg_color=palette.input_bg,
            border_color=palette.border_strong,
            text_color=palette.text,
            height=36,
        )
        self._title_entry.grid(row=2, column=0, sticky="ew", padx=16, pady=(0, 12))

        ctk.CTkLabel(
            box,
            text=t("edit_meta_book_author", lang),
            font=font_body_bold(),
            text_color=palette.text,
            anchor="w",
        ).grid(row=3, column=0, sticky="ew", padx=16, pady=(0, 4))

        self._author_var = ctk.StringVar(value=initial_author)
        self._author_entry = ctk.CTkEntry(
            box,
            textvariable=self._author_var,
            placeholder_text=t("edit_meta_author_placeholder", lang),
            font=font_body(),
            fg_color=palette.input_bg,
            border_color=palette.border_strong,
            text_color=palette.text,
            height=36,
        )
        self._author_entry.grid(row=4, column=0, sticky="ew", padx=16, pady=(0, 12))

        self._rename_var = ctk.BooleanVar(value=initial_rename)
        ctk.CTkCheckBox(
            box,
            text=t("edit_meta_rename_file", lang),
            variable=self._rename_var,
            font=font_small(),
            fg_color=palette.accent,
            hover_color=palette.accent_hover,
            checkmark_color=palette.accent_text,
            border_color=palette.border_strong,
            text_color=palette.text,
        ).grid(row=5, column=0, sticky="w", padx=16, pady=(0, 16))

        btns = ctk.CTkFrame(box, fg_color="transparent")
        btns.grid(row=6, column=0, sticky="ew", padx=16, pady=(0, 16))

        self._error_label = ctk.CTkLabel(
            btns,
            text="",
            font=font_tiny(),
            text_color=palette.error_fg,
            height=20,
            anchor="w",
        )
        self._error_label.pack(side="left", fill="x", expand=True, padx=(0, 8))

        ctk.CTkButton(
            btns,
            text=t("btn_save", lang),
            font=font_body_bold(),
            fg_color=palette.accent,
            hover_color=palette.accent_hover,
            text_color=palette.accent_text,
            corner_radius=8,
            height=36,
            width=116,
            command=self._save,
        ).pack(side="right")

        ctk.CTkButton(
            btns,
            text=t("btn_cancel", lang),
            font=font_body(),
            fg_color=palette.surface,
            hover_color=palette.border,
            text_color=palette.text,
            border_color=palette.border,
            border_width=1,
            corner_radius=8,
            height=36,
            width=100,
            command=self._cancel,
        ).pack(side="right", padx=(0, 8))

        self.bind("<Return>", lambda _e: self._save())
        self.bind("<Escape>", lambda _e: self._cancel())
        self.protocol("WM_DELETE_WINDOW", self._cancel)
        _fit_and_center_over_parent(self, master, width=480, min_height=340, content_frame=box)
        self.after(80, self._focus_title)

    def _focus_title(self) -> None:
        if self.winfo_exists():
            try:
                self._title_entry.focus_set()
            except Exception:
                pass

    def _save(self) -> None:
        title = self._title_var.get().strip()
        if not title:
            self._error_label.configure(text=t("err_title_empty", self._lang))
            self._title_entry.focus_set()
            return
        author = self._author_var.get().strip()
        self.result = (title, author, bool(self._rename_var.get()))
        self.destroy()

    def _cancel(self) -> None:
        self.result = None
        self.destroy()


class KindleDuplicateDialog(ctk.CTkToplevel):
    """Restrained modal warning when one or more books already exist on Kindle."""

    def __init__(
        self,
        master: ctk.CTkBaseClass,
        palette: ThemePalette,
        lang: str,
        *,
        duplicates: list[tuple[str, str]],
        batch_mode: bool = False,
    ) -> None:
        super().__init__(master)
        self.choice = "cancel" if batch_mode else "skip"
        self.title(t("dup_kindle_title", lang))
        self.configure(fg_color=palette.bg)
        self.resizable(False, False)
        self.transient(master)
        self.grab_set()
        _apply_window_icon(self)

        is_single = (len(duplicates) == 1) and not batch_mode
        dlg_width = 480 if is_single else 540

        box = ctk.CTkFrame(
            self,
            fg_color=palette.card,
            border_color=palette.border,
            border_width=1,
            corner_radius=12,
        )
        box.pack(fill="both", expand=True, padx=16, pady=16)
        box.grid_columnconfigure(0, weight=1)

        if is_single:
            name, location = duplicates[0]
            body_text = t(
                "dup_kindle_single_body",
                lang,
                name=ellipsize_middle_or_end(name, 42),
                location=location,
            )
        else:
            shown = [f"- {ellipsize_middle_or_end(n, 48)}" for n, _ in duplicates[:5]]
            if len(duplicates) > 5:
                shown.append(f"и ещё {len(duplicates) - 5}…")
            body_text = t(
                "dup_kindle_batch_body",
                lang,
                count=len(duplicates),
                names="\n".join(shown),
            )

        ctk.CTkLabel(
            box,
            text=body_text,
            font=font_body(),
            text_color=palette.text,
            wraplength=dlg_width - 68,
            justify="left",
            anchor="w",
        ).grid(row=0, column=0, sticky="ew", padx=16, pady=(18, 18))

        btns = ctk.CTkFrame(box, fg_color="transparent")
        btns.grid(row=1, column=0, sticky="ew", padx=16, pady=(0, 16))

        if is_single:
            ctk.CTkButton(
                btns,
                text=t("btn_replace", lang),
                font=font_body_bold(),
                fg_color=palette.accent,
                hover_color=palette.accent_hover,
                text_color=palette.accent_text,
                corner_radius=8,
                height=36,
                width=116,
                command=lambda: self._pick("replace"),
            ).pack(side="right")

            ctk.CTkButton(
                btns,
                text=t("btn_skip", lang),
                font=font_body(),
                fg_color=palette.surface,
                hover_color=palette.border,
                text_color=palette.text,
                border_color=palette.border,
                border_width=1,
                corner_radius=8,
                height=36,
                width=116,
                command=lambda: self._pick("skip"),
            ).pack(side="right", padx=(0, 8))

            self.bind("<Return>", lambda _e: self._pick("replace"))
            self.bind("<Escape>", lambda _e: self._pick("skip"))
            self.protocol("WM_DELETE_WINDOW", lambda: self._pick("skip"))
        else:
            ctk.CTkButton(
                btns,
                text=t("btn_replace_all", lang),
                font=font_body_bold(),
                fg_color=palette.accent,
                hover_color=palette.accent_hover,
                text_color=palette.accent_text,
                corner_radius=8,
                height=36,
                width=126,
                command=lambda: self._pick("replace_all"),
            ).pack(side="right")

            ctk.CTkButton(
                btns,
                text=t("btn_skip_existing", lang),
                font=font_body(),
                fg_color=palette.accent_soft,
                hover_color=palette.border,
                text_color=palette.text,
                border_color=palette.border,
                border_width=1,
                corner_radius=8,
                height=36,
                width=196,
                command=lambda: self._pick("skip_existing"),
            ).pack(side="right", padx=(0, 8))

            ctk.CTkButton(
                btns,
                text=t("btn_cancel", lang),
                font=font_body(),
                fg_color=palette.surface,
                hover_color=palette.border,
                text_color=palette.text,
                border_color=palette.border,
                border_width=1,
                corner_radius=8,
                height=36,
                width=92,
                command=lambda: self._pick("cancel"),
            ).pack(side="left")

            self.bind("<Return>", lambda _e: self._pick("skip_existing"))
            self.bind("<Escape>", lambda _e: self._pick("cancel"))
            self.protocol("WM_DELETE_WINDOW", lambda: self._pick("cancel"))

        _fit_and_center_over_parent(self, master, width=dlg_width, min_height=180, content_frame=box)

    def _pick(self, choice: str) -> None:
        self.choice = choice
        self.destroy()


class UpdateDialog(ctk.CTkToplevel):
    """Modal OTA update dialog displaying release changelog, progress, and safe restart."""

    def __init__(
        self,
        master: ctk.CTkBaseClass,
        palette: ThemePalette,
        lang: str,
        *,
        update_info: UpdateInfo,
        has_active_conversions: Callable[[], bool],
        on_restart_ready: Callable[[], None],
    ) -> None:
        super().__init__(master)
        self._palette = palette
        self._lang = lang
        self._info = update_info
        self._has_active_conversions = has_active_conversions
        self._on_restart_ready = on_restart_ready
        self._cancel_event = threading.Event()
        self._downloading = False
        self._is_frozen = bool(getattr(sys, "frozen", False))

        self.title(t("update_title", lang))
        self.configure(fg_color=palette.bg)
        self.resizable(False, False)
        self.transient(master)
        self.grab_set()
        _apply_window_icon(self)

        box = ctk.CTkFrame(
            self,
            fg_color=palette.card,
            border_color=palette.border,
            border_width=1,
            corner_radius=12,
        )
        box.pack(fill="both", expand=True, padx=16, pady=16)
        box.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            box,
            text=t("update_heading", lang, version=update_info.version),
            font=font_heading(),
            text_color=palette.text,
            anchor="w",
        ).grid(row=0, column=0, sticky="ew", padx=16, pady=(16, 2))

        if update_info.asset_size > 0:
            sub_txt = t(
                "update_subtitle",
                lang,
                current=APP_VERSION,
                size=format_file_size(update_info.asset_size),
            )
        else:
            sub_txt = t("update_subtitle_nosize", lang, current=APP_VERSION)

        ctk.CTkLabel(
            box,
            text=sub_txt,
            font=font_tiny(),
            text_color=palette.muted,
            anchor="w",
        ).grid(row=1, column=0, sticky="ew", padx=16, pady=(0, 12))

        ctk.CTkLabel(
            box,
            text=t("update_changelog_label", lang),
            font=font_body_bold(),
            text_color=palette.text,
            anchor="w",
        ).grid(row=2, column=0, sticky="ew", padx=16, pady=(0, 6))

        self._changelog_box = ctk.CTkTextbox(
            box,
            height=190,
            fg_color=palette.surface,
            border_color=palette.border,
            border_width=1,
            corner_radius=8,
            text_color=palette.text,
            font=font_small(),
            wrap="word",
            scrollbar_button_color=palette.scrollbar_btn,
            scrollbar_button_hover_color=palette.scrollbar_hover,
        )
        self._changelog_box.grid(row=3, column=0, sticky="nsew", padx=16, pady=(0, 12))
        self._changelog_box.insert("1.0", update_info.changelog)
        self._changelog_box.configure(state="disabled")

        self._progress_frame = ctk.CTkFrame(box, fg_color="transparent")
        self._progress_bar = ctk.CTkProgressBar(
            self._progress_frame,
            mode="determinate",
            height=6,
            corner_radius=3,
            progress_color=palette.accent,
            fg_color=palette.border,
        )
        self._progress_bar.set(0.0)
        self._progress_bar.pack(fill="x", pady=(0, 6))

        self._status_label = ctk.CTkLabel(
            box,
            text="",
            font=font_tiny(),
            text_color=palette.muted,
            wraplength=460,
            justify="left",
            anchor="w",
        )
        self._status_label.grid(row=5, column=0, sticky="ew", padx=16, pady=(0, 10))

        btns = ctk.CTkFrame(box, fg_color="transparent")
        btns.grid(row=6, column=0, sticky="ew", padx=16, pady=(0, 16))

        action_label = t("btn_install_update" if self._is_frozen else "btn_open_release_page", lang)
        self._action_btn = ctk.CTkButton(
            btns,
            text=action_label,
            font=font_body_bold(),
            fg_color=palette.accent,
            hover_color=palette.accent_hover,
            text_color=palette.accent_text,
            corner_radius=8,
            height=36,
            command=self._handle_action,
        )
        self._action_btn.pack(side="right")

        self._later_btn = ctk.CTkButton(
            btns,
            text=t("btn_update_later", lang),
            font=font_body(),
            fg_color=palette.surface,
            hover_color=palette.border,
            text_color=palette.text,
            border_color=palette.border,
            border_width=1,
            corner_radius=8,
            height=36,
            width=96,
            command=self._handle_close,
        )
        self._later_btn.pack(side="right", padx=(0, 8))

        self.bind("<Escape>", lambda _e: self._handle_close())
        self.protocol("WM_DELETE_WINDOW", self._handle_close)
        _fit_and_center_over_parent(self, master, width=520, min_height=420, content_frame=box)

    def _handle_action(self) -> None:
        if not self._is_frozen:
            webbrowser.open(self._info.html_url)
            self.destroy()
            return
        if self._downloading:
            return
        if self._has_active_conversions():
            self._status_label.configure(
                text=t("err_update_active_jobs", self._lang),
                text_color=self._palette.error_fg,
            )
            return

        self._downloading = True
        self._action_btn.configure(state="disabled")
        self._status_label.configure(
            text=t("update_downloading_unknown", self._lang, done="0 Б"),
            text_color=self._palette.muted,
        )
        self._progress_frame.grid(row=4, column=0, sticky="ew", padx=16, pady=(0, 4))
        threading.Thread(target=self._download_worker, daemon=True, name="ota_download").start()

    def _download_worker(self) -> None:
        exe_path = Path(sys.executable).resolve()
        dest_path = exe_path.with_name(f"{exe_path.name}.download")

        def _on_progress(downloaded: int, total: int) -> None:
            if not self._cancel_event.is_set():
                self.after(0, lambda d=downloaded, tot=total: self._update_progress_ui(d, tot))

        try:
            download_and_verify_update(
                self._info,
                dest_path,
                progress_cb=_on_progress,
                cancel_event=self._cancel_event,
            )
            if self._cancel_event.is_set():
                return
            self.after(0, self._show_applying_status)
            apply_downloaded_update_and_restart(dest_path, current_exe=exe_path)
            self.after(0, self._finish_and_restart)
        except UpdateError as exc:
            if not self._cancel_event.is_set():
                self.after(0, lambda msg=exc.user_message: self._on_download_error(msg))
        except Exception:
            if not self._cancel_event.is_set():
                self.after(0, lambda: self._on_download_error(t("err_update_download", self._lang)))

    def _update_progress_ui(self, downloaded: int, total: int) -> None:
        if not self.winfo_exists():
            return
        if total > 0:
            frac = max(0.0, min(1.0, downloaded / total))
            pct = int(frac * 100)
            self._progress_bar.set(frac)
            txt = t(
                "update_downloading",
                self._lang,
                done=format_file_size(downloaded),
                total=format_file_size(total),
                pct=pct,
            )
        else:
            txt = t("update_downloading_unknown", self._lang, done=format_file_size(downloaded))
        self._status_label.configure(text=txt, text_color=self._palette.muted)

    def _show_applying_status(self) -> None:
        if self.winfo_exists():
            self._progress_bar.set(1.0)
            self._later_btn.configure(state="disabled")
            self._status_label.configure(
                text=t("update_applying", self._lang),
                text_color=self._palette.text,
            )

    def _finish_and_restart(self) -> None:
        if self.winfo_exists():
            self.destroy()
        self._on_restart_ready()

    def _on_download_error(self, message: str) -> None:
        self._downloading = False
        if not self.winfo_exists():
            return
        self._progress_frame.grid_forget()
        self._action_btn.configure(state="normal")
        self._later_btn.configure(state="normal")
        self._status_label.configure(text=message, text_color=self._palette.error_fg)

    def _handle_close(self) -> None:
        self._cancel_event.set()
        self.destroy()
