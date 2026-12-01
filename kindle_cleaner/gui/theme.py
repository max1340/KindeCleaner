"""Calm neutral Windows 11 Light color tokens and HiDPI-aware CTkFont helpers."""

from __future__ import annotations

import tkinter as tk
import tkinter.font as tkfont
from dataclasses import dataclass

import customtkinter as ctk


@dataclass(frozen=True)
class ThemePalette:
    mode: str
    bg: str
    surface: str
    card: str
    card_hover: str
    card_selected: str
    input_bg: str
    border: str
    border_strong: str
    text: str
    muted: str
    disabled_bg: str
    disabled_fg: str
    accent: str
    accent_hover: str
    accent_soft: str
    accent_text: str
    seg_bg: str
    seg_selected: str
    seg_selected_hover: str
    seg_selected_text: str
    seg_unselected: str
    seg_unselected_hover: str
    seg_text: str
    scrollbar_btn: str
    scrollbar_hover: str
    success_fg: str
    success_bg: str
    error_fg: str
    error_bg: str
    warning_fg: str
    warning_bg: str
    waiting_fg: str
    waiting_bg: str
    converting_fg: str
    converting_bg: str
    badge_bg: str
    badge_fg: str
    toast_bg: str
    toast_fg: str


LIGHT_PALETTE = ThemePalette(
    mode="light",
    bg="#F6F6F4",
    surface="#EFEFEC",
    card="#FFFFFF",
    card_hover="#F8F8F6",
    card_selected="#F0F0EC",
    input_bg="#FFFFFF",
    border="#E2E2DC",
    border_strong="#B5B5AE",
    text="#222220",
    muted="#6E6E69",
    disabled_bg="#ECECE8",
    disabled_fg="#A6A6A0",
    accent="#3A3A37",
    accent_hover="#262624",
    accent_soft="#EAEAE5",
    accent_text="#FFFFFF",
    seg_bg="#E6E6E1",
    seg_selected="#3A3A37",
    seg_selected_hover="#262624",
    seg_selected_text="#FFFFFF",
    seg_unselected="#E6E6E1",
    seg_unselected_hover="#DDDCD6",
    seg_text="#222220",
    scrollbar_btn="#D4D4CD",
    scrollbar_hover="#B5B5AE",
    success_fg="#2F5E3D",
    success_bg="#E6EFE8",
    error_fg="#8C3832",
    error_bg="#F4E8E7",
    warning_fg="#735C28",
    warning_bg="#F3EEE1",
    waiting_fg="#666661",
    waiting_bg="#EFEFEA",
    converting_fg="#46545C",
    converting_bg="#E8ECEE",
    badge_bg="#EFEFEA",
    badge_fg="#4A4A46",
    toast_bg="#2C2C2A",
    toast_fg="#FAF9F6",
)

FONT_FAMILY = "Segoe UI"
_CACHED_UI_FONT_FAMILY: str | None = None


def resolve_ui_font_family() -> str:
    """Return 'Segoe UI Variable Text' on Windows 11 when available, falling back to 'Segoe UI'."""
    global _CACHED_UI_FONT_FAMILY
    if _CACHED_UI_FONT_FAMILY is not None:
        return _CACHED_UI_FONT_FAMILY
    if tk._default_root is not None:
        try:
            fams = set(tkfont.families())
            if "Segoe UI Variable Text" in fams:
                _CACHED_UI_FONT_FAMILY = "Segoe UI Variable Text"
                return _CACHED_UI_FONT_FAMILY
            if "Segoe UI Variable" in fams:
                _CACHED_UI_FONT_FAMILY = "Segoe UI Variable"
                return _CACHED_UI_FONT_FAMILY
        except Exception:
            pass
    return FONT_FAMILY


def _make_font(size: int, weight: str = "normal") -> ctk.CTkFont | tuple:
    fam = resolve_ui_font_family()
    if tk._default_root is not None:
        return ctk.CTkFont(family=fam, size=size, weight=weight)  # type: ignore[arg-type]
    return (fam, size, "bold") if weight == "bold" else (fam, size)


def font_title() -> ctk.CTkFont | tuple:
    return _make_font(19, "bold")


def font_heading() -> ctk.CTkFont | tuple:
    return _make_font(15, "bold")


def font_body() -> ctk.CTkFont | tuple:
    return _make_font(13, "normal")


def font_body_bold() -> ctk.CTkFont | tuple:
    return _make_font(13, "bold")


def font_small() -> ctk.CTkFont | tuple:
    return _make_font(12, "normal")


def font_small_bold() -> ctk.CTkFont | tuple:
    return _make_font(12, "bold")


def font_tiny() -> ctk.CTkFont | tuple:
    return _make_font(11, "normal")


def font_tiny_bold() -> ctk.CTkFont | tuple:
    return _make_font(11, "bold")


def apply_light_theme() -> ThemePalette:
    """Lock CustomTkinter to Light appearance mode once at startup and return LIGHT_PALETTE."""
    ctk.set_appearance_mode("Light")
    ctk.set_default_color_theme("blue")
    return LIGHT_PALETTE


def interpolate_hex(color_a: str, color_b: str, t: float) -> str:
    """Linearly interpolate between two #RRGGBB colors for smooth hover/drag transitions."""
    t = max(0.0, min(1.0, t))
    ra, ga, ba = int(color_a[1:3], 16), int(color_a[3:5], 16), int(color_a[5:7], 16)
    rb, gb, bb = int(color_b[1:3], 16), int(color_b[3:5], 16), int(color_b[5:7], 16)
    r = int(ra + (rb - ra) * t)
    g = int(ga + (gb - ga) * t)
    b = int(ba + (bb - ba) * t)
    return f"#{r:02x}{g:02x}{b:02x}"
