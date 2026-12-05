"""Main CustomTkinter + tkinterdnd2 window for KindleCleaner."""

from __future__ import annotations

import ctypes
import os
import queue
import subprocess
import sys
import tempfile
import threading
import tkinter as tk
import uuid
from concurrent.futures import ThreadPoolExecutor
from ctypes import wintypes
from pathlib import Path
from tkinter import filedialog

import customtkinter as ctk
from tkinterdnd2 import DND_FILES, TkinterDnD

from kindle_cleaner.calibre import (
    find_ebook_convert,
    find_ebook_meta,
    launch_ebook_preview,
    probe_metadata,
)
from kindle_cleaner.config import AppSettings, load_settings, save_settings
from kindle_cleaner.converter import (
    ConversionResult,
    convert_book,
    update_converted_book_metadata,
)
from kindle_cleaner.errors import ConversionCancelledError, ConversionError
from kindle_cleaner.gui.dialogs import (
    CalibreMissingDialog,
    ConfirmCloseDialog,
    ContrastSegmentedButton,
    EditMetadataDialog,
    KindleDuplicateDialog,
    ProfileHelpDialog,
    SafeScrollableFrame,
    UpdateDialog,
)
from kindle_cleaner.gui.drop_zone import DropZone
from kindle_cleaner.gui.kindle_library_view import KindleLibraryView
from kindle_cleaner.gui.queue_card import QueueCard, QueueItemState
from kindle_cleaner.gui.settings_dialog import SettingsDialog
from kindle_cleaner.gui.theme import (
    ThemePalette,
    apply_light_theme,
    font_body,
    font_body_bold,
    font_small,
    font_small_bold,
    font_tiny,
)
from kindle_cleaner.i18n import t
from kindle_cleaner.kindle_device import (
    KindleDeviceInfo,
    KindleExistingBook,
    detect_kindle,
    eject_kindle,
    find_existing_book_on_kindle,
    format_gb_size,
    send_to_kindle,
)
from kindle_cleaner.kindle_email import (
    KindleEmailError,
    load_smtp_config,
    send_file_to_kindle_email,
)
from kindle_cleaner.kindle_library import (
    KindleBookItem,
    KindleLibraryScanner,
    count_unique_authors,
    format_authors_count_ru,
    format_books_count_ru,
)
from kindle_cleaner.logging_setup import get_logger
from kindle_cleaner.metadata import parse_author_title_from_filename
from kindle_cleaner.paths import (
    SUPPORTED_EXTENSIONS,
    compose_book_stem,
    get_resource_path,
    is_azw3_file,
    is_supported_file,
    reveal_in_explorer,
)
from kindle_cleaner.rules import PROFILE_IDS
from kindle_cleaner.updater import UpdateInfo, check_for_update

logger = get_logger()


class KindleCleanerApp(ctk.CTk, TkinterDnD.DnDWrapper):
    """Main Windows 11-styled application window with drag & drop and background queue."""

    def __init__(self, initial_files: list[Path] | None = None) -> None:
        self._settings: AppSettings = load_settings()
        self._lang = self._settings.language
        self._palette: ThemePalette = apply_light_theme()

        super().__init__()
        self.TkdndVersion = TkinterDnD._require(self)

        self.title(t("app_title", self._lang))
        self.minsize(760, 540)
        self.configure(fg_color=self._palette.bg)

        self._last_normal_geometry = "820x620+100+100"
        self._current_side_pad = 24
        self._apply_geometry()
        self._apply_app_icon()

        # Worker & queue state
        self._executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="azw3_worker")
        self._events: queue.Queue[tuple] = queue.Queue()
        self._cancel_event = threading.Event()
        self._items: dict[str, QueueItemState] = {}
        self._cards: dict[str, QueueCard] = {}
        self._selected_item_id: str | None = None
        self._toast_after_id: str | None = None
        self._kindle_poll_after_id: str | None = None
        self._kindle_device: KindleDeviceInfo | None = None
        self._kindle_probe_in_flight = False
        self._pending_dup_prompts: list[tuple[str, KindleExistingBook, KindleDeviceInfo]] = []
        self._dup_dialog_open = False
        self._closing = False
        self._available_update: UpdateInfo | None = None
        self._update_dialog: UpdateDialog | None = None
        self._auto_prompted_update_version: str | None = None
        self._calibre_path: Path | None = find_ebook_convert()
        self._calibre_dialog: CalibreMissingDialog | None = None
        self._pending_files_after_calibre: list[Path] = []
        self._active_view: str = "convert"
        self._library_scanner = KindleLibraryScanner()
        self._library_books: list[KindleBookItem] = []
        self._library_scanned_once = False
        self._lib_scan_in_flight = False

        self._build_ui()
        self._register_dnd()
        self._bind_shortcuts()
        self.bind("<Configure>", self._on_window_configure)
        self.protocol("WM_DELETE_WINDOW", self._on_close_requested)

        self.after(60, self._poll_events)
        self.after(100, self._poll_kindle_device)
        self.after(1200, self._start_background_update_check)

        if self._calibre_path is None:
            self.after(220, self._show_calibre_missing_dialog)

        if initial_files:
            self.after(150, lambda: self.enqueue_files(initial_files))

    # ------------------------------------------------------------------
    # Window setup, HiDPI geometry & responsive centering
    # ------------------------------------------------------------------

    def _apply_app_icon(self) -> None:
        ico = get_resource_path("assets/app.ico")
        if ico.is_file():
            try:
                self.iconbitmap(str(ico))
            except Exception as exc:
                logger.debug("Could not set window icon: %s", exc)

    def _get_work_area(self) -> tuple[int, int, int, int]:
        """Return Windows desktop work area (left, top, right, bottom) in physical pixels."""
        if sys.platform == "win32":
            try:
                rect = wintypes.RECT()
                if ctypes.windll.user32.SystemParametersInfoW(48, 0, ctypes.byref(rect), 0):
                    return rect.left, rect.top, rect.right, rect.bottom
            except Exception:
                pass
        return 0, 0, self.winfo_screenwidth(), self.winfo_screenheight()

    def _apply_geometry(self) -> None:
        default_w, default_h = 820, 620
        work_l, work_t, work_r, work_b = self._get_work_area()
        work_w = max(720, work_r - work_l)
        work_h = max(540, work_b - work_t)

        try:
            scale = max(1.0, float(self._get_window_scaling()))
        except Exception:
            scale = 1.0

        max_logical_w = max(720, int((work_w - 40) / scale))
        max_logical_h = max(540, int((work_h - 60) / scale))

        w, h = min(default_w, max_logical_w), min(default_h, max_logical_h)
        x: int | None = None
        y: int | None = None

        geom = self._settings.window_geometry
        if geom:
            try:
                size_part, *pos_parts = geom.split("+")
                w_str, h_str = size_part.split("x")
                w = max(720, min(int(w_str), max_logical_w))
                h = max(540, min(int(h_str), max_logical_h))
                if len(pos_parts) == 2:
                    x, y = int(pos_parts[0]), int(pos_parts[1])
            except Exception:
                w, h = min(default_w, max_logical_w), min(default_h, max_logical_h)
                x, y = None, None

        phys_w = int(w * scale)
        phys_h = int(h * scale)

        if x is None or y is None:
            x = work_l + max(20, (work_w - phys_w) // 2)
            y = work_t + max(20, (work_h - phys_h) // 2)
        else:
            x = max(work_l, min(x, work_r - min(phys_w, work_w)))
            y = max(work_t, min(y, work_b - min(phys_h, work_h)))

        geom_str = f"{w}x{h}+{x}+{y}"
        self._last_normal_geometry = geom_str
        self.geometry(geom_str)

        if self._settings.window_maximized:
            self.after(60, lambda: self.state("zoomed"))

    def _on_window_configure(self, event: tk.Event) -> None:
        if event.widget is not self:
            return
        try:
            if self.state() == "normal":
                self._last_normal_geometry = self.geometry()
        except Exception:
            pass

        try:
            lw = self._reverse_window_scaling(self.winfo_width())
        except Exception:
            lw = self.winfo_width()
        side_pad = max(24, (lw - 920) // 2)
        if abs(side_pad - self._current_side_pad) >= 2:
            self._current_side_pad = side_pad
            self._main_column.grid(row=0, column=0, sticky="nsew", padx=side_pad)

    def _build_ui(self) -> None:
        p = self._palette
        lang = self._lang

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)

        # Centered responsive container (max 920px logical width when maximized)
        self._main_column = ctk.CTkFrame(self, fg_color="transparent")
        self._main_column.grid(row=0, column=0, sticky="nsew", padx=self._current_side_pad)
        self._main_column.grid_columnconfigure(0, weight=1)
        self._main_column.grid_rowconfigure(0, weight=0, minsize=0)
        self._main_column.grid_rowconfigure(1, weight=1)
        self._main_column.grid_rowconfigure(2, weight=0, minsize=0)
        self._main_column.grid_rowconfigure(3, weight=0, minsize=0)
        self._main_column.grid_rowconfigure(4, weight=0, minsize=0)
        self._main_column.grid_rowconfigure(5, weight=0, minsize=52)

        # 0. Contextual view switcher bar (shown only while a Kindle is connected)
        self._view_bar = ctk.CTkFrame(self._main_column, fg_color="transparent")
        self._view_bar.grid_columnconfigure(1, weight=1)

        tab_capsule = ctk.CTkFrame(self._view_bar, fg_color=p.seg_bg, corner_radius=9, height=36)
        tab_capsule.grid(row=0, column=0, sticky="w")

        self._tab_convert_btn = ctk.CTkButton(
            tab_capsule,
            text=t("tab_convert", lang),
            font=font_small(),
            height=30,
            corner_radius=7,
            fg_color=p.seg_selected,
            hover_color=p.seg_selected_hover,
            text_color=p.seg_selected_text,
            command=lambda: self._set_active_view("convert"),
        )
        self._tab_convert_btn.pack(side="left", padx=(3, 2), pady=3)

        self._tab_library_btn = ctk.CTkButton(
            tab_capsule,
            text=t("tab_kindle_lib", lang),
            font=font_small(),
            height=30,
            corner_radius=7,
            fg_color=p.seg_unselected,
            hover_color=p.seg_unselected_hover,
            text_color=p.seg_text,
            command=lambda: self._set_active_view("library"),
        )
        self._tab_library_btn.pack(side="left", padx=(0, 3), pady=3)

        self._lib_summary_label = ctk.CTkLabel(
            self._view_bar,
            text="",
            font=font_small(),
            text_color=p.muted,
            anchor="e",
        )
        self._lib_summary_label.grid(row=0, column=1, sticky="e", padx=(12, 0))

        self._refresh_lib_btn = ctk.CTkButton(
            self._view_bar,
            text=t("btn_refresh_lib", lang),
            font=font_small(),
            height=32,
            width=86,
            corner_radius=8,
            fg_color=p.card,
            hover_color=p.card_hover,
            text_color=p.text,
            border_color=p.border,
            border_width=1,
            command=self._refresh_kindle_library,
        )

        # 1. Adaptive DropZone (fills window when empty, shrinks to compact strip when queued)
        self._drop_zone = DropZone(
            self._main_column,
            palette=p,
            lang=lang,
            on_browse=self._open_file_dialog,
        )
        self._drop_zone.grid(row=1, column=0, sticky="nsew", padx=0, pady=(20, 12))

        # 2. Profile selector bar + inline 'Что это?' + contextual 'Очистить завершённые'
        self._profile_bar = ctk.CTkFrame(self._main_column, fg_color="transparent")
        profile_bar = self._profile_bar
        profile_bar.grid(row=2, column=0, sticky="ew", padx=0, pady=(0, 12))
        profile_bar.grid_columnconfigure(3, weight=1)

        self._profile_label = ctk.CTkLabel(
            profile_bar,
            text=t("profile_label", lang),
            font=font_body_bold(),
            text_color=p.text,
        )
        self._profile_label.grid(row=0, column=0, sticky="w", padx=(0, 12))

        self._profile_label_to_id = {t(f"profile_{pid}", lang): pid for pid in PROFILE_IDS}
        self._profile_id_to_label = {v: k for k, v in self._profile_label_to_id.items()}

        self._profile_var = ctk.StringVar(
            value=self._profile_id_to_label.get(
                self._settings.default_profile,
                t("profile_mild", lang),
            )
        )
        self._profile_selector = ContrastSegmentedButton(
            profile_bar,
            values=list(self._profile_label_to_id.keys()),
            variable=self._profile_var,
            command=self._on_profile_changed,
            font=font_small(),
            height=36,
            corner_radius=9,
            border_width=3,
            fg_color=p.seg_bg,
            selected_color=p.seg_selected,
            selected_hover_color=p.seg_selected_hover,
            selected_text_color=p.seg_selected_text,
            unselected_color=p.seg_unselected,
            unselected_hover_color=p.seg_unselected_hover,
            text_color=p.seg_text,
        )
        self._profile_selector.grid(row=0, column=1, sticky="w")

        self._help_btn = ctk.CTkButton(
            profile_bar,
            text=t("btn_profile_help", lang),
            font=font_small(),
            width=82,
            height=36,
            corner_radius=9,
            fg_color=p.seg_bg,
            hover_color=p.seg_unselected_hover,
            text_color=p.muted,
            border_width=0,
            command=self._open_profile_help,
        )
        self._help_btn.grid(row=0, column=2, sticky="w", padx=(8, 0))

        self._clear_done_btn = ctk.CTkButton(
            profile_bar,
            text=t("btn_clear_done", lang),
            font=font_small(),
            height=32,
            corner_radius=8,
            fg_color=p.card,
            hover_color=p.card_hover,
            text_color=p.text,
            border_color=p.border,
            border_width=1,
            command=self._clear_completed,
        )

        # 2b. Contextual profile mismatch banner (shown when active profile differs from queued books)
        self._reconvert_banner = ctk.CTkFrame(
            self._main_column,
            fg_color=p.accent_soft,
            border_color=p.border,
            border_width=1,
            corner_radius=10,
        )
        self._reconvert_banner.grid_columnconfigure(0, weight=1)
        self._reconvert_banner_label = ctk.CTkLabel(
            self._reconvert_banner,
            text="",
            font=font_small(),
            text_color=p.text,
            anchor="w",
        )
        self._reconvert_banner_label.grid(row=0, column=0, sticky="ew", padx=(12, 8), pady=8)

        self._reconvert_all_btn = ctk.CTkButton(
            self._reconvert_banner,
            text=t("btn_reconvert_one", lang),
            font=font_small_bold(),
            height=30,
            corner_radius=7,
            fg_color=p.accent,
            hover_color=p.accent_hover,
            text_color=p.accent_text,
            command=self._reconvert_mismatched_items,
        )
        self._reconvert_all_btn.grid(row=0, column=1, sticky="e", padx=(0, 10), pady=6)

        # 3. Scrollable queue container (hidden until >= 1 book is queued)
        self._queue_container = ctk.CTkFrame(
            self._main_column,
            fg_color=p.surface,
            border_color=p.border,
            border_width=1,
            corner_radius=12,
        )
        self._queue_container.grid_columnconfigure(0, weight=1)
        self._queue_container.grid_rowconfigure(0, weight=1)

        self._queue_scroll = SafeScrollableFrame(
            self._queue_container,
            fg_color="transparent",
            corner_radius=10,
            scrollbar_fg_color="transparent",
            scrollbar_button_color=p.scrollbar_btn,
            scrollbar_button_hover_color=p.scrollbar_hover,
        )
        self._queue_scroll.grid(row=0, column=0, sticky="nsew", padx=6, pady=6)
        self._queue_scroll.grid_columnconfigure(0, weight=1)
        self._queue_scroll._parent_canvas.bind("<Configure>", lambda _e: self._sync_queue_scrollbar(), add=True)

        # 3b. Scrollable Kindle library view (shown when switched to 'На Kindle')
        self._library_view = KindleLibraryView(
            self._main_column,
            palette=p,
            lang=lang,
            on_show_in_folder=self._show_in_folder,
            on_open_file=self._open_output_file,
        )

        # 4. Single unified bottom footer (Kindle cluster | counter | Настройки)
        footer = ctk.CTkFrame(self._main_column, fg_color="transparent")
        footer.grid(row=5, column=0, sticky="ew", padx=0, pady=(4, 18))
        footer.grid_columnconfigure(1, weight=1)

        kindle_cluster = ctk.CTkFrame(footer, fg_color="transparent")
        kindle_cluster.grid(row=0, column=0, sticky="w")

        self._kindle_status_label = ctk.CTkLabel(
            kindle_cluster,
            text=t("kindle_disconnected", lang),
            font=font_small(),
            text_color=p.muted,
            anchor="w",
        )
        self._kindle_status_label.grid(row=0, column=0, sticky="w")

        self._auto_send_var = ctk.BooleanVar(value=self._settings.auto_send_to_kindle)
        self._auto_send_chk = ctk.CTkCheckBox(
            kindle_cluster,
            text=t("auto_send_kindle", lang),
            variable=self._auto_send_var,
            font=font_small(),
            checkbox_width=18,
            checkbox_height=18,
            fg_color=p.accent,
            hover_color=p.accent_hover,
            checkmark_color=p.accent_text,
            border_color=p.border_strong,
            text_color=p.text,
            command=self._on_auto_send_toggled,
        )

        self._send_all_kindle_btn = ctk.CTkButton(
            kindle_cluster,
            text="",
            font=font_small_bold(),
            height=30,
            corner_radius=8,
            fg_color=p.accent,
            hover_color=p.accent_hover,
            text_color=p.accent_text,
            command=self._send_all_done_to_kindle,
        )

        self._eject_kindle_btn = ctk.CTkButton(
            kindle_cluster,
            text=t("btn_eject_kindle", lang),
            font=font_small(),
            height=30,
            width=80,
            corner_radius=8,
            fg_color="transparent",
            hover_color=p.accent_soft,
            text_color=p.muted,
            border_color=p.border,
            border_width=1,
            command=self._eject_kindle,
        )

        self._counter_label = ctk.CTkLabel(
            footer,
            text="",
            font=font_small(),
            text_color=p.muted,
        )

        right_cluster = ctk.CTkFrame(footer, fg_color="transparent")
        right_cluster.grid(row=0, column=2, sticky="e")

        self._update_btn = ctk.CTkButton(
            right_cluster,
            text="",
            font=font_small(),
            height=34,
            corner_radius=9,
            fg_color=p.accent_soft,
            hover_color=p.border,
            text_color=p.text,
            border_color=p.border_strong,
            border_width=1,
            command=self._open_update_dialog,
        )

        self._settings_btn = ctk.CTkButton(
            right_cluster,
            text=t("btn_settings", lang),
            font=font_body(),
            height=34,
            corner_radius=9,
            fg_color=p.card,
            hover_color=p.card_hover,
            text_color=p.text,
            border_color=p.border,
            border_width=1,
            command=self._open_settings,
        )
        self._settings_btn.grid(row=0, column=1, sticky="e")

        # 5. Floating toast overlay
        self._toast_frame = ctk.CTkFrame(
            self,
            fg_color=p.toast_bg,
            corner_radius=10,
        )
        self._toast_label = ctk.CTkLabel(
            self._toast_frame,
            text="",
            font=font_body_bold(),
            text_color=p.toast_fg,
            padx=16,
            pady=8,
        )
        self._toast_label.pack()

        self._refresh_empty_and_counter()

    def _register_dnd(self) -> None:
        targets = [self, *self._drop_zone.get_dnd_widgets()]
        for widget in targets:
            try:
                widget.drop_target_register(DND_FILES)
                widget.dnd_bind("<<DropEnter>>", self._on_drag_enter)
                widget.dnd_bind("<<DropLeave>>", self._on_drag_leave)
                widget.dnd_bind("<<Drop>>", self._on_drop)
            except Exception as exc:
                logger.warning("Failed to register DnD on %s: %s", widget, exc)

    def _bind_shortcuts(self) -> None:
        self.bind("<Control-KeyPress>", self._on_ctrl_keypress)
        self.bind("<Delete>", self._on_delete_key)

    def _on_ctrl_keypress(self, event) -> None:
        # Handle Ctrl+O on both English ('o') and Russian ('щ', keycode 79) layouts
        if event.keycode == 79 or (event.keysym or "").lower() in ("o", "cyrillic_shcha"):
            self._open_file_dialog()

    def _on_delete_key(self, _event) -> None:
        if self._selected_item_id and self._selected_item_id in self._items:
            self._remove_item(self._selected_item_id)

    # ------------------------------------------------------------------
    # Drag & Drop handlers
    # ------------------------------------------------------------------

    def _on_drag_enter(self, _event) -> str:
        self._drop_zone.set_drag_active(True)
        return "copy"

    def _on_drag_leave(self, _event) -> None:
        self._drop_zone.set_drag_active(False)

    def _on_drop(self, event) -> str:
        self._drop_zone.set_drag_active(False)
        raw_data = getattr(event, "data", "") or ""
        try:
            paths = [Path(p) for p in self.tk.splitlist(raw_data) if p.strip()]
        except Exception:
            paths = [Path(raw_data.strip("{}"))] if raw_data.strip() else []
        if paths:
            self.enqueue_files(paths)
        return "copy"

    def _open_file_dialog(self) -> None:
        patterns = " ".join(f"*{ext}" for ext in sorted(SUPPORTED_EXTENSIONS))
        chosen = filedialog.askopenfilenames(
            parent=self,
            title=t("file_dialog_title", self._lang),
            filetypes=[
                (t("file_dialog_all_books", self._lang), patterns),
                (t("file_dialog_all_files", self._lang), "*.*"),
            ],
        )
        if chosen:
            self.enqueue_files([Path(p) for p in chosen])

    # ------------------------------------------------------------------
    # Queue & conversion orchestration
    # ------------------------------------------------------------------

    def _active_profile(self) -> str:
        return self._profile_label_to_id.get(self._profile_var.get(), self._settings.default_profile)

    def enqueue_files(self, paths: list[Path]) -> None:
        """Validate, deduplicate, and enqueue dropped/selected books."""
        if self._active_view == "library":
            self._set_active_view("convert")

        if self._calibre_path is None:
            self._calibre_path = find_ebook_convert()
            if self._calibre_path is None:
                seen_pending = {os.path.normcase(str(p)) for p in self._pending_files_after_calibre}
                for p in paths:
                    norm = os.path.normcase(str(p))
                    if norm not in seen_pending:
                        self._pending_files_after_calibre.append(p)
                        seen_pending.add(norm)
                self._show_calibre_missing_dialog()
                return

        expanded: list[Path] = []
        for p in paths:
            if p.is_dir():
                for child in sorted(p.iterdir()):
                    if child.is_file() and is_supported_file(child):
                        expanded.append(child)
            else:
                expanded.append(p)

        existing_by_norm = {
            os.path.normcase(str(item.source_path.resolve())): item
            for item in self._items.values()
        }

        added_any = False
        for path in expanded:
            if not path.is_file():
                continue
            if is_azw3_file(path):
                self.show_toast(t("toast_already_azw3", self._lang, name=path.name), kind="warning")
                continue
            if not is_supported_file(path):
                self.show_toast(t("toast_unsupported", self._lang, name=path.name), kind="warning")
                continue

            norm = os.path.normcase(str(path.resolve()))
            existing_item = existing_by_norm.get(norm)
            if existing_item is not None:
                active_prof = self._active_profile()
                if existing_item.status in ("done", "error") and existing_item.profile != active_prof:
                    self._reconvert_item(existing_item.item_id, active_prof)
                else:
                    self.show_toast(t("toast_duplicate", self._lang, name=path.name), kind="warning")
                continue

            if path.suffix.lower() == ".pdf":
                self.show_toast(t("toast_pdf_notice", self._lang), kind="warning")

            profile = self._active_profile()
            item_id = uuid.uuid4().hex
            parsed_author, parsed_title = parse_author_title_from_filename(path)
            state = QueueItemState(
                item_id=item_id,
                source_path=path,
                status="waiting",
                profile=profile,
                title=parsed_title,
                author=parsed_author or "",
                rename_output=False,
            )
            existing_by_norm[norm] = state
            self._items[item_id] = state
            card = QueueCard(
                self._queue_scroll,
                state=state,
                palette=self._palette,
                lang=self._lang,
                on_select=self._select_item,
                on_remove=self._remove_item,
                on_show_in_folder=self._show_in_folder,
                on_open_file=self._open_output_file,
                on_edit_meta=self._open_edit_metadata,
                on_send_to_kindle=self._start_send_to_kindle,
                kindle_connected=(self._kindle_device is not None),
                on_reconvert=self._reconvert_item,
                on_send_to_kindle_email=self._start_send_to_kindle_email,
            )
            card.pack(fill="x", padx=6, pady=5)
            self._cards[item_id] = card
            added_any = True

            effective_rules = self._settings.get_effective_rules(profile)
            out_dir = self._settings.resolve_output_dir(path)
            keep_raw = self._settings.keep_uncleaned_copy
            calibre_exe = self._calibre_path

            self._executor.submit(
                self._worker_convert,
                item_id,
                path,
                profile,
                effective_rules,
                out_dir,
                keep_raw,
                calibre_exe,
            )

        if added_any:
            self._refresh_empty_and_counter()

    def _mismatched_reconvert_ids(self) -> list[str]:
        active = self._active_profile()
        return [
            iid
            for iid, st in self._items.items()
            if st.status in ("done", "error") and not st.sending_to_kindle and st.profile != active
        ]

    def _reconvert_item(self, item_id: str, new_profile: str | None = None) -> None:
        state = self._items.get(item_id)
        card = self._cards.get(item_id)
        if state is None or card is None:
            return
        if state.status in ("waiting", "converting") or state.sending_to_kindle:
            return

        if self._calibre_path is None:
            self._calibre_path = find_ebook_convert()
            if self._calibre_path is None:
                self._show_calibre_missing_dialog()
                return

        target_profile = new_profile or self._active_profile()
        state.profile = target_profile
        state.status = "waiting"
        state.error_message = ""
        state.sent_to_kindle = False
        state.uncleaned_path = None
        card.refresh_state()
        self._refresh_empty_and_counter()

        effective_rules = self._settings.get_effective_rules(target_profile)
        out_dir = self._settings.resolve_output_dir(state.source_path)
        keep_raw = self._settings.keep_uncleaned_copy
        calibre_exe = self._calibre_path
        self._executor.submit(
            self._worker_convert,
            item_id,
            state.source_path,
            target_profile,
            effective_rules,
            out_dir,
            keep_raw,
            calibre_exe,
        )

    def _reconvert_mismatched_items(self) -> None:
        ids = self._mismatched_reconvert_ids()
        if not ids:
            return
        active = self._active_profile()
        for iid in ids:
            self._reconvert_item(iid, active)
        prof_label = self._profile_id_to_label.get(active, t("profile_mild", self._lang))
        self.show_toast(t("toast_reconvert_started", self._lang, profile=prof_label), kind="info")

    def _worker_convert(
        self,
        item_id: str,
        source_path: Path,
        profile: str,
        effective_rules: dict[str, bool],
        output_dir: Path | None,
        keep_uncleaned: bool,
        calibre_exe: Path | None,
    ) -> None:
        if self._cancel_event.is_set():
            return
        state = self._items.get(item_id)
        custom_title = state.custom_title if state is not None else None
        custom_author = state.custom_author if state is not None else None
        custom_stem = (
            compose_book_stem(custom_author, custom_title or "")
            if state is not None and state.rename_output and custom_title
            else None
        )

        self._events.put(("started", item_id))
        try:
            result = convert_book(
                source_path,
                profile=profile,
                enabled_rules=effective_rules,
                output_dir=output_dir,
                keep_uncleaned_copy=keep_uncleaned,
                ebook_convert_path=calibre_exe,
                cancel_event=self._cancel_event,
                custom_title=custom_title,
                custom_author=custom_author,
                custom_output_stem=custom_stem,
            )
            self._events.put(("done", item_id, result))
        except ConversionCancelledError:
            self._events.put(("cancelled", item_id))
        except ConversionError as exc:
            self._events.put(("error", item_id, exc.user_message))
        except Exception:
            logger.exception("Unexpected error converting %s", source_path)
            self._events.put(("error", item_id, t("err_unknown", self._lang)))

    def _worker_update_metadata(
        self,
        item_id: str,
        source_path: Path,
        output_path: Path,
        uncleaned_path: Path | None,
        title: str,
        author: str,
        had_source_cover: bool,
        rename_file: bool,
        output_dir: Path | None,
        calibre_exe: Path | None,
    ) -> None:
        try:
            updated = update_converted_book_metadata(
                source_path=source_path,
                output_path=output_path,
                uncleaned_path=uncleaned_path,
                title=title,
                authors=author,
                had_source_cover=had_source_cover,
                rename_file=rename_file,
                output_dir=output_dir,
                ebook_convert_path=calibre_exe,
            )
            self._events.put(("meta_updated", item_id, updated))
        except ConversionError as exc:
            self._events.put(("meta_error", item_id, exc.user_message))
        except Exception:
            logger.exception("Unexpected error updating metadata for %s", output_path)
            self._events.put(("meta_error", item_id, t("err_unknown", self._lang)))

    def _open_edit_metadata(self, item_id: str) -> None:
        state = self._items.get(item_id)
        card = self._cards.get(item_id)
        if state is None or card is None:
            return

        init_title = state.title
        init_author = state.author

        # If not yet edited, peek embedded metadata from source file for accurate pre-fill
        if state.status == "waiting" and state.custom_title is None and self._calibre_path is not None:
            meta_exe = find_ebook_meta(self._calibre_path)
            if meta_exe is not None:
                try:
                    with tempfile.TemporaryDirectory(prefix="kc_probe_") as tmp_str:
                        probed = probe_metadata(meta_exe, state.source_path, Path(tmp_str))
                        if probed.title.strip():
                            init_title = probed.title.strip()
                        if probed.authors.strip():
                            init_author = probed.authors.strip()
                except Exception:
                    pass

        dlg = EditMetadataDialog(
            self,
            self._palette,
            self._lang,
            source_filename=state.source_path.name,
            initial_title=init_title,
            initial_author=init_author,
            initial_rename=True,
        )
        self.wait_window(dlg)
        if dlg.result is None:
            return

        new_title, new_author, rename_file = dlg.result
        state.custom_title = new_title
        state.custom_author = new_author
        state.title = new_title
        state.author = new_author
        state.rename_output = rename_file
        state.sent_to_kindle = False
        card.refresh_state()

        if state.status == "done" and state.output_path is not None:
            self._executor.submit(
                self._worker_update_metadata,
                item_id,
                state.source_path,
                state.output_path,
                state.uncleaned_path,
                new_title,
                new_author,
                state.had_source_cover,
                rename_file,
                None,
                self._calibre_path,
            )
        elif state.status == "converting":
            state.pending_meta_update = True

    def _poll_events(self) -> None:
        if self._closing:
            return
        try:
            while True:
                ev = self._events.get_nowait()
                kind = ev[0]
                item_id = ev[1]
                state = self._items.get(item_id)
                card = self._cards.get(item_id)
                if kind in (
                    "kindle_detected",
                    "kindle_library_scanned",
                    "kindle_ejected",
                    "kindle_batch_done",
                    "kindle_batch_checked",
                    "update_available",
                ):
                    if kind == "kindle_detected":
                        self._apply_kindle_device_state(ev[2])
                    elif kind == "kindle_library_scanned":
                        self._handle_kindle_library_scanned(bool(ev[2]), ev[3])
                    elif kind == "kindle_batch_checked":
                        self._handle_batch_checked(ev[2], ev[3])
                    elif kind == "kindle_batch_done":
                        count = int(ev[2])
                        if count > 0:
                            self.show_toast(t("toast_sent_batch_kindle", self._lang, count=count), kind="success")
                        self._library_scanner.invalidate()
                        self._poll_kindle_device(force_immediate=True)
                    elif kind == "kindle_ejected":
                        if bool(ev[2]):
                            self._apply_kindle_device_state(None)
                            self.show_toast(t("toast_kindle_ejected", self._lang), kind="success")
                        else:
                            self.show_toast(str(ev[3]), kind="warning", duration_ms=4500)
                    elif kind == "update_available":
                        self._set_available_update(ev[2], auto_popup=True)
                    continue
                if state is None or card is None:
                    continue

                if kind == "started":
                    state.status = "converting"
                    card.refresh_state()
                elif kind == "done":
                    result: ConversionResult = ev[2]
                    state.status = "done"
                    state.output_path = result.output_path
                    state.epub_path = result.epub_path
                    state.uncleaned_path = result.uncleaned_path
                    state.warnings = result.warnings
                    state.had_source_cover = result.had_source_cover
                    if state.pending_meta_update and state.custom_title:
                        state.pending_meta_update = False
                        self._executor.submit(
                            self._worker_update_metadata,
                            item_id,
                            state.source_path,
                            result.output_path,
                            result.uncleaned_path,
                            state.custom_title,
                            state.custom_author or "",
                            result.had_source_cover,
                            state.rename_output,
                            None,
                            self._calibre_path,
                        )
                    else:
                        state.title = result.title or state.title
                        state.author = result.authors
                        if self._kindle_device is not None and self._kindle_device.mode == "usb":
                            state.already_on_kindle = (
                                find_existing_book_on_kindle(
                                    result.output_path,
                                    device=self._kindle_device,
                                    target_subdir=self._settings.kindle_target_folder,
                                    ebook_convert_path=self._calibre_path,
                                    book_title=state.title,
                                    book_author=state.author,
                                )
                                is not None
                            )
                        if self._settings.auto_send_to_kindle and self._kindle_device is not None:
                            self._start_send_to_kindle(item_id, silent_if_missing=True)
                        smtp_cfg = load_smtp_config()
                        if (
                            smtp_cfg.auto_send_after_convert
                            and state.epub_path is not None
                            and state.epub_path.is_file()
                        ):
                            self._start_send_to_kindle_email(item_id, silent_if_unconfigured=True)
                    card.refresh_state()
                    self.show_toast(t("toast_book_ready", self._lang), kind="success")
                elif kind == "meta_updated":
                    updated: ConversionResult = ev[2]
                    state.output_path = updated.output_path
                    epub_twin = updated.output_path.with_suffix(".epub")
                    if epub_twin.is_file():
                        state.epub_path = epub_twin
                    state.uncleaned_path = updated.uncleaned_path
                    state.title = updated.title
                    state.author = updated.authors
                    state.sent_to_kindle = False
                    if self._kindle_device is not None and self._kindle_device.mode == "usb":
                        state.already_on_kindle = (
                            find_existing_book_on_kindle(
                                updated.output_path,
                                device=self._kindle_device,
                                target_subdir=self._settings.kindle_target_folder,
                                ebook_convert_path=self._calibre_path,
                                book_title=state.title,
                                book_author=state.author,
                            )
                            is not None
                        )
                    card.refresh_state()
                    self.show_toast(t("toast_meta_updated", self._lang), kind="success")
                    if self._settings.auto_send_to_kindle and self._kindle_device is not None:
                        self._start_send_to_kindle(item_id, silent_if_missing=True)
                elif kind == "meta_error":
                    self.show_toast(str(ev[2]), kind="warning", duration_ms=4000)
                elif kind == "kindle_dup_prompt":
                    existing: KindleExistingBook = ev[2]
                    dev_snapshot: KindleDeviceInfo = ev[3]
                    state.already_on_kindle = True
                    card.refresh_state()
                    self._enqueue_duplicate_prompt(item_id, existing, dev_snapshot)
                elif kind == "kindle_sent":
                    state.sending_to_kindle = False
                    state.sent_to_kindle = True
                    state.already_on_kindle = False
                    card.refresh_state()
                    if not ev[2]:  # silent batch flag
                        sent_name = str(ev[3]) if len(ev) > 3 and ev[3] else (state.output_path.name if state.output_path else state.title)
                        self.show_toast(
                            t("toast_sent_to_kindle", self._lang, name=sent_name),
                            kind="success",
                        )
                    self._library_scanner.invalidate()
                    self._poll_kindle_device(force_immediate=True)
                elif kind == "kindle_send_error":
                    state.sending_to_kindle = False
                    card.refresh_state()
                    self.show_toast(str(ev[2]), kind="warning", duration_ms=4500)
                elif kind == "email_sent":
                    state.sending_by_email = False
                    state.sent_by_email = True
                    card.refresh_state()
                    recipient = str(ev[2])
                    sent_name = state.epub_path.name if state.epub_path else state.title
                    self.show_toast(
                        t("toast_email_sent", self._lang, recipient=recipient, name=sent_name),
                        kind="success",
                    )
                elif kind == "email_send_error":
                    state.sending_by_email = False
                    card.refresh_state()
                    self.show_toast(
                        t("toast_email_error", self._lang, error=str(ev[2])),
                        kind="warning",
                        duration_ms=4500,
                    )
                elif kind == "error":
                    state.status = "error"
                    state.error_message = str(ev[2])
                    card.refresh_state()
                elif kind == "cancelled":
                    state.status = "error"
                    state.error_message = t("err_cancelled", self._lang)
                    card.refresh_state()

                self._refresh_empty_and_counter()
        except queue.Empty:
            pass
        finally:
            if not self._closing:
                self.after(60, self._poll_events)

    def _select_item(self, item_id: str) -> None:
        if self._selected_item_id and self._selected_item_id in self._cards:
            self._cards[self._selected_item_id].set_selected(False)
        self._selected_item_id = item_id
        if item_id in self._cards:
            self._cards[item_id].set_selected(True)

    def _remove_item(self, item_id: str) -> None:
        state = self._items.get(item_id)
        if state is None:
            return
        if state.status == "converting":
            return
        card = self._cards.pop(item_id, None)
        if card is not None:
            card.destroy()
        self._items.pop(item_id, None)
        if self._selected_item_id == item_id:
            self._selected_item_id = None
        self._refresh_empty_and_counter()

    def _clear_completed(self) -> None:
        to_remove = [
            item_id
            for item_id, st in self._items.items()
            if st.status in ("done", "error")
        ]
        for item_id in to_remove:
            self._remove_item(item_id)

    def _sync_queue_scrollbar(self) -> None:
        """Show the queue scrollbar only when items actually overflow the container."""
        if not self._items:
            return
        try:
            self._queue_scroll.update_idletasks()
            lo, hi = self._queue_scroll._parent_canvas.yview()
            if lo <= 0.0 and hi >= 0.999:
                self._queue_scroll._scrollbar.grid_remove()
            else:
                self._queue_scroll._scrollbar.grid()
        except Exception:
            pass

    def _refresh_empty_and_counter(self) -> None:
        total = len(self._items)
        done = sum(1 for st in self._items.values() if st.status == "done")
        finished = sum(1 for st in self._items.values() if st.status in ("done", "error"))
        mismatched = self._mismatched_reconvert_ids()

        if self._active_view == "library" and self._kindle_device is not None:
            self._drop_zone.grid_remove()
            self._profile_bar.grid_remove()
            self._reconvert_banner.grid_remove()
            self._queue_container.grid_remove()
            self._main_column.grid_rowconfigure(1, weight=1, minsize=180)
            self._main_column.grid_rowconfigure(2, weight=0, minsize=0)
            self._main_column.grid_rowconfigure(3, weight=0, minsize=0)
            self._main_column.grid_rowconfigure(4, weight=0, minsize=0)
            self._library_view.grid(row=1, column=0, rowspan=4, sticky="nsew", padx=0, pady=(6, 8))
            self._counter_label.grid_remove()
        else:
            self._library_view.grid_remove()
            self._profile_bar.grid(row=2, column=0, sticky="ew", padx=0, pady=(0, 12))
            if total == 0:
                self._reconvert_banner.grid_remove()
                self._queue_container.grid_remove()
                self._main_column.grid_rowconfigure(3, weight=0, minsize=0)
                self._main_column.grid_rowconfigure(4, weight=0, minsize=0)
                self._main_column.grid_rowconfigure(1, weight=1)
                self._drop_zone.set_compact(False)
                self._drop_zone.grid(row=1, column=0, sticky="nsew", padx=0, pady=(14, 12))
                self._counter_label.grid_remove()
            else:
                self._main_column.grid_rowconfigure(1, weight=0)
                self._main_column.grid_rowconfigure(3, weight=0, minsize=0)
                self._main_column.grid_rowconfigure(4, weight=1, minsize=180)
                self._drop_zone.set_compact(True)
                self._drop_zone.grid(row=1, column=0, sticky="ew", padx=0, pady=(14, 10))
                if mismatched:
                    active_prof = self._active_profile()
                    prof_label = self._profile_id_to_label.get(active_prof, t("profile_mild", self._lang))
                    if len(mismatched) == 1 and total == 1:
                        banner_txt = t("reconvert_banner_one", self._lang, profile=prof_label)
                        btn_txt = t("btn_reconvert_one", self._lang)
                    else:
                        banner_txt = t("reconvert_banner_many", self._lang, profile=prof_label, count=len(mismatched))
                        btn_txt = t("btn_reconvert_many", self._lang, count=len(mismatched))
                    self._reconvert_banner_label.configure(text=banner_txt)
                    self._reconvert_all_btn.configure(text=btn_txt)
                    self._reconvert_banner.grid(row=3, column=0, sticky="ew", padx=0, pady=(0, 8))
                else:
                    self._reconvert_banner.grid_remove()
                self._queue_container.grid(row=4, column=0, sticky="nsew", padx=0, pady=(0, 8))
                self._counter_label.configure(text=t("counter_text", self._lang, done=done, total=total))
                self._counter_label.grid(row=0, column=1)
                self.after(20, self._sync_queue_scrollbar)

        if finished > 0:
            self._clear_done_btn.grid(row=0, column=3, sticky="e", padx=(12, 0))
        else:
            self._clear_done_btn.grid_remove()

        self._update_view_tabs()
        self._update_kindle_strip_buttons()

    def _update_view_tabs(self) -> None:
        p = self._palette
        lang = self._lang
        q_count = len(self._items)
        conv_text = t("tab_convert_count", lang, count=q_count) if q_count > 0 else t("tab_convert", lang)
        if self._library_scanned_once:
            lib_text = t("tab_kindle_lib_count", lang, count=len(self._library_books))
        else:
            lib_text = t("tab_kindle_lib", lang)

        is_lib = self._active_view == "library" and self._kindle_device is not None
        self._tab_convert_btn.configure(
            text=conv_text,
            fg_color=p.seg_unselected if is_lib else p.seg_selected,
            hover_color=p.seg_unselected_hover if is_lib else p.seg_selected_hover,
            text_color=p.seg_text if is_lib else p.seg_selected_text,
        )
        self._tab_library_btn.configure(
            text=lib_text,
            fg_color=p.seg_selected if is_lib else p.seg_unselected,
            hover_color=p.seg_selected_hover if is_lib else p.seg_unselected_hover,
            text_color=p.seg_selected_text if is_lib else p.seg_text,
        )

        if self._kindle_device is not None and self._library_books:
            summary = t(
                "lib_summary",
                lang,
                books=format_books_count_ru(len(self._library_books), lang),
                authors=format_authors_count_ru(count_unique_authors(self._library_books), lang),
            )
            self._lib_summary_label.configure(text=summary)
        elif self._kindle_device is not None and self._lib_scan_in_flight and not self._library_scanned_once:
            self._lib_summary_label.configure(text=t("lib_summary_loading", lang))
        else:
            self._lib_summary_label.configure(text="")

        if is_lib:
            self._refresh_lib_btn.grid(row=0, column=2, sticky="e", padx=(10, 0))
        else:
            self._refresh_lib_btn.grid_remove()

    def _set_active_view(self, view: str) -> None:
        if view == "library" and self._kindle_device is None:
            view = "convert"
        if self._active_view == view:
            return
        self._active_view = view
        self._refresh_empty_and_counter()
        if view == "library" and not self._library_scanned_once:
            self._library_view.set_loading()
            self._trigger_kindle_library_scan(force=False)

    def _refresh_kindle_library(self) -> None:
        if self._kindle_device is None:
            return
        self._library_scanner.invalidate()
        self._library_view.set_loading()
        self._trigger_kindle_library_scan(force=True)

    def _trigger_kindle_library_scan(self, *, force: bool = False) -> None:
        dev = self._kindle_device
        if dev is None or self._closing or self._lib_scan_in_flight:
            return
        self._lib_scan_in_flight = True
        target_subdir = self._settings.kindle_target_folder
        calibre_exe = self._calibre_path
        self._update_view_tabs()

        def _worker() -> None:
            try:
                changed, books = self._library_scanner.scan(
                    dev,
                    target_subdir=target_subdir,
                    ebook_convert_path=calibre_exe,
                    force=force,
                )
                if not self._closing:
                    self._events.put(("kindle_library_scanned", "", changed, books))
            except Exception as exc:
                logger.debug("Kindle library background scan failed: %s", exc)
            finally:
                self._lib_scan_in_flight = False

        threading.Thread(target=_worker, daemon=True, name="kindle_lib_scan").start()

    def _handle_kindle_library_scanned(self, changed: bool, books: list[KindleBookItem]) -> None:
        if self._kindle_device is None:
            return
        first_scan = not self._library_scanned_once
        self._library_scanned_once = True
        self._library_books = list(books)
        if changed or first_scan:
            self._library_view.set_books(self._library_books)
        self._update_view_tabs()

    def _on_profile_changed(self, _label: str) -> None:
        self._settings.default_profile = self._active_profile()
        save_settings(self._settings)
        self._refresh_empty_and_counter()

    # ------------------------------------------------------------------
    # Kindle Device Integration (USB + MTP)
    # ------------------------------------------------------------------

    def _on_auto_send_toggled(self) -> None:
        self._settings.auto_send_to_kindle = bool(self._auto_send_var.get())
        save_settings(self._settings)

    def _poll_kindle_device(self, force_immediate: bool = False) -> None:
        if self._closing:
            return
        if self._kindle_poll_after_id is not None and force_immediate:
            try:
                self.after_cancel(self._kindle_poll_after_id)
            except Exception:
                pass
            self._kindle_poll_after_id = None

        if not self._kindle_probe_in_flight:
            self._kindle_probe_in_flight = True
            target_subdir = self._settings.kindle_target_folder
            calibre_exe = self._calibre_path

            def _probe() -> None:
                try:
                    dev = detect_kindle(
                        target_subdir=target_subdir,
                        allow_mtp_probe=True,
                        ebook_convert_path=calibre_exe,
                    )
                    if not self._closing:
                        self._events.put(("kindle_detected", "", dev))
                except Exception:
                    pass
                finally:
                    self._kindle_probe_in_flight = False

            threading.Thread(target=_probe, daemon=True, name="kindle_probe").start()

        if not self._closing:
            self._kindle_poll_after_id = self.after(2500, self._poll_kindle_device)

    def _apply_kindle_device_state(self, dev: KindleDeviceInfo | None) -> None:
        prev_dev = self._kindle_device
        self._kindle_device = dev
        connected = dev is not None
        p = self._palette

        if dev is None:
            self._kindle_status_label.configure(
                text=t("kindle_disconnected", self._lang),
                text_color=p.muted,
            )
            self._auto_send_chk.grid_remove()
            self._send_all_kindle_btn.grid_remove()
            self._eject_kindle_btn.grid_remove()
            self._view_bar.grid_remove()
            self._library_scanner.invalidate()
            self._library_books = []
            self._library_scanned_once = False
            self._library_view.clear_books()
            if self._active_view == "library":
                self._active_view = "convert"
                self._refresh_empty_and_counter()
        else:
            if dev.mode == "usb" and dev.free_bytes is not None:
                drive = dev.drive_root.drive.rstrip("\\") if dev.drive_root else "Kindle"
                status_txt = t(
                    "kindle_connected_short",
                    self._lang,
                    drive=drive,
                    free=format_gb_size(dev.free_bytes),
                )
            else:
                status_txt = t("kindle_connected_mtp_short", self._lang)
            self._kindle_status_label.configure(text=status_txt, text_color=p.text)
            self._auto_send_chk.grid(row=0, column=1, sticky="w", padx=(14, 0))
            self._eject_kindle_btn.grid(row=0, column=3, sticky="w", padx=(8, 0))
            self._view_bar.grid(row=0, column=0, sticky="ew", padx=0, pady=(16, 4))
            if prev_dev is None or prev_dev.drive_root != dev.drive_root or prev_dev.mode != dev.mode:
                self._library_scanner.invalidate()
                self._library_scanned_once = False
            self._trigger_kindle_library_scan(force=False)

        for card in self._cards.values():
            card.set_kindle_connected(connected)

        self._refresh_items_existing_on_kindle()
        self._update_view_tabs()
        self._update_kindle_strip_buttons()

    def _refresh_items_existing_on_kindle(self) -> None:
        """Fast USB check to mark finished books that already exist on Kindle."""
        dev = self._kindle_device
        target_subdir = self._settings.kindle_target_folder
        for item_id, st in self._items.items():
            if st.status != "done" or st.output_path is None:
                continue
            if dev is None:
                changed = st.already_on_kindle
                st.already_on_kindle = False
            elif dev.mode == "usb" and not st.sent_to_kindle:
                exists = (
                    find_existing_book_on_kindle(
                        st.output_path,
                        device=dev,
                        target_subdir=target_subdir,
                        ebook_convert_path=self._calibre_path,
                        book_title=st.title,
                        book_author=st.author,
                    )
                    is not None
                )
                changed = st.already_on_kindle != exists
                st.already_on_kindle = exists
            else:
                changed = False
            if changed and item_id in self._cards:
                self._cards[item_id].refresh_state()

    def _update_kindle_strip_buttons(self) -> None:
        if self._kindle_device is None:
            self._send_all_kindle_btn.grid_remove()
            return
        unsent = sum(
            1
            for st in self._items.values()
            if st.status == "done" and st.output_path is not None and not st.sent_to_kindle and not st.sending_to_kindle
        )
        if unsent > 0:
            self._send_all_kindle_btn.configure(text=t("btn_send_all_kindle", self._lang, count=unsent))
            self._send_all_kindle_btn.grid(row=0, column=2, sticky="w", padx=(12, 0))
        else:
            self._send_all_kindle_btn.grid_remove()

    def _start_send_to_kindle(
        self,
        item_id: str,
        *,
        silent_if_missing: bool = False,
        overwrite_existing: KindleExistingBook | None = None,
        skip_dup_check: bool = False,
    ) -> None:
        state = self._items.get(item_id)
        card = self._cards.get(item_id)
        if state is None or card is None or state.output_path is None:
            return
        if state.sending_to_kindle and not skip_dup_check:
            return
        dev = self._kindle_device
        if dev is None:
            if not silent_if_missing:
                self.show_toast(t("err_kindle_not_connected", self._lang), kind="warning")
            return

        state.sending_to_kindle = True
        card.refresh_state()
        self._update_kindle_strip_buttons()

        target_subdir = self._settings.kindle_target_folder
        calibre_exe = self._calibre_path
        azw3_path = state.output_path
        book_title = state.title
        book_author = state.author

        def _worker() -> None:
            try:
                if not skip_dup_check:
                    existing = find_existing_book_on_kindle(
                        azw3_path,
                        device=dev,
                        target_subdir=target_subdir,
                        ebook_convert_path=calibre_exe,
                        book_title=book_title,
                        book_author=book_author,
                    )
                    if existing is not None:
                        self._events.put(("kindle_dup_prompt", item_id, existing, dev))
                        return

                dest = send_to_kindle(
                    azw3_path,
                    device=dev,
                    target_subdir=target_subdir,
                    ebook_convert_path=calibre_exe,
                    overwrite_existing=overwrite_existing,
                )
                dest_name = dest.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
                self._events.put(("kindle_sent", item_id, False, dest_name))
            except ConversionError as exc:
                self._events.put(("kindle_send_error", item_id, exc.user_message))
            except Exception:
                logger.exception("Unexpected error sending %s to Kindle", azw3_path)
                self._events.put(("kindle_send_error", item_id, t("err_kindle_busy", self._lang)))

        self._executor.submit(_worker)

    def _start_send_to_kindle_email(
        self,
        item_id: str,
        *,
        silent_if_unconfigured: bool = False,
    ) -> None:
        state = self._items.get(item_id)
        card = self._cards.get(item_id)
        if state is None or card is None:
            return
        if state.sending_by_email:
            return
        target_path = state.epub_path
        if target_path is None or not target_path.is_file():
            if not silent_if_unconfigured:
                self.show_toast(
                    t("toast_email_error", self._lang, error="EPUB-файл для отправки не найден."),
                    kind="warning",
                )
            return

        state.sending_by_email = True
        card.refresh_state()

        def _worker() -> None:
            try:
                res = send_file_to_kindle_email(target_path)
                self._events.put(("email_sent", item_id, res.recipient))
            except KindleEmailError as exc:
                self._events.put(("email_send_error", item_id, exc.user_message))
            except Exception as exc:
                logger.exception("Unexpected error emailing %s to Kindle", target_path)
                self._events.put(("email_send_error", item_id, str(exc)))

        self._executor.submit(_worker)

    def _enqueue_duplicate_prompt(
        self,
        item_id: str,
        existing: KindleExistingBook,
        dev: KindleDeviceInfo,
    ) -> None:
        self._pending_dup_prompts.append((item_id, existing, dev))
        if not self._dup_dialog_open:
            self._process_next_duplicate_prompt()

    def _process_next_duplicate_prompt(self) -> None:
        if self._closing or not self._pending_dup_prompts:
            self._dup_dialog_open = False
            return
        self._dup_dialog_open = True
        item_id, existing, _dev = self._pending_dup_prompts.pop(0)
        state = self._items.get(item_id)
        card = self._cards.get(item_id)
        if state is None or card is None or state.output_path is None:
            self._process_next_duplicate_prompt()
            return

        dlg = KindleDuplicateDialog(
            self,
            self._palette,
            self._lang,
            duplicates=[(existing.matched_name, existing.location_display)],
            batch_mode=False,
        )
        self.wait_window(dlg)

        if dlg.choice == "replace":
            self._start_send_to_kindle(
                item_id,
                overwrite_existing=existing,
                skip_dup_check=True,
            )
        else:
            state.sending_to_kindle = False
            state.already_on_kindle = True
            card.refresh_state()
            self._update_kindle_strip_buttons()
            self.show_toast(
                t("toast_kindle_skipped", self._lang, name=existing.matched_name),
                kind="info",
            )

        self._dup_dialog_open = False
        if self._pending_dup_prompts and not self._closing:
            self.after(30, self._process_next_duplicate_prompt)

    def _send_all_done_to_kindle(self) -> None:
        dev = self._kindle_device
        if dev is None:
            self.show_toast(t("err_kindle_not_connected", self._lang), kind="warning")
            return

        targets = [
            st
            for st in self._items.values()
            if st.status == "done" and st.output_path is not None and not st.sent_to_kindle and not st.sending_to_kindle
        ]
        if not targets:
            return

        for st in targets:
            st.sending_to_kindle = True
            if st.item_id in self._cards:
                self._cards[st.item_id].refresh_state()
        self._update_kindle_strip_buttons()

        target_subdir = self._settings.kindle_target_folder
        calibre_exe = self._calibre_path
        payload = [
            (st.item_id, st.output_path, st.title, st.author)
            for st in targets
            if st.output_path is not None
        ]

        def _precheck_worker() -> None:
            checked: list[tuple[str, Path, KindleExistingBook | None]] = []
            for iid, path, b_title, b_author in payload:
                existing = find_existing_book_on_kindle(
                    path,
                    device=dev,
                    target_subdir=target_subdir,
                    ebook_convert_path=calibre_exe,
                    book_title=b_title,
                    book_author=b_author,
                )
                checked.append((iid, path, existing))
            self._events.put(("kindle_batch_checked", "", dev, checked))

        self._executor.submit(_precheck_worker)

    def _handle_batch_checked(
        self,
        dev: KindleDeviceInfo,
        checked: list[tuple[str, Path, KindleExistingBook | None]],
    ) -> None:
        dups = [(iid, path, ex) for iid, path, ex in checked if ex is not None]
        to_send: list[tuple[str, Path, KindleExistingBook | None]] = checked

        if dups:
            is_single_total = len(checked) == 1
            dlg_dups = [(ex.matched_name, ex.location_display) for _, _, ex in dups if ex is not None]
            dlg = KindleDuplicateDialog(
                self,
                self._palette,
                self._lang,
                duplicates=dlg_dups,
                batch_mode=not is_single_total,
            )
            self.wait_window(dlg)
            choice = dlg.choice

            if choice in ("cancel", "skip"):
                for iid, _path, ex in checked:
                    st = self._items.get(iid)
                    if st is not None:
                        st.sending_to_kindle = False
                        if ex is not None:
                            st.already_on_kindle = True
                        if iid in self._cards:
                            self._cards[iid].refresh_state()
                self._update_kindle_strip_buttons()
                return

            if choice == "skip_existing":
                for iid, _path, ex in dups:
                    st = self._items.get(iid)
                    if st is not None:
                        st.sending_to_kindle = False
                        if ex is not None:
                            st.already_on_kindle = True
                        if iid in self._cards:
                            self._cards[iid].refresh_state()
                to_send = [(iid, path, ex) for iid, path, ex in checked if ex is None]
                self._update_kindle_strip_buttons()
                if not to_send:
                    return

        target_subdir = self._settings.kindle_target_folder
        calibre_exe = self._calibre_path

        def _batch_worker() -> None:
            sent_count = 0
            for iid, path, existing in to_send:
                try:
                    dest = send_to_kindle(
                        path,
                        device=dev,
                        target_subdir=target_subdir,
                        ebook_convert_path=calibre_exe,
                        overwrite_existing=existing,
                    )
                    sent_count += 1
                    dest_name = dest.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
                    self._events.put(("kindle_sent", iid, True, dest_name))
                except ConversionError as exc:
                    self._events.put(("kindle_send_error", iid, exc.user_message))
                    break
                except Exception:
                    self._events.put(("kindle_send_error", iid, t("err_kindle_busy", self._lang)))
                    break
            self._events.put(("kindle_batch_done", "", sent_count))

        self._executor.submit(_batch_worker)

    def _eject_kindle(self) -> None:
        dev = self._kindle_device
        if dev is None:
            return
        calibre_exe = self._calibre_path

        def _eject_worker() -> None:
            try:
                eject_kindle(dev, ebook_convert_path=calibre_exe)
                self._events.put(("kindle_ejected", "", True, ""))
            except ConversionError as exc:
                self._events.put(("kindle_ejected", "", False, exc.user_message))
            except Exception:
                self._events.put(("kindle_ejected", "", False, t("err_kindle_eject_busy", self._lang)))

        self._executor.submit(_eject_worker)

    # ------------------------------------------------------------------
    # Actions & Dialogs
    # ------------------------------------------------------------------

    def _show_in_folder(self, path: Path) -> None:
        if not reveal_in_explorer(path):
            self.show_toast(t("err_file_not_found", self._lang, name=path.name), kind="warning")

    def _open_output_file(self, path: Path) -> None:
        if not path.is_file():
            self.show_toast(t("err_file_not_found", self._lang, name=path.name), kind="warning")
            return
        if launch_ebook_preview(path, ebook_convert_path=self._calibre_path, use_temp_copy=True):
            self.show_toast(t("toast_preview_opening", self._lang), kind="info", duration_ms=2000)
            return
        reveal_in_explorer(path)

    def show_toast(self, message: str, kind: str = "info", duration_ms: int = 3000) -> None:
        p = self._palette
        if kind == "success":
            bg, fg = p.success_bg, p.success_fg
        elif kind == "warning":
            bg, fg = p.warning_bg, p.warning_fg
        else:
            bg, fg = p.toast_bg, p.toast_fg

        self._toast_frame.configure(fg_color=bg)
        self._toast_label.configure(text=message, text_color=fg)
        self._toast_frame.place(relx=0.5, rely=1.0, y=-64, anchor="s")
        self._toast_frame.lift()

        if self._toast_after_id is not None:
            self.after_cancel(self._toast_after_id)
        self._toast_after_id = self.after(duration_ms, self._toast_frame.place_forget)

    def _open_profile_help(self) -> None:
        ProfileHelpDialog(self, self._palette, self._lang, active_profile=self._active_profile())

    def _on_calibre_ready(self, found: Path, *, installed: bool) -> None:
        self._calibre_path = found
        self._calibre_dialog = None
        toast_key = "toast_calibre_installed" if installed else "toast_calibre_found"
        self.show_toast(t(toast_key, self._lang), kind="success")
        if self._pending_files_after_calibre:
            pending = list(self._pending_files_after_calibre)
            self._pending_files_after_calibre.clear()
            self.after(50, lambda files=pending: self.enqueue_files(files))

    def _show_calibre_missing_dialog(self) -> None:
        if self._calibre_dialog is not None:
            try:
                if self._calibre_dialog.winfo_exists():
                    self._calibre_dialog.lift()
                    self._calibre_dialog.focus_force()
                    return
            except Exception:
                self._calibre_dialog = None

        def _recheck() -> Path | None:
            found = find_ebook_convert()
            if found is not None:
                self._on_calibre_ready(found, installed=False)
            return found

        def _installed(found: Path) -> None:
            self._on_calibre_ready(found, installed=True)

        self._calibre_dialog = CalibreMissingDialog(
            self,
            self._palette,
            self._lang,
            on_recheck=_recheck,
            on_installed=_installed,
        )

    def _open_settings(self) -> None:
        SettingsDialog(
            self,
            settings=self._settings,
            palette=self._palette,
            on_apply=self._apply_new_settings,
            on_update_found=self._set_available_update,
            has_active_conversions=self._has_active_conversions,
            on_restart_ready=self.shutdown,
        )

    def _has_active_conversions(self) -> bool:
        return any(st.status in ("waiting", "converting") for st in self._items.values())

    def _start_background_update_check(self) -> None:
        if self._closing:
            return

        def _worker() -> None:
            info = check_for_update()
            if info is not None and not self._closing:
                self._events.put(("update_available", "", info))

        threading.Thread(target=_worker, daemon=True, name="ota_check").start()

    def _set_available_update(self, info: UpdateInfo | None, *, auto_popup: bool = False) -> None:
        self._available_update = info
        if info is not None:
            self._update_btn.configure(text=t("btn_update_available", self._lang, version=info.version))
            self._update_btn.grid(row=0, column=0, sticky="e", padx=(0, 8))
            if auto_popup and self._auto_prompted_update_version != info.version:
                self._maybe_auto_open_update_dialog(info.version)
        else:
            self._update_btn.grid_remove()

    def _has_open_modal_toplevel(self) -> bool:
        for child in self.winfo_children():
            if isinstance(child, tk.Toplevel):
                try:
                    if child.winfo_exists():
                        return True
                except Exception:
                    continue
        return False

    def _maybe_auto_open_update_dialog(self, expected_version: str) -> None:
        if self._closing or self._available_update is None:
            return
        if self._available_update.version != expected_version:
            return
        if self._auto_prompted_update_version == expected_version:
            return
        if self._has_open_modal_toplevel():
            self.after(1500, lambda v=expected_version: self._maybe_auto_open_update_dialog(v))
            return
        self._auto_prompted_update_version = expected_version
        self._open_update_dialog()

    def _open_update_dialog(self) -> None:
        if self._available_update is None:
            return
        if self._update_dialog is not None:
            try:
                if self._update_dialog.winfo_exists():
                    self._update_dialog.lift()
                    self._update_dialog.focus_force()
                    return
            except Exception:
                self._update_dialog = None
        self._update_dialog = UpdateDialog(
            self,
            self._palette,
            self._lang,
            update_info=self._available_update,
            has_active_conversions=self._has_active_conversions,
            on_restart_ready=self.shutdown,
        )

    def _apply_new_settings(self, updated: AppSettings) -> None:
        self._settings = updated
        save_settings(updated)
        self._profile_var.set(
            self._profile_id_to_label.get(updated.default_profile, t("profile_mild", self._lang))
        )
        self._auto_send_var.set(updated.auto_send_to_kindle)
        self._refresh_items_existing_on_kindle()
        self._poll_kindle_device(force_immediate=True)
        self.show_toast(t("toast_settings_saved", self._lang), kind="success")

    # ------------------------------------------------------------------
    # Clean Shutdown
    # ------------------------------------------------------------------

    def _on_close_requested(self) -> None:
        active = sum(1 for st in self._items.values() if st.status in ("waiting", "converting"))
        if active > 0:
            dlg = ConfirmCloseDialog(self, self._palette, self._lang, active)
            self.wait_window(dlg)
            if not dlg.confirmed:
                return
        self.shutdown()

    def shutdown(self) -> None:
        """Persist window geometry & maximized state, cancel workers, and exit cleanly."""
        self._closing = True
        self._cancel_event.set()
        if self._kindle_poll_after_id is not None:
            try:
                self.after_cancel(self._kindle_poll_after_id)
            except Exception:
                pass
        try:
            is_zoomed = self.state() == "zoomed"
            self._settings.window_maximized = is_zoomed
            if not is_zoomed and self.state() == "normal":
                self._last_normal_geometry = self.geometry()
            self._settings.window_geometry = self._last_normal_geometry
            save_settings(self._settings)
        except Exception:
            pass
        try:
            self._executor.shutdown(wait=False, cancel_futures=True)
        except Exception:
            pass
        self.destroy()
