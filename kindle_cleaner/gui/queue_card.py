"""Queue item card widget with primary Kindle/folder action, overflow menu, and hover feedback."""

from __future__ import annotations

import tkinter as tk
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import customtkinter as ctk

from kindle_cleaner.gui.theme import (
    ThemePalette,
    font_body_bold,
    font_small,
    font_tiny,
    font_tiny_bold,
    resolve_ui_font_family,
)
from kindle_cleaner.i18n import t
from kindle_cleaner.paths import ellipsize_middle_or_end, format_file_size, get_format_label
from kindle_cleaner.rules import PROFILE_IDS


@dataclass
class QueueItemState:
    item_id: str
    source_path: Path
    status: str = "waiting"  # "waiting" | "converting" | "done" | "error"
    profile: str = "mild"
    output_path: Path | None = None
    epub_path: Path | None = None
    uncleaned_path: Path | None = None
    error_message: str = ""
    warnings: list[str] | None = None
    title: str = ""
    author: str = ""
    custom_title: str | None = None
    custom_author: str | None = None
    rename_output: bool = True
    had_source_cover: bool = False
    pending_meta_update: bool = False
    sent_to_kindle: bool = False
    sending_to_kindle: bool = False
    already_on_kindle: bool = False
    sending_by_email: bool = False
    sent_by_email: bool = False


class QueueCard(ctk.CTkFrame):
    """Single book conversion card with clean 2-row layout, hover highlight, and overflow menu."""

    def __init__(
        self,
        master: ctk.CTkBaseClass,
        state: QueueItemState,
        palette: ThemePalette,
        lang: str,
        on_select: Callable[[str], None],
        on_remove: Callable[[str], None],
        on_show_in_folder: Callable[[Path], None],
        on_open_file: Callable[[Path], None],
        on_edit_meta: Callable[[str], None],
        on_send_to_kindle: Callable[[str], None],
        kindle_connected: bool = False,
        on_reconvert: Callable[[str, str | None], None] | None = None,
        on_send_to_kindle_email: Callable[[str], None] | None = None,
    ) -> None:
        super().__init__(
            master,
            fg_color=palette.card,
            border_color=palette.border,
            border_width=1,
            corner_radius=10,
        )
        self.state = state
        self._palette = palette
        self._lang = lang
        self._selected = False
        self._hovered = False
        self._kindle_connected = kindle_connected
        self._on_select = on_select
        self._on_remove = on_remove
        self._on_show_in_folder = on_show_in_folder
        self._on_open_file = on_open_file
        self._on_edit_meta = on_edit_meta
        self._on_send_to_kindle = on_send_to_kindle
        self._on_reconvert = on_reconvert
        self._on_send_to_kindle_email = on_send_to_kindle_email

        self.grid_columnconfigure(1, weight=1)

        # Column 0: restrained format tag
        fmt_label = get_format_label(state.source_path)
        self._badge = ctk.CTkLabel(
            self,
            text=fmt_label,
            font=font_tiny_bold(),
            fg_color=palette.badge_bg,
            text_color=palette.badge_fg,
            corner_radius=6,
            width=48,
            height=30,
        )
        self._badge.grid(row=0, column=0, rowspan=2, padx=(12, 10), pady=12, sticky="nw")

        # Row 0, Col 1: book title
        self._name_label = ctk.CTkLabel(
            self,
            text="",
            font=font_body_bold(),
            text_color=palette.text,
            anchor="w",
        )
        self._name_label.grid(row=0, column=1, padx=(0, 12), pady=(10, 2), sticky="ew")

        # Row 0, Col 2: restrained typographic status text
        self._status_label = ctk.CTkLabel(
            self,
            text="",
            font=font_tiny_bold(),
            fg_color="transparent",
            anchor="e",
        )
        self._status_label.grid(row=0, column=2, padx=(8, 12), pady=(10, 2), sticky="e")

        # Row 1, Col 1: author · size · Kindle status
        self._meta_label = ctk.CTkLabel(
            self,
            text="",
            font=font_tiny(),
            text_color=palette.muted,
            anchor="w",
        )
        self._meta_label.grid(row=1, column=1, padx=(0, 12), pady=(0, 10), sticky="ew")

        # Row 1, Col 2: streamlined action row (max 3 buttons; explicit size avoids 200px CTkFrame default)
        self._actions_frame = ctk.CTkFrame(self, fg_color="transparent", width=1, height=28)
        self._actions_frame.grid(row=1, column=2, padx=(8, 12), pady=(0, 10), sticky="e")

        self._kindle_btn = ctk.CTkButton(
            self._actions_frame,
            text=t("btn_send_to_kindle", lang),
            font=font_tiny_bold(),
            height=28,
            width=96,
            corner_radius=6,
            fg_color=palette.accent,
            hover_color=palette.accent_hover,
            text_color=palette.accent_text,
            text_color_disabled=palette.disabled_fg,
            command=lambda: self._on_send_to_kindle(self.state.item_id),
        )

        self._folder_btn = ctk.CTkButton(
            self._actions_frame,
            text=t("btn_show_in_folder", lang),
            font=font_tiny(),
            height=28,
            width=122,
            corner_radius=6,
            fg_color=palette.card,
            hover_color=palette.accent_soft,
            text_color=palette.text,
            border_color=palette.border,
            border_width=1,
            command=self._handle_show_in_folder,
        )

        self._preview_btn = ctk.CTkButton(
            self._actions_frame,
            text=t("btn_preview", lang),
            font=font_tiny(),
            height=28,
            width=78,
            corner_radius=6,
            fg_color=palette.card,
            hover_color=palette.accent_soft,
            text_color=palette.text,
            border_color=palette.border,
            border_width=1,
            command=self._handle_open_file,
        )

        self._more_btn = ctk.CTkButton(
            self._actions_frame,
            text=t("btn_more", lang),
            font=font_tiny(),
            width=58,
            height=28,
            corner_radius=6,
            fg_color=palette.card,
            hover_color=palette.accent_soft,
            text_color=palette.text,
            border_color=palette.border,
            border_width=1,
            command=self._open_more_menu,
        )

        self._edit_meta_btn = ctk.CTkButton(
            self._actions_frame,
            text=t("btn_edit_meta", lang),
            font=font_tiny(),
            height=28,
            width=128,
            corner_radius=6,
            fg_color=palette.card,
            hover_color=palette.accent_soft,
            text_color=palette.text,
            border_color=palette.border,
            border_width=1,
            command=lambda: self._on_edit_meta(self.state.item_id),
        )

        self._remove_btn = ctk.CTkButton(
            self._actions_frame,
            text=t("btn_remove_short", lang),
            font=font_tiny(),
            width=60,
            height=28,
            corner_radius=6,
            fg_color="transparent",
            hover_color=palette.error_bg,
            text_color=palette.muted,
            command=lambda: self._on_remove(self.state.item_id),
        )

        self._retry_btn = ctk.CTkButton(
            self._actions_frame,
            text=t("btn_retry", lang),
            font=font_tiny(),
            width=84,
            height=28,
            corner_radius=6,
            fg_color=palette.accent_soft,
            hover_color=palette.border,
            text_color=palette.text,
            command=lambda: self._on_reconvert(self.state.item_id, None) if self._on_reconvert else None,
        )

        # Slim indeterminate progress bar during conversion
        self._progress = ctk.CTkProgressBar(
            self,
            mode="indeterminate",
            height=3,
            corner_radius=2,
            progress_color=palette.accent,
            fg_color=palette.border,
        )

        # Error banner (Row 3)
        self._error_box = ctk.CTkFrame(
            self,
            fg_color=palette.error_bg,
            corner_radius=8,
        )
        self._error_label = ctk.CTkLabel(
            self._error_box,
            text="",
            font=font_small(),
            text_color=palette.error_fg,
            justify="left",
            anchor="w",
            wraplength=560,
        )
        self._error_label.pack(fill="x", padx=10, pady=7)

        for w in (self, self._badge, self._name_label, self._meta_label, self._status_label):
            w.bind("<Button-1>", lambda _e: self._on_select(self.state.item_id))
            w.bind("<Double-Button-1>", lambda _e: self._on_edit_meta(self.state.item_id))

        self.bind("<Enter>", self._on_enter, add=True)
        self.bind("<Leave>", self._on_leave, add=True)

        self.refresh_state()

    def _is_descendant(self, widget: tk.Misc | None) -> bool:
        cur = widget
        while cur is not None:
            if cur is self:
                return True
            cur = getattr(cur, "master", None)
        return False

    def _on_enter(self, _event: tk.Event) -> None:
        if not self._hovered:
            self._hovered = True
            self._update_card_border()

    def _on_leave(self, _event: tk.Event) -> None:
        try:
            px = self.winfo_pointerx()
            py = self.winfo_pointery()
            target = self.winfo_containing(px, py)
            if self._is_descendant(target):
                return
        except Exception:
            pass
        if self._hovered:
            self._hovered = False
            self._update_card_border()

    def _handle_show_in_folder(self) -> None:
        if self.state.output_path is not None:
            self._on_show_in_folder(self.state.output_path)

    def _handle_open_file(self) -> None:
        if self.state.output_path is not None:
            self._on_open_file(self.state.output_path)

    def _open_more_menu(self) -> None:
        p = self._palette
        lang = self._lang
        menu = tk.Menu(
            self,
            tearoff=False,
            bg=p.card,
            fg=p.text,
            activebackground=p.accent_soft,
            activeforeground=p.text,
            font=(resolve_ui_font_family(), 10),
            bd=1,
            relief="solid",
        )
        menu.add_command(
            label=t("menu_edit_meta", lang),
            command=lambda: self._on_edit_meta(self.state.item_id),
        )
        if self._on_reconvert is not None:
            reconvert_sub = tk.Menu(
                menu,
                tearoff=False,
                bg=p.card,
                fg=p.text,
                activebackground=p.accent_soft,
                activeforeground=p.text,
                font=(resolve_ui_font_family(), 10),
                bd=1,
                relief="solid",
            )
            for pid in PROFILE_IDS:
                lbl = t(f"profile_{pid}", lang)
                if pid == self.state.profile:
                    lbl = t("menu_profile_current", lang, label=lbl)
                reconvert_sub.add_command(
                    label=lbl,
                    command=lambda chosen_pid=pid: self._on_reconvert(self.state.item_id, chosen_pid),
                )
            menu.add_cascade(
                label=t("menu_reconvert_profile", lang),
                menu=reconvert_sub,
            )
        if self.state.output_path is not None:
            if (
                self._on_send_to_kindle_email is not None
                and self.state.status == "done"
                and self.state.epub_path is not None
                and self.state.epub_path.is_file()
            ):
                if self.state.sending_by_email:
                    menu.add_command(
                        label=t("menu_sending_kindle_email", lang),
                        state="disabled",
                    )
                else:
                    menu.add_command(
                        label=t("menu_send_kindle_email", lang),
                        command=lambda: self._on_send_to_kindle_email(self.state.item_id),
                    )
            menu.add_command(
                label=t("menu_show_in_folder", lang),
                command=self._handle_show_in_folder,
            )
            if self.state.uncleaned_path is not None and self.state.uncleaned_path.is_file():
                uncleaned_p = self.state.uncleaned_path
                menu.add_command(
                    label=t("menu_preview_uncleaned", lang),
                    command=lambda p_raw=uncleaned_p: self._on_open_file(p_raw),
                )
        menu.add_separator()
        menu.add_command(
            label=t("menu_remove_item", lang),
            command=lambda: self._on_remove(self.state.item_id),
        )

        try:
            x = self._more_btn.winfo_rootx()
            y = self._more_btn.winfo_rooty() + self._more_btn.winfo_height() + 2
            menu.tk_popup(x, y)
        finally:
            menu.grab_release()

    def set_selected(self, selected: bool) -> None:
        self._selected = selected
        self._update_card_border()

    def set_kindle_connected(self, connected: bool) -> None:
        if self._kindle_connected != connected:
            self._kindle_connected = connected
            self.refresh_state()

    def _update_card_border(self) -> None:
        if self._selected:
            self.configure(
                fg_color=self._palette.card_selected,
                border_color=self._palette.border_strong,
                border_width=1.5,
            )
        elif self._hovered:
            self.configure(
                fg_color=self._palette.card_hover,
                border_color=self._palette.border_strong,
                border_width=1,
            )
        else:
            self.configure(
                fg_color=self._palette.card,
                border_color=self._palette.border,
                border_width=1,
            )

    def refresh_state(self) -> None:
        """Update title/author, status text, progress bar, action hierarchy, and error banner."""
        status = self.state.status
        p = self._palette

        raw_title = self.state.title.strip() or self.state.source_path.stem
        self._name_label.configure(text=ellipsize_middle_or_end(raw_title, 54))

        if status == "waiting":
            self._status_label.configure(text=t("status_waiting", self._lang), text_color=p.muted)
        elif status == "converting":
            self._status_label.configure(text=t("status_converting", self._lang), text_color=p.converting_fg)
        elif status == "done":
            self._status_label.configure(text=t("status_done", self._lang), text_color=p.success_fg)
        elif status == "error":
            self._status_label.configure(text=t("status_error", self._lang), text_color=p.error_fg)

        # Progress bar visibility
        if status == "converting":
            self._progress.grid(row=2, column=1, columnspan=2, padx=(0, 12), pady=(0, 10), sticky="ew")
            self._progress.start()
        else:
            self._progress.stop()
            self._progress.grid_forget()

        # Action buttons
        for btn in (
            self._kindle_btn,
            self._preview_btn,
            self._folder_btn,
            self._more_btn,
            self._edit_meta_btn,
            self._retry_btn,
            self._remove_btn,
        ):
            btn.pack_forget()

        has_actions = False
        if status == "waiting":
            self._edit_meta_btn.pack(side="left", padx=(0, 6))
            self._remove_btn.pack(side="left")
            has_actions = True
        elif status == "done" and self.state.output_path is not None:
            show_kindle_primary = self.state.sending_to_kindle or self._kindle_connected
            if show_kindle_primary:
                if self.state.sending_to_kindle:
                    self._kindle_btn.configure(
                        text=t("btn_sending_to_kindle", self._lang),
                        width=96,
                        state="disabled",
                        fg_color=p.disabled_bg,
                        hover_color=p.disabled_bg,
                        text_color=p.disabled_fg,
                    )
                elif self.state.sent_to_kindle:
                    self._kindle_btn.configure(
                        text=t("status_on_kindle", self._lang),
                        width=92,
                        state="disabled",
                        fg_color=p.disabled_bg,
                        hover_color=p.disabled_bg,
                        text_color=p.disabled_fg,
                    )
                elif self.state.already_on_kindle:
                    self._kindle_btn.configure(
                        text=t("btn_replace_on_kindle", self._lang),
                        width=142,
                        state="normal",
                        fg_color=p.accent,
                        hover_color=p.accent_hover,
                        text_color=p.accent_text,
                    )
                else:
                    self._kindle_btn.configure(
                        text=t("btn_send_to_kindle", self._lang),
                        width=96,
                        state="normal",
                        fg_color=p.accent,
                        hover_color=p.accent_hover,
                        text_color=p.accent_text,
                    )
                self._kindle_btn.pack(side="left", padx=(0, 6))

                # Secondary preview button when Kindle is connected (folder stays inside 'Ещё…')
                self._preview_btn.configure(
                    fg_color=p.card,
                    hover_color=p.accent_soft,
                    text_color=p.text,
                    border_color=p.border,
                    border_width=1,
                    font=font_tiny(),
                )
                self._preview_btn.pack(side="left", padx=(0, 6))
            else:
                # Kindle disconnected: 'Превью' is primary graphite, 'Показать в папке' is secondary
                self._preview_btn.configure(
                    fg_color=p.accent,
                    hover_color=p.accent_hover,
                    text_color=p.accent_text,
                    border_width=0,
                    font=font_tiny_bold(),
                )
                self._preview_btn.pack(side="left", padx=(0, 6))

                self._folder_btn.configure(
                    fg_color=p.card,
                    hover_color=p.accent_soft,
                    text_color=p.text,
                    border_color=p.border,
                    border_width=1,
                    font=font_tiny(),
                )
                self._folder_btn.pack(side="left", padx=(0, 6))

            self._more_btn.pack(side="left")
            has_actions = True
        elif status == "error":
            if self._on_reconvert is not None:
                self._retry_btn.pack(side="left", padx=(0, 6))
            self._remove_btn.pack(side="left")
            has_actions = True

        if has_actions:
            self._actions_frame.grid(row=1, column=2, padx=(8, 12), pady=(0, 10), sticky="e")
        else:
            self._actions_frame.grid_remove()

        # Author + size + profile + notes line
        try:
            size_text = format_file_size(self.state.source_path.stat().st_size)
        except OSError:
            size_text = "—"

        meta_parts: list[str] = []
        if self.state.author.strip():
            meta_parts.append(ellipsize_middle_or_end(self.state.author.strip(), 32))
        else:
            meta_parts.append(t("meta_unknown_author", self._lang))
        meta_parts.append(size_text)
        if status == "done" and self.state.profile:
            meta_parts.append(t(f"profile_{self.state.profile}", self._lang))
        if self.state.sent_to_kindle:
            meta_parts.append(t("status_on_kindle", self._lang))
        elif self.state.already_on_kindle:
            meta_parts.append(t("meta_already_on_kindle", self._lang))
        if self.state.source_path.suffix.lower() == ".pdf":
            meta_parts.append(t("pdf_badge_hint", self._lang))
        if status == "done" and self.state.uncleaned_path is not None:
            meta_parts.append(t("compare_badge", self._lang))
        self._meta_label.configure(text="  ·  ".join(meta_parts))

        # Error box
        if status == "error" and self.state.error_message:
            self._error_label.configure(text=self.state.error_message)
            self._error_box.grid(row=3, column=0, columnspan=3, padx=12, pady=(0, 10), sticky="ew")
        else:
            self._error_box.grid_forget()
