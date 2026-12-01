"""Library view for books stored on the connected Kindle with covers, author grouping, sorting, and search."""

from __future__ import annotations

import io
import tkinter as tk
from pathlib import Path
from typing import Callable

import customtkinter as ctk
from PIL import Image

from kindle_cleaner.gui.dialogs import ContrastSegmentedButton, SafeScrollableFrame
from kindle_cleaner.gui.theme import (
    ThemePalette,
    font_body,
    font_body_bold,
    font_heading,
    font_small,
    font_tiny,
)
from kindle_cleaner.i18n import t
from kindle_cleaner.kindle_library import (
    KindleBookItem,
    filter_books,
    format_books_count_ru,
    format_short_date_ru,
    group_books_by_author,
    sort_books,
)
from kindle_cleaner.paths import format_file_size

_PAGE_SIZE = 100


class KindleLibraryView(ctk.CTkFrame):
    """Scrollable library displaying books currently stored on the connected Kindle."""

    def __init__(
        self,
        master: ctk.CTkBaseClass,
        *,
        palette: ThemePalette,
        lang: str,
        on_show_in_folder: Callable[[Path], None],
        on_open_file: Callable[[Path], None],
    ) -> None:
        super().__init__(master, fg_color="transparent")
        self._palette = palette
        self._lang = lang
        self._on_show_in_folder = on_show_in_folder
        self._on_open_file = on_open_file

        self._all_books: list[KindleBookItem] = []
        self._ctk_images: dict[str, ctk.CTkImage] = {}
        self._loading = False
        self._visible_limit = _PAGE_SIZE
        self._search_after_id: str | None = None
        self._card_frames: list[ctk.CTkFrame] = []

        self._sort_label_to_id = {
            t("lib_sort_author", lang): "author",
            t("lib_sort_recent", lang): "recent",
            t("lib_sort_title", lang): "title",
        }
        self._sort_id_to_label = {v: k for k, v in self._sort_label_to_id.items()}
        self._sort_mode = "author"

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        # --- Top toolbar: search entry + sort switcher ---
        toolbar = ctk.CTkFrame(self, fg_color="transparent")
        toolbar.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        toolbar.grid_columnconfigure(0, weight=1)

        search_box = ctk.CTkFrame(toolbar, fg_color="transparent")
        search_box.grid(row=0, column=0, sticky="ew", padx=(0, 10))
        search_box.grid_columnconfigure(0, weight=1)

        self._search_entry = ctk.CTkEntry(
            search_box,
            placeholder_text=t("lib_search_placeholder", lang),
            font=font_small(),
            fg_color=palette.input_bg,
            border_color=palette.border,
            text_color=palette.text,
            placeholder_text_color=palette.muted,
            height=36,
            corner_radius=9,
        )
        self._search_entry.grid(row=0, column=0, sticky="ew")
        self._search_entry.bind("<KeyRelease>", self._on_search_key_release, add=True)
        self._search_entry.bind("<Escape>", lambda _e: self._clear_search(), add=True)

        self._clear_search_btn = ctk.CTkButton(
            search_box,
            text=t("btn_clear_search", lang),
            font=font_small(),
            height=32,
            width=82,
            corner_radius=8,
            fg_color=palette.card,
            hover_color=palette.card_hover,
            text_color=palette.muted,
            border_color=palette.border,
            border_width=1,
            command=self._clear_search,
        )

        self._sort_var = ctk.StringVar(value=self._sort_id_to_label["author"])
        self._sort_selector = ContrastSegmentedButton(
            toolbar,
            values=list(self._sort_label_to_id.keys()),
            variable=self._sort_var,
            command=self._on_sort_changed,
            font=font_small(),
            height=36,
            corner_radius=9,
            border_width=3,
            fg_color=palette.seg_bg,
            selected_color=palette.seg_selected,
            selected_hover_color=palette.seg_selected_hover,
            selected_text_color=palette.seg_selected_text,
            unselected_color=palette.seg_unselected,
            unselected_hover_color=palette.seg_unselected_hover,
            text_color=palette.seg_text,
        )
        self._sort_selector.grid(row=0, column=1, sticky="e")

        # --- Scrollable library surface ---
        self._list_container = ctk.CTkFrame(
            self,
            fg_color=palette.surface,
            border_color=palette.border,
            border_width=1,
            corner_radius=12,
        )
        self._list_container.grid(row=1, column=0, sticky="nsew")
        self._list_container.grid_columnconfigure(0, weight=1)
        self._list_container.grid_rowconfigure(0, weight=1)

        self._scroll = SafeScrollableFrame(
            self._list_container,
            fg_color="transparent",
            corner_radius=10,
            scrollbar_fg_color="transparent",
            scrollbar_button_color=palette.scrollbar_btn,
            scrollbar_button_hover_color=palette.scrollbar_hover,
        )
        self._scroll.grid(row=0, column=0, sticky="nsew", padx=6, pady=6)
        self._scroll.grid_columnconfigure(0, weight=1)
        self._scroll._parent_canvas.bind("<Configure>", lambda _e: self._sync_scrollbar(), add=True)

        self._empty_label = ctk.CTkLabel(
            self._list_container,
            text="",
            font=font_body(),
            text_color=palette.muted,
            justify="center",
            wraplength=460,
        )

    @property
    def sort_mode(self) -> str:
        return self._sort_mode

    def set_loading(self) -> None:
        """Show centered loading text if no cached books are currently displayed."""
        self._loading = True
        if not self._all_books:
            self._clear_cards()
            self._empty_label.configure(text=t("lib_loading", self._lang))
            self._empty_label.place(relx=0.5, rely=0.5, anchor="center")
            self._empty_label.lift()

    def set_books(self, books: list[KindleBookItem]) -> None:
        """Update displayed Kindle books and rebuild grouped/sorted cards."""
        self._loading = False
        self._all_books = list(books)
        valid_keys = {b.key for b in self._all_books}
        stale = [k for k in self._ctk_images if k not in valid_keys]
        for k in stale:
            self._ctk_images.pop(k, None)
        self._visible_limit = _PAGE_SIZE
        self._rebuild_list()

    def get_search_query(self) -> str:
        return self._search_entry.get().strip()

    def set_search_query(self, text: str) -> None:
        self._search_entry.delete(0, "end")
        if text:
            self._search_entry.insert(0, text)
        self._sync_clear_search_btn()
        self._visible_limit = _PAGE_SIZE
        self._rebuild_list()

    def clear_books(self) -> None:
        """Reset all books and search state when Kindle disconnects."""
        if self._search_after_id is not None:
            try:
                self.after_cancel(self._search_after_id)
            except Exception:
                pass
            self._search_after_id = None
        self._all_books = []
        self._ctk_images.clear()
        self._loading = False
        self._search_entry.delete(0, "end")
        self._clear_search_btn.grid_remove()
        self._clear_cards()
        self._empty_label.place_forget()

    def _on_search_key_release(self, _event=None) -> None:
        self._sync_clear_search_btn()
        if self._search_after_id is not None:
            try:
                self.after_cancel(self._search_after_id)
            except Exception:
                pass
        self._search_after_id = self.after(80, self._apply_search_filter)

    def _sync_clear_search_btn(self) -> None:
        if self.get_search_query():
            self._clear_search_btn.grid(row=0, column=1, sticky="e", padx=(6, 0))
        else:
            self._clear_search_btn.grid_remove()

    def _apply_search_filter(self) -> None:
        self._search_after_id = None
        self._visible_limit = _PAGE_SIZE
        self._rebuild_list()

    def _clear_search(self) -> None:
        self._search_entry.delete(0, "end")
        try:
            self.focus_set()
        except Exception:
            pass
        self._sync_clear_search_btn()
        self._visible_limit = _PAGE_SIZE
        self._rebuild_list()

    def _on_sort_changed(self, label: str) -> None:
        self._sort_mode = self._sort_label_to_id.get(label, "author")
        self._visible_limit = _PAGE_SIZE
        self._rebuild_list()

    def _clear_cards(self) -> None:
        for child in list(self._scroll.winfo_children()):
            child.destroy()
        self._card_frames.clear()

    def _get_cover_ctk_image(self, book: KindleBookItem) -> ctk.CTkImage:
        cached = self._ctk_images.get(book.key)
        if cached is not None:
            return cached
        with Image.open(io.BytesIO(book.cover_png_bytes)) as raw_im:
            rgb_im = raw_im.convert("RGB")
        ctk_img = ctk.CTkImage(light_image=rgb_im, size=(40, 58))
        self._ctk_images[book.key] = ctk_img
        return ctk_img

    def _sync_scrollbar(self) -> None:
        try:
            self._scroll.update_idletasks()
            lo, hi = self._scroll._parent_canvas.yview()
            if lo <= 0.0 and hi >= 0.999:
                self._scroll._scrollbar.grid_remove()
            else:
                self._scroll._scrollbar.grid()
        except Exception:
            pass

    def _rebuild_list(self) -> None:
        self._clear_cards()
        try:
            self._scroll._parent_canvas.yview_moveto(0.0)
        except Exception:
            pass

        query = self.get_search_query()
        self._sync_clear_search_btn()

        if self._loading and not self._all_books:
            self._empty_label.configure(text=t("lib_loading", self._lang))
            self._empty_label.place(relx=0.5, rely=0.5, anchor="center")
            self._empty_label.lift()
            return

        filtered = filter_books(self._all_books, query)
        if not filtered:
            msg = (
                t("lib_no_results", self._lang, query=query)
                if query and self._all_books
                else t("lib_empty", self._lang)
            )
            self._empty_label.configure(text=msg)
            self._empty_label.place(relx=0.5, rely=0.5, anchor="center")
            self._empty_label.lift()
            self.after(20, self._sync_scrollbar)
            return

        self._empty_label.place_forget()

        total_filtered = len(filtered)
        shown_count = 0

        if self._sort_mode == "author":
            groups = group_books_by_author(filtered, unknown_label=t("meta_unknown_author", self._lang))
            for author_name, group_books in groups:
                if shown_count >= self._visible_limit:
                    break
                header = ctk.CTkFrame(self._scroll, fg_color="transparent", height=28)
                header.pack(fill="x", padx=8, pady=(10 if shown_count > 0 else 4, 4))
                header.grid_columnconfigure(0, weight=1)

                ctk.CTkLabel(
                    header,
                    text=author_name,
                    font=font_heading(),
                    text_color=self._palette.text,
                    anchor="w",
                ).grid(row=0, column=0, sticky="w")

                ctk.CTkLabel(
                    header,
                    text=format_books_count_ru(len(group_books), self._lang),
                    font=font_small(),
                    text_color=self._palette.muted,
                    anchor="e",
                ).grid(row=0, column=1, sticky="e")

                for book in group_books:
                    if shown_count >= self._visible_limit:
                        break
                    self._add_book_card(book, show_author_in_meta=False)
                    shown_count += 1
        else:
            sorted_books = sort_books(filtered, self._sort_mode)
            for book in sorted_books[: self._visible_limit]:
                self._add_book_card(book, show_author_in_meta=True)
                shown_count += 1

        remaining = total_filtered - shown_count
        if remaining > 0:
            more_btn = ctk.CTkButton(
                self._scroll,
                text=t("btn_show_more_books", self._lang, count=remaining),
                font=font_body(),
                height=34,
                corner_radius=8,
                fg_color=self._palette.card,
                hover_color=self._palette.card_hover,
                text_color=self._palette.text,
                border_color=self._palette.border,
                border_width=1,
                command=self._show_more_books,
            )
            more_btn.pack(pady=(8, 6))

        self.after(20, self._sync_scrollbar)

    def _show_more_books(self) -> None:
        self._visible_limit += _PAGE_SIZE
        self._rebuild_list()

    def _add_book_card(self, book: KindleBookItem, *, show_author_in_meta: bool) -> None:
        p = self._palette
        lang = self._lang

        card = ctk.CTkFrame(
            self._scroll,
            fg_color=p.card,
            border_color=p.border,
            border_width=1,
            corner_radius=10,
        )
        card.pack(fill="x", padx=6, pady=4)
        card.grid_columnconfigure(1, weight=1)
        self._card_frames.append(card)

        cover_lbl = ctk.CTkLabel(
            card,
            text="",
            image=self._get_cover_ctk_image(book),
            width=40,
            height=58,
        )
        cover_lbl.grid(row=0, column=0, padx=(10, 12), pady=8, sticky="w")

        info_box = ctk.CTkFrame(card, fg_color="transparent")
        info_box.grid(row=0, column=1, sticky="ew", padx=(0, 8), pady=8)
        info_box.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            info_box,
            text=book.title,
            font=font_body_bold(),
            text_color=p.text,
            anchor="w",
        ).grid(row=0, column=0, sticky="w")

        meta_parts: list[str] = []
        if show_author_in_meta:
            meta_parts.append(book.author or t("meta_unknown_author", lang))
        meta_parts.append(book.format_label)
        if book.size_bytes > 0:
            meta_parts.append(format_file_size(book.size_bytes))
        date_str = format_short_date_ru(book.mtime)
        if date_str:
            meta_parts.append(date_str)
        if book.subfolder:
            meta_parts.append(t("lib_folder_badge", lang, folder=book.subfolder))

        ctk.CTkLabel(
            info_box,
            text="  ·  ".join(meta_parts),
            font=font_small(),
            text_color=p.muted,
            anchor="w",
        ).grid(row=1, column=0, sticky="w", pady=(2, 0))

        if book.usb_path is not None:
            usb_path = book.usb_path
            actions = ctk.CTkFrame(card, fg_color="transparent", width=1, height=28)
            actions.grid(row=0, column=2, sticky="e", padx=(4, 12), pady=8)

            ctk.CTkButton(
                actions,
                text=t("btn_show_in_folder", lang),
                font=font_tiny(),
                height=28,
                width=122,
                corner_radius=6,
                fg_color=p.card,
                hover_color=p.accent_soft,
                text_color=p.text,
                border_color=p.border,
                border_width=1,
                command=lambda path=usb_path: self._on_show_in_folder(path),
            ).pack(side="left")

            ctk.CTkButton(
                actions,
                text=t("btn_open_file", lang),
                font=font_tiny(),
                height=28,
                width=76,
                corner_radius=6,
                fg_color=p.accent_soft,
                hover_color=p.border,
                text_color=p.text,
                command=lambda path=usb_path: self._on_open_file(path),
            ).pack(side="left", padx=(6, 0))

        def _is_descendant(widget: tk.Misc | None) -> bool:
            cur = widget
            while cur is not None:
                if cur is card:
                    return True
                cur = getattr(cur, "master", None)
            return False

        def _on_enter(_event) -> None:
            try:
                if card.winfo_exists():
                    card.configure(fg_color=p.card_hover, border_color=p.border_strong)
            except Exception:
                pass

        def _on_leave(_event) -> None:
            try:
                if not card.winfo_exists():
                    return
                px, py = card.winfo_pointerxy()
                if _is_descendant(card.winfo_containing(px, py)):
                    return
                card.configure(fg_color=p.card, border_color=p.border)
            except Exception:
                pass

        card.bind("<Enter>", _on_enter, add=True)
        card.bind("<Leave>", _on_leave, add=True)
