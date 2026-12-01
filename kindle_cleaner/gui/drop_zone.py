"""Adaptive drag-and-drop zone: full-height hero when queue is empty, compact strip when active."""

from __future__ import annotations

import tkinter as tk
from typing import Callable

import customtkinter as ctk

from kindle_cleaner.gui.theme import (
    ThemePalette,
    font_body_bold,
    font_small,
    font_title,
    interpolate_hex,
)
from kindle_cleaner.i18n import t


def _draw_open_book_icon(canvas: tk.Canvas, w: int, h: int, color: str) -> None:
    """Draw a minimalist crisp open-book outline centered in the given canvas."""
    canvas.delete("all")
    lw = max(1.6, round(w * 0.045, 1))
    cx = w / 2
    mx = w * 0.10
    top_y = h * 0.16
    bot_y = h * 0.84
    dip = h * 0.09

    canvas.create_line(
        cx, top_y + dip,
        mx + w * 0.04, top_y,
        mx, top_y + h * 0.04,
        mx, bot_y - h * 0.04,
        mx + w * 0.04, bot_y,
        cx, bot_y + dip * 0.4,
        fill=color, width=lw, capstyle="round", joinstyle="round", smooth=False,
    )
    rx = w - mx
    canvas.create_line(
        cx, top_y + dip,
        rx - w * 0.04, top_y,
        rx, top_y + h * 0.04,
        rx, bot_y - h * 0.04,
        rx - w * 0.04, bot_y,
        cx, bot_y + dip * 0.4,
        fill=color, width=lw, capstyle="round", joinstyle="round", smooth=False,
    )
    canvas.create_line(
        cx, top_y + dip,
        cx, bot_y + dip * 0.4,
        fill=color, width=lw, capstyle="round",
    )
    line_w = max(1, round(lw * 0.8))
    for frac in (0.38, 0.54, 0.70):
        ly = h * frac
        canvas.create_line(mx + w * 0.11, ly, cx - w * 0.10, ly, fill=color, width=line_w, capstyle="round")
        canvas.create_line(cx + w * 0.10, ly, rx - w * 0.11, ly, fill=color, width=line_w, capstyle="round")


def _draw_rounded_rect_fill(
    canvas: tk.Canvas,
    x1: int,
    y1: int,
    x2: int,
    y2: int,
    r: int,
    fill: str,
    tag: str,
) -> None:
    """Fill a clean rounded rectangle without jagged polygon strokes."""
    r = max(2, min(r, (x2 - x1) // 2, (y2 - y1) // 2))
    d = 2 * r
    canvas.create_rectangle(x1 + r, y1, x2 - r, y2, fill=fill, outline="", tags=tag)
    canvas.create_rectangle(x1, y1 + r, x2, y2 - r, fill=fill, outline="", tags=tag)
    canvas.create_oval(x1, y1, x1 + d, y1 + d, fill=fill, outline="", tags=tag)
    canvas.create_oval(x2 - d, y1, x2, y1 + d, fill=fill, outline="", tags=tag)
    canvas.create_oval(x1, y2 - d, x1 + d, y2, fill=fill, outline="", tags=tag)
    canvas.create_oval(x2 - d, y2 - d, x2, y2, fill=fill, outline="", tags=tag)


def _draw_dashed_rounded_border(
    canvas: tk.Canvas,
    x1: int,
    y1: int,
    x2: int,
    y2: int,
    r: int,
    outline: str,
    width: int,
    dash: tuple[int, int],
    tag: str,
) -> None:
    """Draw true rounded dashed border using quarter arcs and straight dashed edges."""
    r = max(2, min(r, (x2 - x1) // 2, (y2 - y1) // 2))
    d = 2 * r
    canvas.create_arc(x1, y1, x1 + d, y1 + d, start=90, extent=90, style="arc", outline=outline, width=width, dash=dash, tags=tag)
    canvas.create_arc(x2 - d, y1, x2, y1 + d, start=0, extent=90, style="arc", outline=outline, width=width, dash=dash, tags=tag)
    canvas.create_arc(x2 - d, y2 - d, x2, y2, start=270, extent=90, style="arc", outline=outline, width=width, dash=dash, tags=tag)
    canvas.create_arc(x1, y2 - d, x1 + d, y2, start=180, extent=90, style="arc", outline=outline, width=width, dash=dash, tags=tag)
    canvas.create_line(x1 + r, y1, x2 - r, y1, fill=outline, width=width, dash=dash, tags=tag)
    canvas.create_line(x1 + r, y2, x2 - r, y2, fill=outline, width=width, dash=dash, tags=tag)
    canvas.create_line(x1, y1 + r, x1, y2 - r, fill=outline, width=width, dash=dash, tags=tag)
    canvas.create_line(x2, y1 + r, x2, y2 - r, fill=outline, width=width, dash=dash, tags=tag)


class DropZone(ctk.CTkFrame):
    """Adaptive drop zone: expands to fill empty space, shrinks to a compact bar once queued."""

    def __init__(
        self,
        master: ctk.CTkBaseClass,
        palette: ThemePalette,
        lang: str,
        on_browse: Callable[[], None],
    ) -> None:
        super().__init__(master, fg_color="transparent")
        self._palette = palette
        self._lang = lang
        self._on_browse = on_browse
        self._hover_progress = 0.0
        self._target_progress = 0.0
        self._anim_after_id: str | None = None
        self._is_drag_hover = False
        self._compact = False
        self._last_canvas_height = 0

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)

        scale = self._get_scale()
        init_h = int(260 * scale)

        self._canvas = tk.Canvas(
            self,
            height=init_h,
            highlightthickness=0,
            bd=0,
            bg=palette.bg,
            cursor="hand2",
        )
        self._canvas.grid(row=0, column=0, sticky="nsew")

        # --- Expanded hero inner content ---
        self._expanded_inner = ctk.CTkFrame(
            self._canvas,
            fg_color=palette.card,
            bg_color=palette.card,
            corner_radius=0,
        )
        icon_w = max(40, int(52 * scale))
        icon_h = max(32, int(40 * scale))
        self._icon_canvas = tk.Canvas(
            self._expanded_inner,
            width=icon_w,
            height=icon_h,
            highlightthickness=0,
            bd=0,
            bg=palette.card,
            cursor="hand2",
        )
        self._icon_canvas.pack(pady=(0, 8))
        _draw_open_book_icon(self._icon_canvas, icon_w, icon_h, palette.muted)

        self._title_label = ctk.CTkLabel(
            self._expanded_inner,
            text=t("drop_title", lang),
            font=font_title(),
            text_color=palette.text,
            fg_color=palette.card,
        )
        self._title_label.pack()

        self._hint_label = ctk.CTkLabel(
            self._expanded_inner,
            text=t("drop_hint", lang),
            font=font_small(),
            text_color=palette.muted,
            fg_color=palette.card,
        )
        self._hint_label.pack(pady=(4, 8))

        self._or_label = ctk.CTkLabel(
            self._expanded_inner,
            text=t("drop_or", lang),
            font=font_small(),
            text_color=palette.muted,
            fg_color=palette.card,
        )
        self._or_label.pack(pady=(0, 6))

        self._browse_btn = ctk.CTkButton(
            self._expanded_inner,
            text=t("drop_browse", lang),
            font=font_body_bold(),
            fg_color=palette.accent_soft,
            bg_color=palette.card,
            hover_color=palette.border,
            text_color=palette.text,
            border_color=palette.border,
            border_width=1,
            height=34,
            width=156,
            corner_radius=8,
            command=self._on_browse,
        )
        self._browse_btn.pack()

        # --- Compact bar inner content ---
        self._compact_inner = ctk.CTkFrame(
            self._canvas,
            fg_color=palette.card,
            bg_color=palette.card,
            corner_radius=0,
        )
        self._compact_inner.grid_columnconfigure(1, weight=1)

        c_icon_w = max(24, int(28 * scale))
        c_icon_h = max(18, int(22 * scale))
        self._compact_icon = tk.Canvas(
            self._compact_inner,
            width=c_icon_w,
            height=c_icon_h,
            highlightthickness=0,
            bd=0,
            bg=palette.card,
            cursor="hand2",
        )
        self._compact_icon.grid(row=0, column=0, padx=(0, 10))
        _draw_open_book_icon(self._compact_icon, c_icon_w, c_icon_h, palette.muted)

        self._compact_title = ctk.CTkLabel(
            self._compact_inner,
            text=t("drop_compact_title", lang),
            font=font_body_bold(),
            text_color=palette.text,
            fg_color=palette.card,
            anchor="w",
        )
        self._compact_title.grid(row=0, column=1, sticky="w")

        self._compact_browse_btn = ctk.CTkButton(
            self._compact_inner,
            text=t("drop_browse", lang),
            font=font_small(),
            fg_color=palette.accent_soft,
            bg_color=palette.card,
            hover_color=palette.border,
            text_color=palette.text,
            border_color=palette.border,
            border_width=1,
            height=30,
            width=136,
            corner_radius=8,
            command=self._on_browse,
        )
        self._compact_browse_btn.grid(row=0, column=2, padx=(12, 0), sticky="e")

        self._expanded_win_id = self._canvas.create_window(0, 0, window=self._expanded_inner, anchor="center")
        self._compact_win_id = self._canvas.create_window(0, 0, window=self._compact_inner, anchor="center", state="hidden")

        self._canvas.bind("<Configure>", lambda _e: self._sync_dimensions_and_redraw())
        for widget in (
            self._canvas,
            self._expanded_inner,
            self._icon_canvas,
            self._title_label,
            self._hint_label,
            self._or_label,
            self._compact_inner,
            self._compact_icon,
            self._compact_title,
        ):
            widget.bind("<Button-1>", lambda _e: self._on_browse())

        self.after(20, self._sync_dimensions_and_redraw)

    def _get_scale(self) -> float:
        try:
            return max(1.0, float(ctk.ScalingTracker.get_widget_scaling(self)))
        except Exception:
            return 1.0

    @property
    def is_compact(self) -> bool:
        return self._compact

    @property
    def drop_target_widget(self) -> tk.Canvas:
        return self._canvas

    def get_dnd_widgets(self) -> list[tk.Misc]:
        """Return all inner Tk widgets that should accept drag-and-drop events."""
        return [
            self._canvas,
            self._expanded_inner,
            self._icon_canvas,
            self._title_label,
            self._hint_label,
            self._or_label,
            self._browse_btn,
            self._compact_inner,
            self._compact_icon,
            self._compact_title,
            self._compact_browse_btn,
        ]

    def set_compact(self, compact: bool) -> None:
        """Switch between full-height empty hero and compact top bar."""
        if self._compact == compact:
            return
        self._compact = compact
        if compact:
            self._canvas.itemconfigure(self._expanded_win_id, state="hidden")
            self._canvas.itemconfigure(self._compact_win_id, state="normal")
        else:
            self._canvas.itemconfigure(self._compact_win_id, state="hidden")
            self._canvas.itemconfigure(self._expanded_win_id, state="normal")
        self._last_canvas_height = 0
        self._sync_dimensions_and_redraw()

    def set_drag_active(self, active: bool) -> None:
        """Animate border & fill highlight and swap title text on drag enter/leave."""
        if self._is_drag_hover == active:
            return
        self._is_drag_hover = active
        self._target_progress = 1.0 if active else 0.0
        self._title_label.configure(
            text=t("drop_title_hover" if active else "drop_title", self._lang),
            text_color=self._palette.text,
        )
        self._compact_title.configure(
            text=t("drop_title_hover" if active else "drop_compact_title", self._lang),
            text_color=self._palette.text,
        )
        self._start_animation()

    def _start_animation(self) -> None:
        if self._anim_after_id is not None:
            self.after_cancel(self._anim_after_id)
            self._anim_after_id = None
        self._step_animation()

    def _step_animation(self) -> None:
        diff = self._target_progress - self._hover_progress
        if abs(diff) < 0.08:
            self._hover_progress = self._target_progress
            self._redraw()
            self._anim_after_id = None
            return
        self._hover_progress += diff * 0.35
        self._redraw()
        self._anim_after_id = self.after(16, self._step_animation)

    def _sync_dimensions_and_redraw(self) -> None:
        scale = self._get_scale()
        if self._compact:
            target_h = int(64 * scale)
        else:
            self._expanded_inner.update_idletasks()
            req_h = self._expanded_inner.winfo_reqheight()
            target_h = max(int(240 * scale), req_h + int(64 * scale))

        if abs(target_h - self._last_canvas_height) > 2:
            self._last_canvas_height = target_h
            self._canvas.configure(height=target_h)
        self._redraw()

    def _redraw(self) -> None:
        scale = self._get_scale()
        w = max(200, self._canvas.winfo_width())
        min_h = int(64 * scale) if self._compact else int(240 * scale)
        h = max(min_h, self._canvas.winfo_height(), self._last_canvas_height)
        self._canvas.delete("drop_border")

        fill = interpolate_hex(self._palette.card, self._palette.accent_soft, self._hover_progress)
        outline = interpolate_hex(self._palette.border_strong, self._palette.accent, self._hover_progress)
        icon_color = interpolate_hex(self._palette.muted, self._palette.text, self._hover_progress)

        self._expanded_inner.configure(fg_color=fill, bg_color=fill)
        for lbl in (self._title_label, self._hint_label, self._or_label):
            lbl.configure(fg_color=fill)
        self._browse_btn.configure(bg_color=fill)

        self._compact_inner.configure(fg_color=fill, bg_color=fill)
        self._compact_title.configure(fg_color=fill)
        self._compact_browse_btn.configure(bg_color=fill)

        icon_w = max(40, int(52 * scale))
        icon_h = max(32, int(40 * scale))
        self._icon_canvas.configure(width=icon_w, height=icon_h, bg=fill)
        _draw_open_book_icon(self._icon_canvas, icon_w, icon_h, icon_color)

        c_icon_w = max(24, int(28 * scale))
        c_icon_h = max(18, int(22 * scale))
        self._compact_icon.configure(width=c_icon_w, height=c_icon_h, bg=fill)
        _draw_open_book_icon(self._compact_icon, c_icon_w, c_icon_h, icon_color)

        stroke_w = max(2, round((2.0 if self._hover_progress > 0.3 else 1.6) * scale))
        dash_tuple = (max(6, int(7 * scale)), max(4, int(5 * scale)))
        radius = int(12 * scale) if self._compact else int(14 * scale)
        inset = max(1, stroke_w // 2)

        _draw_rounded_rect_fill(
            self._canvas,
            inset,
            inset,
            w - inset - 1,
            h - inset - 1,
            radius,
            fill=fill,
            tag="drop_border",
        )
        _draw_dashed_rounded_border(
            self._canvas,
            inset,
            inset,
            w - inset - 1,
            h - inset - 1,
            radius,
            outline=outline,
            width=stroke_w,
            dash=dash_tuple,
            tag="drop_border",
        )

        self._canvas.tag_lower("drop_border")
        self._canvas.coords(self._expanded_win_id, w // 2, h // 2)
        if self._compact:
            inner_w = max(160, w - int(44 * scale))
            self._canvas.itemconfigure(self._compact_win_id, width=inner_w)
            self._canvas.coords(self._compact_win_id, w // 2, h // 2)
