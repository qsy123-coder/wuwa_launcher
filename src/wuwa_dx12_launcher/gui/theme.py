"""Design tokens: minimal flat Swiss-style (black/white, zero radius, no shadow).

Accent roles:
- pink   : active/pressed state and main emphasis
- mint   : data / success
- yellow : highlight tag (max one line)
- ochre  : warning / secondary emphasis
"""

from __future__ import annotations

import customtkinter as ctk

# ---------------------------------------------------------------- colors
BLACK = "#000000"
WHITE = "#ffffff"
PINK = "#ff3366"
MINT = "#00d4aa"
YELLOW = "#ffcc00"
OCHRE = "#b45700"

BG = WHITE
SURFACE = WHITE
SURFACE_2 = WHITE
BORDER = BLACK
TEXT = BLACK
TEXT_MUTED = BLACK
ACCENT = PINK
ACCENT_HOVER = PINK
ACCENT_TEXT = WHITE
SUCCESS = MINT
WARNING = OCHRE
DANGER = PINK
IDLE = BLACK

# ---------------------------------------------------------------- sizing
PAD_PAGE = 32
PAD_CARD = 24
GAP = 16
RADIUS_CARD = 0
RADIUS_CONTROL = 0
RADIUS_TAG = 0
BORDER_W = 2
SIDEBAR_W = 232
TOPBAR_H = 64

_FONT_FAMILY = "Microsoft YaHei UI"


def _font(size: int, weight: str = "normal") -> ctk.CTkFont:
    return ctk.CTkFont(family=_FONT_FAMILY, size=size, weight=weight)


class Fonts:
    """Font scale initialised after the Tk root exists."""

    display: ctk.CTkFont
    title: ctk.CTkFont
    section: ctk.CTkFont
    body: ctk.CTkFont
    small: ctk.CTkFont
    label: ctk.CTkFont
    button: ctk.CTkFont
    hero_button: ctk.CTkFont
    _ready = False

    @classmethod
    def init(cls) -> None:
        if cls._ready:
            return
        cls.display = _font(42, "bold")
        cls.title = _font(28, "bold")
        cls.section = _font(18, "bold")
        cls.body = _font(15)
        cls.small = _font(13)
        cls.label = _font(13, "bold")
        cls.button = _font(15, "bold")
        cls.hero_button = _font(18, "bold")
        cls._ready = True


def _button_font() -> dict:
    font = getattr(Fonts, "button", None)
    return {"font": font} if font is not None else {}


def primary_button_kwargs() -> dict:
    return {
        "fg_color": BLACK,
        "hover_color": WHITE,
        "text_color": WHITE,
        "border_width": BORDER_W,
        "border_color": BLACK,
        "corner_radius": RADIUS_CONTROL,
        **_button_font(),
    }


def secondary_button_kwargs() -> dict:
    return {
        "fg_color": WHITE,
        "hover_color": BLACK,
        "text_color": BLACK,
        "border_width": BORDER_W,
        "border_color": BLACK,
        "corner_radius": RADIUS_CONTROL,
        **_button_font(),
    }


def ghost_button_kwargs() -> dict:
    return secondary_button_kwargs()
