"""Design tokens for the single-window launcher UI.

Colors are ``(light, dark)`` tuples consumed directly by CustomTkinter.
Every page reads from here instead of hard-coding hex values.
"""

from __future__ import annotations

import customtkinter as ctk

# ---------------------------------------------------------------- colors
BG = ("#f6f7f9", "#111318")
SURFACE = ("#ffffff", "#181b22")
SURFACE_2 = ("#eef0f4", "#20242d")
BORDER = ("#e2e5ea", "#2a2f3a")
TEXT = ("#15181d", "#e8eaed")
TEXT_MUTED = ("#6b7280", "#9aa3b2")
ACCENT = ("#2563eb", "#4f8cff")
ACCENT_HOVER = ("#1d4ed8", "#3b78f0")
ACCENT_TEXT = "#ffffff"
SUCCESS = ("#15803d", "#4ade80")
WARNING = ("#b45309", "#fbbf24")
DANGER = ("#b91c1c", "#f87171")
IDLE = ("#6b7280", "#6b7280")

# ---------------------------------------------------------------- sizing
PAD_PAGE = 24
PAD_CARD = 16
GAP = 12
RADIUS_CARD = 10
RADIUS_CONTROL = 8
RADIUS_TAG = 6
SIDEBAR_W = 200
TOPBAR_H = 56

_FONT_FAMILY = "Microsoft YaHei UI"


def _font(size: int, weight: str = "normal") -> ctk.CTkFont:
    return ctk.CTkFont(family=_FONT_FAMILY, size=size, weight=weight)


class Fonts:
    """Font scale initialised after the Tk root exists."""

    title: ctk.CTkFont
    section: ctk.CTkFont
    body: ctk.CTkFont
    small: ctk.CTkFont
    button: ctk.CTkFont
    hero_button: ctk.CTkFont
    _ready = False

    @classmethod
    def init(cls) -> None:
        if cls._ready:
            return
        cls.title = _font(20, "bold")
        cls.section = _font(14, "bold")
        cls.body = _font(13)
        cls.small = _font(11)
        cls.button = _font(13)
        cls.hero_button = _font(15, "bold")
        cls._ready = True


def _button_font() -> dict:
    font = getattr(Fonts, "button", None)
    return {"font": font} if font is not None else {}


def primary_button_kwargs() -> dict:
    return {
        "fg_color": ACCENT,
        "hover_color": ACCENT_HOVER,
        "text_color": ACCENT_TEXT,
        "corner_radius": RADIUS_CONTROL,
        **_button_font(),
    }


def secondary_button_kwargs() -> dict:
    return {
        "fg_color": SURFACE_2,
        "hover_color": BORDER,
        "text_color": TEXT,
        "border_width": 1,
        "border_color": BORDER,
        "corner_radius": RADIUS_CONTROL,
        **_button_font(),
    }


def ghost_button_kwargs() -> dict:
    return {
        "fg_color": "transparent",
        "hover_color": SURFACE_2,
        "text_color": TEXT,
        "corner_radius": RADIUS_CONTROL,
        **_button_font(),
    }
