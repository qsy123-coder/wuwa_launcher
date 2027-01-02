"""Launch page: mode selection, readiness and one-click start."""

from __future__ import annotations

import threading
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog
from typing import TYPE_CHECKING, Callable

import customtkinter as ctk

from .. import __version__
from ..core.conflict import find_conflict_files, move_conflicts
from ..core.dlss_hotkey import (
    DLSS_HOTKEY_CHOICES,
    apply_dlss_hotkey,
    describe_hotkey,
    normalize_hotkey,
    read_dlss_hotkey_label,
)
from ..core.diagnostics import get_logger, log_error, log_report
from ..core.errors import AppError, ErrorCode
from ..core.mods import count_mod_roots
from ..core.paths import (
    check_environment,
    detect_tiers,
    normalize_game_path,
    wwmi_version,
    xxmi_version,
)
from ..core.process_guard import ProcessGuard
from ..core.reshade_replace import replace_reshade_proxy, validate_reshade_dll
from . import theme as T
from .widgets import (
    component_message,
    FlatButton,
    FlatCheckBox,
    FlatFrame,
    FlatLabel,
    FlatScrollFrame,
    FlatSegmented,
    InlineBanner,
    StatusCard,
    ask_confirm,
    choose_from_list,
    notify,
    show_error,
    show_warning,
    make_threadsafe_post,
)

if TYPE_CHECKING:
    from ..app import Application
    from ..core.models import EnvironmentReport
    from .app_window import AppWindow

GAME_DOWNLOAD = "https://mc.kurogames.com/"
RESHADE_DOWNLOAD = "https://reshade.me/#download"

# One sentence each so the three launch chains are not a mystery.  Keep the
# order of the cards: the left column is the recommended chain.
MODE_OPTIONS = (
    (
        "dx11",
        "DX11 XXMI（推荐）",
        "XXMI / WWMI 3DMigoto · ReShade 滤镜 · RenoDX DLSS5 · 插帧",
    ),
    (
        "overtone",
        "DX12 Overtone",
        "Overtone 衣柜（简体中文）· 模组按角色管理 · DLSS5 NR",
    ),
    (
        "dx12",
        "DX12 WWMI 版本",
        "原生 DX12 · WWMI 模组加载 · 不含 Overtone",
    ),
)

MODE_LABELS = {"dx12": "DX12 WWMI", "overtone": "DX12 Overtone", "dx11": "DX11 XXMI"}
TARGET_NAMES = {"dx11": "DX11", "dx12": "DX12", "overtone": "DX12 Overtone"}


def _short(text: str, limit: int = 26) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _version_text(value: object) -> str:
    """Best-effort version text from a Timbre release / status value."""
    if value in (None, ""):
        return ""
    if isinstance(value, dict):
        for key in ("version", "name", "id"):
            nested = value.get(key)
            if nested not in (None, ""):
                return str(nested)
        return ""
    return str(value).strip()


def _update_version_text(update: object) -> str:
    return _version_text(update)


def _first_issue(report: "EnvironmentReport", code: str):
    for issue in report.issues:
        if issue.code == code:
            return issue
    return None


class _ButtonProxy:
    def __init__(self, page, text="", command=None, state="normal", visible=True):
        self._page = page
        self.text = str(text)
        self.command = command
        self.state = state
        self.visible = bool(visible)

    def configure(self, cnf=None, **kwargs):
        if isinstance(cnf, dict):
            merged = dict(cnf)
            merged.update(kwargs)
            kwargs = merged
        if "text" in kwargs:
            self.text = str(kwargs.pop("text") or "")
        if "state" in kwargs:
            state = kwargs.pop("state")
            self.state = state if state in {"normal", "disabled"} else "normal"
        if "command" in kwargs:
            self.command = kwargs.pop("command")
        self._page._request_redraw()
        return None

    config = configure

    def cget(self, key):
        if key == "text":
            return self.text
        if key == "state":
            return self.state
        return ""

    def grid(self):
        self.visible = True
        self._page._request_redraw()

    def grid_remove(self):
        self.visible = False
        self._page._request_redraw()

    def invoke(self):
        if self.state == "disabled":
            return
        if self.command is not None:
            self.command()

    def _clicked(self, event=None):
        self.invoke()


class _StatusProxy:
    def __init__(self, page, text=""):
        self._page = page
        self.text = str(text)

    def configure(self, cnf=None, **kwargs):
        if isinstance(cnf, dict):
            merged = dict(cnf)
            merged.update(kwargs)
            kwargs = merged
        if "text" in kwargs:
            self.text = str(kwargs.pop("text") or "")
        self._page._request_redraw()
        return None

    config = configure

    def cget(self, key):
        if key == "text":
            return self.text
        return ""


class _ProgressProxy:
    def __init__(self, page):
        self._page = page
        self.visible = False
        self.mode = "indeterminate"
        self.value = 0.0

    def configure(self, cnf=None, **kwargs):
        if isinstance(cnf, dict):
            merged = dict(cnf)
            merged.update(kwargs)
            kwargs = merged
        if "mode" in kwargs:
            self.mode = str(kwargs.pop("mode") or "indeterminate")
        self._page._request_redraw()
        return None

    config = configure

    def set(self, value):
        try:
            self.value = max(0.0, min(1.0, float(value)))
        except Exception:
            self.value = 0.0
        self._page._request_redraw()

    def start(self):
        self.visible = True
        self._page._request_redraw()

    def stop(self):
        pass

    def grid(self):
        self.visible = True
        self._page._request_redraw()

    def grid_remove(self):
        self.visible = False
        self._page._request_redraw()


class _SegmentedProxy:
    def __init__(self, page, values, variable, command):
        self._page = page
        self.values = list(values)
        self.variable = variable
        self.command = command
        self.state = "normal"

    def configure(self, cnf=None, **kwargs):
        if isinstance(cnf, dict):
            merged = dict(cnf)
            merged.update(kwargs)
            kwargs = merged
        if "values" in kwargs:
            self.values = list(kwargs.pop("values") or [])
        if "state" in kwargs:
            state = kwargs.pop("state")
            self.state = state if state in {"normal", "disabled"} else "normal"
        self._page._request_redraw()
        return None

    config = configure

    def set(self, value):
        try:
            self.variable.set(value)
        except Exception:
            pass
        self._page._request_redraw()


class _CheckProxy:
    def __init__(self, page, text, variable, command):
        self._page = page
        self.text = str(text)
        self.variable = variable
        self.command = command
        self.state = "normal"

    def configure(self, cnf=None, **kwargs):
        if isinstance(cnf, dict):
            merged = dict(cnf)
            merged.update(kwargs)
            kwargs = merged
        if "state" in kwargs:
            state = kwargs.pop("state")
            self.state = state if state in {"normal", "disabled"} else "normal"
        if "text" in kwargs:
            self.text = str(kwargs.pop("text") or "")
        self._page._request_redraw()
        return None

    config = configure

    def grid(self):
        self._page._request_redraw()

    def grid_remove(self):
        self._page._request_redraw()

    def cget(self, key):
        if key == "text":
            return self.text
        if key == "state":
            return self.state
        return ""


class _ChipProxy:
    def __init__(self, page, text, bg, fg):
        self._page = page
        self.text = str(text)
        self.bg = bg
        self.fg = fg
        self.label = self

    def configure(self, cnf=None, **kwargs):
        if isinstance(cnf, dict):
            merged = dict(cnf)
            merged.update(kwargs)
            kwargs = merged
        if "text" in kwargs:
            self.text = str(kwargs.pop("text") or "")
        if "fg_color" in kwargs:
            value = kwargs.pop("fg_color")
            if value:
                self.bg = value
        if "text_color" in kwargs:
            value = kwargs.pop("text_color")
            if value:
                self.fg = value
        # chip background and foreground are set by _set_chip; when only
        # fg_color is passed (background), keep foreground unchanged.
        self._page._request_redraw()
        return None

    config = configure


class _StatusCardProxy:
    def __init__(self, page, title, fix_command=None):
        self._page = page
        self.title = title
        self._default_fix = fix_command
        self.fix_command = fix_command
        self.ok = None
        self.warn = False
        self.detail = "—"
        self.fix_text = None

    def set(
        self,
        ok,
        detail,
        fix_text=None,
        fix_command=None,
        warn=False,
    ):
        self.ok = bool(ok)
        self.warn = bool(warn)
        self.detail = str(detail)
        self.fix_text = fix_text
        self.fix_command = fix_command or self._default_fix
        self._page._request_redraw()

    def set_idle(self, detail="—"):
        self.ok = None
        self.detail = str(detail)
        self.fix_text = None
        self.fix_command = self._default_fix
        self._page._request_redraw()

    def grid(self, *args, **kwargs):
        self._page._request_redraw()

    def grid_remove(self, *args, **kwargs):
        self._page._request_redraw()


class LaunchPage(tk.Canvas):
    """Whole launch page drawn in a single Canvas (no child widgets)."""

    # 单 Canvas 重绘足够快，窗口缩放时可直接实时重排，不必走拉伸快照预览。
    fast_live_resize = True

    def tkraise(self, aboveThis=None):
        # Canvas.tkraise raises canvas items; the page stack needs window raise.
        return tk.Misc.tkraise(self, aboveThis)

    def lower(self, belowThis=None):
        return tk.Misc.lower(self, belowThis)

    _MODE_GLYPHS = {"dx11": "▤", "overtone": "✦", "dx12": "▣"}
    _MODE_BADGES = {"dx11": "推荐", "overtone": "衣柜", "dx12": "原生"}
    _MODE_SUBS = {
        "dx11": "XXMI · 3DMigoto · ReShade",
        "overtone": "原生 · 衣柜 · 热重载",
        "dx12": "原生 DX12 · ReShade · add-on",
    }

    def __init__(self, master, window: "AppWindow") -> None:
        super().__init__(
            master,
            bg=T.WHITE,
            highlightthickness=0,
            bd=0,
            takefocus=0,
        )
        self.window = window
        self.app: "Application" = window.app
        self.title = "启动"

        self.report: "EnvironmentReport | None" = None
        self._log = get_logger()
        self._busy = False
        self._ready = False
        self._start_ready = False
        self._error: AppError | None = None
        self._result: dict | None = None
        self._prepared_wwmi = ""
        self._wwmi_hint_shown = False
        self._overtone_only = bool(
            getattr(self.app, "portable", None)
            and self.app.portable.overtone_only
        )
        self._env_flow = not (
            getattr(self.app, "portable", None) is not None
            and not self.app.config.advanced_ui
        )
        if self._overtone_only:
            self.app.config.mode = "overtone"
        self._update_checked = False
        self._update_checking = False
        self._update_check_manual = False
        self._update_retries = 0
        self._update_retry_job = None
        self._update_info: object | None = None
        self._updating = False
        self._pending_update = False
        self._update_check_failed = False
        self._update_failure_reason = ""
        self._update_session_latest = False
        self._update_defer_job = None
        self._relaunching_admin = False
        self._timbre_version_hint = ""
        self._overtone_runtime_hint = ""
        self._progress_phase = 0.0
        self._progress_anim_job = None
        self._update_spin_angle = 0
        self._update_spin_job = None
        self._update_latest_note = ""
        self._update_note_job = None
        self._launcher_update_checking = False
        self._launcher_update_check_manual = False
        self._launcher_update_checked_once = False
        self._launcher_update_info = None
        self._launcher_updating = False
        self._launcher_update_prompted_for = ""
        self._launcher_update_prompt_job = None
        self._post = make_threadsafe_post(self)

        initial = "overtone" if self._overtone_only else (
            self.app.config.mode
            if self.app.config.mode in {"dx11", "dx12", "overtone"}
            else "dx11"
        )
        self.mode_var = ctk.StringVar(value=initial)
        self._hover_key = None
        self._scroll = 0
        self._content_height = 0
        self._regions: list[tuple] = []
        self._redraw_job = None
        self._scroll_dragging = False
        self._scroll_drag_offset = 0.0
        self._scroll_thumb = (0.0, 0.0)
        self._measure_cache: dict[tuple[int, str], int] = {}
        self._icon_font = ctk.CTkFont(size=20, weight="bold")
        self._check_font = ctk.CTkFont(size=14, weight="bold")
        self._dot_font = ctk.CTkFont(size=10, weight="bold")
        self.mode_cards: dict[str, dict] = {}
        self._build()
        try:
            self.mode_var.trace_add("write", self._on_mode_var_changed)
        except Exception:
            pass
        self.after(1, self._prepare)
        self.after(1400, self._check_updates_async)
        self.after(1600, self._cleanup_old_launcher)
        self.after(2200, self._flush_failure_reports)
        self.after(2600, self._check_launcher_update_async)

    # ---------------------------------------------------------------- widgets
    def _build(self) -> None:
        self.tier_var = ctk.StringVar(
            value=(self.app.config.resource_tier or "hd").upper()
        )
        self.follow_tier_var = ctk.BooleanVar(
            value=bool(getattr(self.app.config, "overtone_follow_game_tier", False))
        )
        self.auto_fallback_var = ctk.BooleanVar(
            value=bool(getattr(self.app.config, "overtone_tier_fallback", True))
        )
        self.tier_var.trace_add("write", lambda *_: self._request_redraw())
        self.follow_tier_var.trace_add("write", lambda *_: self._request_redraw())
        self.auto_fallback_var.trace_add("write", lambda *_: self._request_redraw())

        self.primary = _ButtonProxy(
            self,
            text="正在准备 ...",
            command=self._on_start,
            state="disabled",
        )
        self.download = _ButtonProxy(
            self,
            text="打开鸣潮官网下载",
            command=lambda: webbrowser.open(GAME_DOWNLOAD),
            visible=False,
        )
        self.status = _StatusProxy(self, "")
        self.progress = _ProgressProxy(self)
        self.tier_segment = _SegmentedProxy(
            self, ["UHD", "HD", "SD"], self.tier_var, self._on_tier
        )
        self.tier_hint = _StatusProxy(self, "")
        self.follow_tier_check = _CheckProxy(
            self,
            "实验：不传 -krqlv，跟随游戏档位（已知会让封装卡在启动前，别开）",
            self.follow_tier_var,
            self._on_follow_tier,
        )
        self.auto_fallback_check = _CheckProxy(
            self,
            "启动后 2 分钟内因资源图集缺失崩溃时，自动换档重试",
            self.auto_fallback_var,
            self._on_tier_fallback,
        )
        self.hero_status_chip = _ChipProxy(
            self, "环境检测中", T.BLACK, T.WHITE
        )
        self.hero_mods_chip = _ChipProxy(self, "Mod 0 个", T.BLACK, T.WHITE)
        self.hero_game_chip = _ChipProxy(self, "游戏 检测中", T.BLACK, T.WHITE)
        self.hero_version_chip = _ChipProxy(
            self, "Overtone 检测中", T.BLACK, T.WHITE
        )

        self.card_game = _StatusCardProxy(self, "游戏目录", self.open_settings)
        self.card_wwmi = _StatusCardProxy(self, "WWMI 目录", self.open_settings)
        self.card_reshade = _StatusCardProxy(self, "ReShade 滤镜", self.open_settings)
        self.card_addon = _StatusCardProxy(self, "WWMI-DX12 Add-on", self.deploy)
        self._cards = [self.card_game, self.card_wwmi, self.card_reshade, self.card_addon]

        self.mode_cards = {}
        for key, title, _desc in MODE_OPTIONS:
            if self._overtone_only and key != "overtone":
                continue
            self.mode_cards[key] = {
                "key": key,
                "title": title,
                "frame": None,
            }

        self.bind("<Configure>", self._on_canvas_configure)
        self.bind("<Button-1>", self._on_mouse_down)
        self.bind("<B1-Motion>", self._on_mouse_drag)
        self.bind("<ButtonRelease-1>", self._on_mouse_up)
        self.bind("<Motion>", self._on_motion)
        self.bind("<Leave>", self._on_leave)
        self.bind("<MouseWheel>", self._on_wheel)
        try:
            self.bind_all("<MouseWheel>", self._on_global_wheel, add="+")
        except Exception:
            pass
        self._redraw()

    def _chip(self, parent, text, bg, fg):
        return _ChipProxy(self, text, bg, fg)

    def _set_chip(self, chip, text, bg, fg) -> None:
        state = (text, bg, fg)
        if getattr(chip, "_flat_chip_state", None) == state:
            return
        chip._flat_chip_state = state
        chip.text = str(text)
        chip.bg = bg
        chip.fg = fg
        self._request_redraw()

    def _update_hero_mode(self) -> None:
        return

    def _update_mode_specific(self) -> None:
        self._request_redraw()

    def _highlight_mode(self, key: str) -> None:
        self._request_redraw()

    def _paint_mode_card(self, card, active: bool, dark: bool) -> None:
        self._request_redraw()

    def _hover_mode(self, key: str, hovering: bool) -> None:
        if self._busy or key not in self.mode_cards:
            return
        if self.mode_var.get() == key:
            return
        new_key = ("mode", key) if hovering else None
        if new_key != self._hover_key:
            self._hover_key = new_key
            self._request_redraw()

    def _select_tier(self, value: str) -> None:
        if self.tier_segment.state == "disabled":
            return
        self.tier_var.set(value)
        self._on_tier(value)
        self._request_redraw()

    def _toggle_check(self, which: str) -> None:
        proxy = (
            self.follow_tier_check
            if which == "follow"
            else self.auto_fallback_check
        )
        if proxy.state == "disabled":
            return
        try:
            proxy.variable.set(not bool(proxy.variable.get()))
        except Exception:
            return
        if proxy.command is not None:
            proxy.command()
        self._request_redraw()

    # ---------------------------------------------------------------- redraw
    def _request_redraw(self) -> None:
        if self._redraw_job is not None:
            return
        try:
            self._redraw_job = self.after_idle(self._do_redraw)
        except Exception:
            self._do_redraw()

    def _do_redraw(self) -> None:
        self._redraw_job = None
        self._redraw()

    def _on_canvas_configure(self, event) -> None:
        if event.widget is not self:
            return
        self._redraw()

    def _font_str(self, font) -> str:
        name = getattr(font, "name", None)
        if isinstance(name, str) and name:
            return name
        return str(font)

    def _tw(self, text: str, font) -> int:
        key = (id(font), text)
        cached = self._measure_cache.get(key)
        if cached is not None:
            return cached
        try:
            if hasattr(font, "measure"):
                width = int(font.measure(text))
            else:
                width = len(text) * 8
        except Exception:
            width = len(text) * 8
        self._measure_cache[key] = width
        return width

    def _wrap_height(self, text: str, font, max_width: int) -> int:
        try:
            item = self.create_text(
                0, 0, text=text, font=self._font_str(font),
                anchor="nw", width=max(10, int(max_width)), justify="left",
            )
            bb = self.bbox(item)
            self.delete(item)
            if bb:
                return int(bb[3] - bb[1] + 1)
        except Exception:
            pass
        lines = self._wrap_lines(text, font, max_width)
        return len(lines) * self._lh(font)

    @staticmethod
    def _lh(font) -> int:
        try:
            if hasattr(font, "metrics"):
                return int(font.metrics("linespace"))
        except Exception:
            pass
        return 16

    def _wrap_lines(self, text: str, font, max_width: int) -> list[str]:
        lines: list[str] = []
        for para in str(text).split("\n"):
            if not para:
                lines.append("")
                continue
            cur = ""
            for ch in para:
                if cur and self._tw(cur + ch, font) > max_width:
                    lines.append(cur)
                    cur = ch
                else:
                    cur += ch
            lines.append(cur)
        return lines or [""]

    def _ellipsis(self, text: str, font, max_width: int) -> str:
        if max_width <= 4 or not text:
            return ""
        if self._tw(text, font) <= max_width:
            return text
        out = str(text)
        while out and self._tw(out + "…", font) > max_width:
            out = out[:-1]
        return (out + "…") if out else ""

    def _draw_chip(self, x: int, y: int, chip: _ChipProxy, anchor_right: bool = False):
        font = T.Fonts.label
        tw = self._tw(chip.text, font)
        w = max(40, tw + 24)
        h = 30
        x0 = x - w if anchor_right else x
        self.create_rectangle(x0, y, x0 + w, y + h, fill=chip.bg, outline=chip.bg)
        self.create_text(
            x0 + w / 2.0, y + h / 2.0, text=chip.text,
            font=self._font_str(font), fill=chip.fg, anchor="center",
        )
        return w

    def _add_region(self, x0, y0, x1, y1, key, callback, enabled=True) -> None:
        self._regions.append((x0, y0, x1, y1, key, callback, bool(enabled)))

    def _redraw(self) -> None:
        try:
            if not self.winfo_exists():
                return
        except Exception:
            return
        width = int(self.winfo_width())
        height = int(self.winfo_height())
        if width <= 10 or height <= 10:
            return
        self.delete("all")
        self._regions.clear()
        gutter = 12
        cw = max(120, width - gutter)
        mode = self.mode_var.get()
        overtone = mode == "overtone"
        hover = self._hover_key
        h = int(self._scroll)

        # ---------------- hero
        y = 0
        title_font = T.Fonts.display
        title_lh = self._lh(title_font)
        pad = 24
        top = 16
        self.create_text(
            pad, top, text="鸣潮", font=self._font_str(title_font), fill=T.BLACK, anchor="nw"
        )
        w1 = self._tw("鸣潮", title_font)
        hl_x = pad + w1 + 8
        hl_text = "启动台"
        tw_hl = self._tw(hl_text, title_font)
        self.create_rectangle(
            hl_x, top, hl_x + tw_hl + 16, top + title_lh + 2,
            fill=T.YELLOW, outline=T.YELLOW,
        )
        self.create_text(
            hl_x + 8, top + 1, text=hl_text,
            font=self._font_str(title_font), fill=T.BLACK, anchor="nw",
        )
        self._draw_chip(cw - pad, top + max(0, (title_lh - 30) // 2), self.hero_status_chip, anchor_right=True)
        meta_y = top + title_lh + 16
        w_mods = self._draw_chip(pad, meta_y, self.hero_mods_chip)
        w_game = self._draw_chip(
            pad + w_mods + 10, meta_y, self.hero_game_chip
        )
        version_x = pad + w_mods + 10 + w_game + 10
        ver_w = self._draw_chip(version_x, meta_y, self.hero_version_chip)
        if self._update_spinner_visible():
            spin_x = version_x + ver_w + 10
            spin_y = meta_y + 8
            self.create_arc(
                spin_x, spin_y, spin_x + 14, spin_y + 14,
                start=self._update_spin_angle, extent=270, style="arc",
                outline=T.BLACK, width=2,
            )
            self.create_text(
                spin_x + 20, meta_y + 15, text="检查更新中",
                font=self._font_str(T.Fonts.small), fill=T.BLACK, anchor="w",
            )
        elif (
            mode == "overtone"
            and getattr(self, "_update_latest_note", "")
        ):
            self.create_text(
                version_x + ver_w + 10, meta_y + 15,
                text=self._update_latest_note,
                font=self._font_str(T.Fonts.small), fill=T.BLACK, anchor="w",
            )
        hero_bottom = meta_y + 30 + 18
        self.create_rectangle(0, 0, cw, hero_bottom, outline=T.BLACK, width=T.BORDER_W)
        y = hero_bottom

        # ---------------- mode cards
        cards_top = y + 18
        keys = [k for k in ("dx11", "overtone", "dx12") if k in self.mode_cards]
        n = max(1, len(keys))
        gap = 10
        card_w = int((cw - gap * (n - 1)) / n)
        title_font = T.Fonts.section
        sub_font = T.Fonts.body
        title_lh = self._lh(title_font)
        sub_lh = self._lh(sub_font)
        card_h = 18 + 46 + 12 + title_lh + 8 + sub_lh + 16 + 66
        for index, key in enumerate(keys):
            x0 = index * (card_w + gap)
            y0 = cards_top
            x1 = x0 + card_w
            y1 = y0 + card_h
            active = key == mode
            hovered = hover == ("mode", key) and not active and not self._busy
            dark = active or hovered
            dark_bg = T.BLACK if dark else T.WHITE
            fg = T.WHITE if dark else T.BLACK
            self.create_rectangle(
                x0, y0, x1, y1, fill=dark_bg, outline=T.BLACK, width=T.BORDER_W
            )
            # icon box
            ix0, iy0 = x0 + 18, y0 + 16
            self.create_rectangle(
                ix0, iy0, ix0 + 46, iy0 + 46,
                fill=T.WHITE, outline=T.WHITE if dark else T.BLACK,
                width=T.BORDER_W,
            )
            self.create_text(
                ix0 + 23, iy0 + 23,
                text=self._MODE_GLYPHS.get(key, "◆"),
                font=self._font_str(self._icon_font), fill=T.BLACK, anchor="center",
            )
            # check box
            cx1, cy0 = x1 - 18 - 26, y0 + 16
            check_bg = T.PINK if active else (T.BLACK if dark else T.WHITE)
            check_outline = T.PINK if active else (T.WHITE if dark else T.BLACK)
            self.create_rectangle(
                cx1, cy0, cx1 + 26, cy0 + 26,
                fill=check_bg, outline=check_outline, width=T.BORDER_W,
            )
            if dark:
                self.create_text(
                    cx1 + 13, cy0 + 13, text="✓",
                    font=self._font_str(self._check_font), fill=T.WHITE, anchor="center",
                )
            name_y = y0 + 18 + 46 + 12
            clean_title = self.mode_cards[key]["title"].replace("（推荐）", "").replace(" 版本", "")
            badge_text = self._MODE_BADGES.get(key, "")
            badge_font = T.Fonts.small
            bw = (self._tw(badge_text, badge_font) + 16) if badge_text else 0
            credit_w = card_w - 36
            title_max = max(24, credit_w - (bw + 10 if bw else 0))
            clean_title = self._ellipsis(clean_title, title_font, title_max)
            self.create_text(
                x0 + 18, name_y, text=clean_title,
                font=self._font_str(title_font), fill=fg, anchor="nw",
            )
            title_w = self._tw(clean_title, title_font)
            bh = 24
            bx = min(x0 + 18 + title_w + 10, x1 - 18 - bw)
            by = name_y + 2
            if key == "dx11":
                badge_bg, badge_fg = T.YELLOW, T.BLACK
            else:
                badge_bg = T.WHITE if dark else T.BLACK
                badge_fg = T.BLACK if dark else T.WHITE
            if badge_text:
                self.create_rectangle(bx, by, bx + bw, by + bh, fill=badge_bg, outline=badge_bg)
                self.create_text(
                    bx + bw / 2.0, by + bh / 2.0, text=badge_text,
                    font=self._font_str(badge_font), fill=badge_fg, anchor="center",
                )
            sub_y = name_y + title_lh + 8
            self.create_text(
                x0 + 18, sub_y,
                text=self._ellipsis(self._MODE_SUBS.get(key, ""), sub_font, credit_w),
                font=self._font_str(sub_font), fill=fg, anchor="nw",
            )
            hotkey_btns: list[tuple] = []
            rows: list[tuple[str, str, object]] = []
            if key == "dx11":
                rows.append(
                    ("面板快捷键", self._hotkey_label_for_mode(key), None)
                )
            elif key == "overtone":
                rows.append(
                    (
                        "DLSS 面板快捷键",
                        self._hotkey_label_for_mode(key),
                        ("dlss_hotkey_btn", key),
                    )
                )
                rows.append(
                    (
                        "衣柜快捷键",
                        self._overtone_overlay_label(),
                        ("overtone_overlay_btn", key),
                    )
                )
            if rows:
                foot_font = T.Fonts.small
                btn_text = "更改快捷键"
                btn_w = self._tw(btn_text, foot_font) + 20
                btn_h = 26
                for row_idx, (prefix, label, btn_key) in enumerate(rows):
                    foot_y = sub_y + sub_lh + 10 + row_idx * 30
                    bx1 = x1 - 18
                    bx0 = bx1 - btn_w
                    by0 = foot_y
                    by1 = by0 + btn_h
                    max_text_w = (
                        (bx0 - 8 - (x0 + 18)) if btn_key else credit_w
                    )
                    hotkey_text = self._ellipsis(
                        f"{prefix}  {label}", foot_font, max(48, max_text_w)
                    )
                    self.create_text(
                        x0 + 18, (by0 + by1) / 2.0, text=hotkey_text,
                        font=self._font_str(foot_font), fill=fg, anchor="w",
                    )
                    if btn_key is not None:
                        hover_btn = (
                            self._hover_key == btn_key and not self._busy
                        )
                        btn_fill = (
                            T.PINK if hover_btn else (T.WHITE if dark else T.BLACK)
                        )
                        btn_fg = T.WHITE if hover_btn or not dark else T.BLACK
                        self.create_rectangle(
                            bx0, by0, bx1, by1, fill=btn_fill, outline=btn_fill
                        )
                        self.create_text(
                            (bx0 + bx1) / 2.0, (by0 + by1) / 2.0,
                            text=btn_text, font=self._font_str(foot_font),
                            fill=btn_fg, anchor="center",
                        )
                        callback = (
                            self._choose_overtone_hotkey
                            if btn_key[0] == "dlss_hotkey_btn"
                            else self._choose_overtone_overlay_hotkey
                        )
                        hotkey_btns.append(
                            ((bx0, by0, bx1, by1), btn_key, callback)
                        )
            enabled = (not self._busy) and (not self._overtone_only or key == "overtone")
            self._add_region(
                x0, y0, x1, y1, ("mode", key),
                lambda k=key: self._select_mode(k, user=True), enabled,
            )
            for rect, btn_key, callback in hotkey_btns:
                self._add_region(*rect, btn_key, callback, not self._busy)
        y = cards_top + card_h

        # ---------------- quality options
        opts_top = y + 16
        row_h = 64
        extra = 0
        if overtone:
            extra = 2 * 38 + 12
        opts_bottom = opts_top + row_h + extra
        self.create_rectangle(
            0, opts_top, cw, opts_bottom, outline=T.BLACK, width=T.BORDER_W
        )
        cy = opts_top + row_h / 2.0
        lbl_font = T.Fonts.section
        self.create_text(20, cy, text="画质", font=self._font_str(lbl_font), fill=T.BLACK, anchor="w")
        seg_x = 20 + self._tw("画质", lbl_font) + 14
        cell_w, cell_h = 88, 40
        seg_y = opts_top + (row_h - cell_h) / 2.0
        values = list(self.tier_segment.values or ["UHD", "HD", "SD"])
        current_tier = self.tier_var.get()
        seg_enabled = self.tier_segment.state != "disabled"
        for idx, value in enumerate(values):
            x0 = seg_x + idx * cell_w
            x1 = x0 + cell_w
            selected = value == current_tier
            hovered = hover == ("tier", value) and not selected and seg_enabled
            fill = T.BLACK if selected else (T.WHITE if not hovered else T.BLACK)
            fg = T.WHITE if selected or hovered else T.BLACK
            self.create_rectangle(x0, seg_y, x1, seg_y + cell_h, fill=fill, outline=fill)
            self.create_text(
                x0 + cell_w / 2.0, seg_y + cell_h / 2.0, text=value,
                font=self._font_str(T.Fonts.button), fill=fg, anchor="center",
            )
            self._add_region(
                x0, seg_y, x1, seg_y + cell_h, ("tier", value),
                lambda v=value: self._select_tier(v), seg_enabled,
            )
        hint_x = seg_x + len(values) * cell_w + 16
        hint_text = self.tier_hint.text
        if hint_text and hint_x < cw - 20:
            self.create_text(
                hint_x, cy, text=hint_text, font=self._font_str(T.Fonts.small),
                fill=T.BLACK, anchor="w",
                width=max(40, cw - 16 - hint_x),
            )
        if overtone:
            check_font = T.Fonts.small
            check_lh = self._lh(check_font)
            check_top = opts_top + row_h + 1
            for row, (proxy, which) in enumerate(
                ((self.follow_tier_check, "follow"), (self.auto_fallback_check, "auto"))
            ):
                row_y = check_top + row * 38
                box_x = 20
                box_y = row_y + max(0, (check_lh - 20) // 2)
                checked = bool(proxy.variable.get())
                enabled = proxy.state != "disabled"
                hovered = hover == ("check", which) and enabled
                fill = T.BLACK if checked else T.WHITE
                outline = T.PINK if hovered else T.BLACK
                self.create_rectangle(
                    box_x, box_y, box_x + 20, box_y + 20,
                    fill=fill, outline=outline, width=T.BORDER_W,
                )
                if checked:
                    self.create_text(
                        box_x + 10, box_y + 10, text="✓",
                        font=self._font_str(self._check_font), fill=T.WHITE, anchor="center",
                    )
                self.create_text(
                    box_x + 30, row_y + check_lh / 2.0,
                    text=proxy.text, font=self._font_str(check_font), fill=T.BLACK, anchor="w",
                )
                self._add_region(
                    box_x, row_y, cw - 16, row_y + check_lh + 4,
                    ("check", which),
                    lambda w=which: self._toggle_check(w), enabled,
                )
        y = opts_bottom

        # ---------------- primary button
        btn_top = y + 18
        btn_h = 64
        enabled = self.primary.state != "disabled" and self.primary.visible
        hovered = hover == "primary" and enabled
        bg = T.WHITE if hovered else T.BLACK
        fg = T.BLACK if hovered else T.WHITE
        self.create_rectangle(
            0, btn_top, cw, btn_top + btn_h, fill=bg, outline=T.BLACK, width=T.BORDER_W
        )
        self.create_text(
            cw / 2.0, btn_top + btn_h / 2.0, text=self.primary.text,
            font=self._font_str(T.Fonts.hero_button), fill=fg, anchor="center",
        )
        self._add_region(
            0, btn_top, cw, btn_top + btn_h, "primary",
            self.primary.invoke, enabled,
        )
        y = btn_top + btn_h

        # ---------------- status / progress / download
        if self.status.text:
            y += 12
            item = self.create_text(
                0, y, text=self.status.text, font=self._font_str(T.Fonts.body),
                fill=T.BLACK, anchor="nw", width=cw, justify="left",
            )
            bb = self.bbox(item)
            if bb:
                y = bb[3]
            else:
                y += self._lh(T.Fonts.body)
        if self.progress.visible:
            y += 8
            bar_h = 6
            self.create_rectangle(0, y, cw, y + bar_h, fill=T.WHITE, outline=T.BLACK, width=1)
            if self.progress.mode == "determinate":
                frac = max(0.0, min(1.0, self.progress.value))
                if frac > 0:
                    self.create_rectangle(0, y, int(cw * frac), y + bar_h, fill=T.BLACK, outline=T.BLACK)
            else:
                seg_w = max(24, int(cw * 0.32))
                travel = max(1, cw - seg_w)
                seg_x = int(travel * max(0.0, min(1.0, self._progress_phase)))
                self.create_rectangle(
                    seg_x, y, seg_x + seg_w, y + bar_h, fill=T.BLACK, outline=T.BLACK
                )
            y += bar_h
        if self._update_retry_available():
            y += 10
            checking = bool(getattr(self, "_update_checking", False))
            bw = 156
            bh = 38
            hovered = hover == "update_retry" and not checking
            bg = T.BLACK if hovered else T.WHITE
            fg = T.WHITE if hovered else T.BLACK
            self.create_rectangle(
                0, y, bw, y + bh, fill=bg, outline=T.BLACK, width=T.BORDER_W
            )
            label = "正在检查更新 ..." if checking else "重试检查更新"
            self.create_text(
                bw / 2.0, y + bh / 2.0, text=label,
                font=self._font_str(T.Fonts.button), fill=fg, anchor="center",
            )
            self._add_region(
                0, y, bw, y + bh, "update_retry",
                self._retry_update_check, not checking,
            )
            y += bh
        if self.download.visible:
            y += 10
            dh = 46
            enabled = self.download.state != "disabled"
            hovered = hover == "download" and enabled
            bg = T.BLACK if hovered else T.WHITE
            fg = T.WHITE if hovered else T.BLACK
            self.create_rectangle(
                0, y, cw, y + dh, fill=bg, outline=T.BLACK, width=T.BORDER_W
            )
            self.create_text(
                cw / 2.0, y + dh / 2.0, text=self.download.text,
                font=self._font_str(T.Fonts.button), fill=fg, anchor="center",
            )
            self._add_region(0, y, cw, y + dh, "download", self.download.invoke, enabled)
            y += dh

        # ---------------- quick actions
        y += 16
        qh = 48
        qgap = 8
        qw = int((cw - 3 * qgap) / 4)
        quick = [
            ("✦  一键修复", self.repair),
            ("◷  一键回退", self.rollback),
            ("↓  导出诊断", self.export_diagnostics),
            ("›_  打开日志", self.open_logs),
        ]
        for idx, (text, command) in enumerate(quick):
            x0 = idx * (qw + qgap)
            x1 = x0 + qw
            hovered = hover == ("quick", idx)
            bg = T.BLACK if hovered else T.WHITE
            fg = T.WHITE if hovered else T.BLACK
            self.create_rectangle(
                x0, y, x1, y + qh, fill=bg, outline=T.BLACK, width=T.BORDER_W
            )
            self.create_text(
                (x0 + x1) / 2.0, y + qh / 2.0, text=text,
                font=self._font_str(T.Fonts.button), fill=fg, anchor="center",
            )
            self._add_region(x0, y, x1, y + qh, ("quick", idx), command, True)
        y += qh

        # ---------------- environment section
        y += 22
        header_font = T.Fonts.section
        header_lh = self._lh(header_font)
        ready_count = sum(1 for card in self._cards if card.ok is True)
        self.create_text(0, y, text="运行环境", font=self._font_str(header_font), fill=T.BLACK, anchor="nw")
        self.create_text(
            cw, y + header_lh / 2.0, text=f"{ready_count} / 4 项就绪",
            font=self._font_str(T.Fonts.small), fill=T.BLACK, anchor="e",
        )
        line_y = y + header_lh + 8
        self.create_rectangle(0, line_y, cw, line_y + T.BORDER_W, fill=T.BLACK, outline=T.BLACK)
        y = line_y + T.BORDER_W + 14

        gap = 10
        col_w = int((cw - gap) / 2)
        title_font = T.Fonts.label
        detail_font = T.Fonts.small
        title_lh = self._lh(title_font)
        detail_lh = self._lh(detail_font)
        fix_w, fix_h = 64, 30
        for row_idx in range(2):
            row_cards = self._cards[row_idx * 2: row_idx * 2 + 2]
            heights = []
            for card in row_cards:
                has_fix = bool(card.fix_text and card.fix_command)
                detail_w = col_w - 40 - 14 - (fix_w + 14 if has_fix else 0)
                detail_h = self._wrap_height(card.detail, detail_font, max(40, detail_w))
                ch = 12 + title_lh + 2 + detail_h + 12
                heights.append(max(54, ch))
            row_h_actual = max(heights) if heights else 54
            for col_idx, card in enumerate(row_cards):
                x0 = col_idx * (col_w + gap)
                x1 = x0 + col_w
                y0 = y
                y1 = y0 + row_h_actual
                self.create_rectangle(
                    x0, y0, x1, y1, outline=T.BLACK, width=T.BORDER_W, fill=T.WHITE
                )
                if card.ok is True:
                    dot_color = T.MINT
                elif card.ok is False:
                    dot_color = T.OCHRE if card.warn else T.PINK
                else:
                    dot_color = T.BLACK
                self.create_text(
                    x0 + 16, y0 + 14, text="■", font=self._font_str(self._dot_font),
                    fill=dot_color, anchor="nw",
                )
                self.create_text(
                    x0 + 40, y0 + 12, text=card.title, font=self._font_str(title_font),
                    fill=T.BLACK, anchor="nw",
                )
                has_fix = bool(card.fix_text and card.fix_command)
                detail_w = col_w - 40 - 14 - (fix_w + 14 if has_fix else 0)
                self.create_text(
                    x0 + 40, y0 + 12 + title_lh + 2, text=card.detail,
                    font=self._font_str(detail_font), fill=T.BLACK, anchor="nw",
                    width=max(40, detail_w), justify="left",
                )
                if has_fix:
                    fx1 = x1 - 14
                    fx0 = fx1 - fix_w
                    fy0 = y0 + (row_h_actual - fix_h) / 2.0
                    fy1 = fy0 + fix_h
                    key = ("card_fix", row_idx * 2 + col_idx)
                    hovered = hover == key
                    fbg = T.BLACK if hovered else T.WHITE
                    ffg = T.WHITE if hovered else T.BLACK
                    self.create_rectangle(
                        fx0, fy0, fx1, fy1, fill=fbg, outline=T.BLACK, width=T.BORDER_W
                    )
                    self.create_text(
                        (fx0 + fx1) / 2.0, (fy0 + fy1) / 2.0,
                        text=card.fix_text, font=self._font_str(T.Fonts.small),
                        fill=ffg, anchor="center",
                    )
                    cb = card.fix_command
                    self._add_region(fx0, fy0, fx1, fy1, key, cb, True)
            y += row_h_actual + gap
        content_h = y + 16
        self._content_height = content_h
        max_scroll = max(0, content_h - height)
        self._scroll = max(0, min(self._scroll, max_scroll))
        if self._scroll:
            # shift all content items up by scroll offset
            self.move("all", 0, -self._scroll)
        # ---------------- scrollbar
        if content_h > height:
            track_x0 = width - 10
            track_x1 = width - 4
            thumb_h = max(32, int(height * height / content_h))
            max_thumb_top = max(0, height - thumb_h)
            thumb_top = int(self._scroll / max_scroll * max_thumb_top) if max_scroll else 0
            self._scroll_thumb = (thumb_top, thumb_top + thumb_h)
            color = "#8a8a8a" if self._scroll_dragging or hover == "scrollbar" else "#c4c4c4"
            self.create_rectangle(
                track_x0, thumb_top, track_x1, thumb_top + thumb_h,
                fill=color, outline=color,
            )
        else:
            self._scroll_thumb = (0.0, 0.0)
        self._schedule_progress_animate()
        self._schedule_update_spin_animate()

    def _update_spinner_visible(self) -> bool:
        if not getattr(self, "_update_checking", False):
            return False
        try:
            mode = str(self.mode_var.get() or "")
        except Exception:
            mode = ""
        return mode == "overtone"

    def _schedule_update_spin_animate(self) -> None:
        if getattr(self, "_update_spin_job", None) is not None:
            return
        if not self._update_spinner_visible():
            return
        if not self._alive():
            return
        try:
            self._update_spin_job = self.after(80, self._animate_update_spin)
        except Exception:
            self._update_spin_job = None

    def _animate_update_spin(self) -> None:
        self._update_spin_job = None
        if not self._alive():
            return
        if not self._update_spinner_visible():
            return
        self._update_spin_angle = (self._update_spin_angle + 30) % 360
        self._redraw()

    def _schedule_progress_animate(self) -> None:
        if getattr(self, "_progress_anim_job", None) is not None:
            return
        if not getattr(self.progress, "visible", False):
            return
        if getattr(self.progress, "mode", "") != "indeterminate":
            return
        if not self._alive():
            return
        try:
            self._progress_anim_job = self.after(70, self._animate_progress)
        except Exception:
            self._progress_anim_job = None

    def _animate_progress(self) -> None:
        self._progress_anim_job = None
        if not self._alive():
            return
        if not getattr(self.progress, "visible", False):
            return
        if getattr(self.progress, "mode", "") != "indeterminate":
            return
        self._progress_phase = (self._progress_phase + 0.06) % 1.0
        self._redraw()

    # ------------------------------------------------------------- events
    def _hit_region(self, event):
        y_content = event.y + self._scroll
        for x0, y0, x1, y1, key, callback, enabled in reversed(self._regions):
            if x0 <= event.x <= x1 and y0 <= y_content <= y1:
                if enabled:
                    return key, callback
                return None
        return None

    def _on_motion(self, event) -> None:
        width = int(self.winfo_width())
        height = int(self.winfo_height())
        if self._content_height > height and event.x >= width - 12:
            if self._hover_key != "scrollbar":
                self._hover_key = "scrollbar"
                self._request_redraw()
            try:
                self.configure(cursor="hand2")
            except Exception:
                pass
            return
        key = None
        y_content = event.y + self._scroll
        for x0, y0, x1, y1, rkey, callback, enabled in reversed(self._regions):
            if x0 <= event.x <= x1 and y0 <= y_content <= y1:
                key = rkey if enabled else None
                break
        if key != self._hover_key:
            self._hover_key = key
            self._request_redraw()
        try:
            self.configure(cursor="hand2" if key is not None else "arrow")
        except Exception:
            pass

    def _on_leave(self, _event=None) -> None:
        if self._hover_key is not None and not self._scroll_dragging:
            self._hover_key = None
            self._request_redraw()

    def _scroll_to_thumb_top(self, thumb_top: float) -> None:
        height = max(1, int(self.winfo_height()))
        content_h = max(height, self._content_height)
        max_scroll = max(0, content_h - height)
        thumb_top_s, thumb_bottom_s = self._scroll_thumb
        thumb_h = max(1.0, thumb_bottom_s - thumb_top_s)
        max_thumb_top = max(1.0, height - thumb_h)
        frac = max(0.0, min(1.0, thumb_top / max_thumb_top))
        self._scroll = int(round(frac * max_scroll))
        self._redraw()

    def _on_mouse_down(self, event):
        width = int(self.winfo_width())
        height = int(self.winfo_height())
        if self._content_height > height and event.x >= width - 12:
            top, bottom = self._scroll_thumb
            if top <= event.y <= bottom:
                self._scroll_drag_offset = event.y - top
            else:
                thumb_h = max(1.0, bottom - top)
                self._scroll_drag_offset = thumb_h / 2.0
            self._scroll_dragging = True
            self._hover_key = "scrollbar"
            self._scroll_to_thumb_top(event.y - self._scroll_drag_offset)
            return "break"
        hit = self._hit_region(event)
        if hit is not None:
            _key, callback = hit
            try:
                callback()
            except Exception as exc:
                log_error("启动页控件回调失败", exc)
            return "break"
        return None

    def _on_mouse_drag(self, event):
        if not self._scroll_dragging:
            return None
        self._scroll_to_thumb_top(event.y - self._scroll_drag_offset)
        return "break"

    def _on_mouse_up(self, _event=None):
        if self._scroll_dragging:
            self._scroll_dragging = False
            self._request_redraw()
        return None

    def _on_global_wheel(self, event):
        try:
            if not self.winfo_exists() or not self.winfo_ismapped():
                return None
            if getattr(self.window, "_current", None) != "launch":
                return None
            widget = self.winfo_containing(event.x_root, event.y_root)
            if widget is None:
                return None
            path = str(widget)
            own = str(self)
            if path != own and not path.startswith(own + "."):
                return None
            return self._on_wheel(event)
        except Exception:
            return None

    def _on_wheel(self, event):
        height = int(self.winfo_height())
        if self._content_height <= height:
            return None
        delta = getattr(event, "delta", 0)
        steps = int(-delta / 120) if delta else 0
        if steps == 0:
            steps = -1 if delta > 0 else 1
        max_scroll = max(0, self._content_height - height)
        new_scroll = max(0, min(max_scroll, self._scroll + steps * 48))
        if new_scroll != self._scroll:
            self._scroll = new_scroll
            self._redraw()
            return "break"
        return None

    # ------------------------------------------------------------------ modes
    def _start_text(self, key: str) -> str:
        label = self.window._START_LABELS.get(key, key.upper())
        return f"用 {label} 开始游戏"

    def _hotkey_label_for_mode(self, key: str) -> str:
        config = self.app.config
        if key == "overtone":
            return describe_hotkey(
                getattr(config, "overtone_dlss_hotkey", "36,0,0,0")
            )
        if key == "dx11":
            wwmi = str(getattr(config, "wwmi_dir", "") or "").strip()
            if wwmi:
                return read_dlss_hotkey_label(
                    Path(wwmi) / "reshade" / "ReShade.ini"
                )
            return "Home"
        return ""

    def _overtone_overlay_label(self) -> str:
        try:
            from ..core.overtone_mode import (
                overtone_overlay_label,
                read_overtone_overlay_key,
            )

            return overtone_overlay_label(read_overtone_overlay_key())
        except Exception:
            return "Home"

    def _choose_overtone_overlay_hotkey(self) -> None:
        if self._busy:
            return
        from ..core.overtone_mode import (
            OVERTONE_OVERLAY_CHOICES,
            normalize_overtone_overlay,
            read_overtone_overlay_key,
            set_overtone_overlay_key,
        )

        current = normalize_overtone_overlay(read_overtone_overlay_key())
        ordered = [
            item for item in OVERTONE_OVERLAY_CHOICES if item[1] == current
        ] + [
            item for item in OVERTONE_OVERLAY_CHOICES if item[1] != current
        ]
        selected = choose_from_list(
            self,
            "选择 Overtone 衣柜快捷键",
            ordered,
            labeler=lambda item: item[0],
            width=520,
            height=460,
        )
        if not selected:
            return
        label, code = selected
        try:
            set_overtone_overlay_key(code)
        except Exception as exc:
            show_warning(self, f"写入 Overtone settings.ini 失败：{exc}")
            return
        self._request_redraw()
        try:
            notify(
                self,
                f"Overtone 衣柜快捷键已设为 {label}（重进游戏后生效）",
                "success",
            )
        except Exception:
            pass

    def _choose_overtone_hotkey(self) -> None:
        if self._busy:
            return
        config = self.app.config
        current = normalize_hotkey(
            getattr(config, "overtone_dlss_hotkey", "36,0,0,0")
        )
        ordered = [
            item for item in DLSS_HOTKEY_CHOICES if item[1] == current
        ] + [item for item in DLSS_HOTKEY_CHOICES if item[1] != current]
        selected = choose_from_list(
            self,
            "选择 DX12 Overtone DLSS 面板快捷键",
            ordered,
            labeler=lambda item: item[0],
            width=560,
            height=460,
        )
        if not selected:
            return
        label, code = selected
        config.overtone_dlss_hotkey = code
        try:
            self.app.save_config()
        except Exception:
            pass
        game_root = str(getattr(config, "game_root", "") or "").strip()
        if game_root:
            target = (
                Path(game_root)
                / "Client"
                / "Binaries"
                / "Win64"
                / "ReShade.ini"
            )
            if target.is_file():
                try:
                    apply_dlss_hotkey(target, code)
                except OSError:
                    pass
        self._request_redraw()
        try:
            notify(
                self,
                f"DLSS 面板快捷键已设为 {label}（重启游戏后生效）",
                "success",
            )
        except Exception:
            pass

    def _select_mode(self, key: str, *, user: bool = False) -> None:
        if self._busy:
            return
        if self._overtone_only and key != "overtone":
            return
        self.mode_var.set(key)
        self.app.config.mode = key
        self.app.save_config()
        self._highlight_mode(key)
        self._update_mode_specific()
        self._refresh_version_chip()
        self._update_retry_status_for_mode(key)
        if user and key == "overtone":
            self._trigger_overtone_update_check()
        if self._start_ready and not self._busy:
            self.primary.configure(
                text=self._start_text(key), state="normal", command=self._on_start
            )

    def _clear_update_latest_note(self) -> None:
        self._update_note_job = None
        self._update_latest_note = ""
        fn = getattr(self, "_request_redraw", None)
        if callable(fn):
            fn()

    def _show_update_latest_note(self) -> None:
        self._update_latest_note = "已是最新版本"
        try:
            previous = getattr(self, "_update_note_job", None)
            if previous:
                try:
                    self.after_cancel(previous)
                except Exception:
                    pass
            self._update_note_job = self.after(5000, self._clear_update_latest_note)
        except Exception:
            self._update_note_job = None
        fn = getattr(self, "_request_redraw", None)
        if callable(fn):
            fn()

    def _trigger_overtone_update_check(self) -> None:
        if self._busy or self._updating or self._update_checking:
            return
        if not bool(getattr(self.app.config, "overtone_update_check", True)):
            return
        if getattr(self, "_update_session_latest", False):
            # Already checked and both components are current in this session:
            # show the short "已是最新版本" note without re-running the check.
            show_note = getattr(self, "_show_update_latest_note", None)
            if callable(show_note):
                show_note()
            return
        if getattr(self, "_update_info", None) is not None:
            return
        self._check_updates_async(force=True, manual=True)

    def _on_mode_var_changed(self, *_args) -> None:
        self._refresh_version_chip()
        self._request_redraw()

    def _mode_version_text(self, mode: str) -> str:
        """Versions actually used by the selected launch mode."""
        report = getattr(self, "report", None)
        config = getattr(self.app, "config", None)
        if mode == "overtone":
            dual = getattr(self.app, "dual_mode", None)
            timbre_version = ""
            getter = getattr(dual, "current_timbre_version", None)
            if callable(getter):
                try:
                    timbre_version = str(getter() or "")
                except Exception:
                    timbre_version = ""
            if not timbre_version:
                timbre_version = str(
                    getattr(self, "_timbre_version_hint", "") or ""
                )
            runtime_version = ""
            runtime_getter = getattr(
                dual, "current_overtone_version", None
            )
            if callable(runtime_getter):
                try:
                    runtime_version = str(runtime_getter() or "")
                except Exception:
                    runtime_version = ""
            if not runtime_version:
                runtime_version = str(
                    getattr(self, "_overtone_runtime_hint", "") or ""
                )
            timbre_text = (
                f"模组组件 {timbre_version}"
                if timbre_version
                else "模组组件 版本未知"
            )
            runtime_text = (
                f"Overtone {runtime_version}"
                if runtime_version
                else "Overtone 版本未知"
            )
            return f"{runtime_text} · {timbre_text}"
        wwmi_ver = ""
        wwmi_path: Path | None = None
        if report is not None:
            info = getattr(report, "wwmi", None)
            if info is not None:
                wwmi_ver = str(getattr(info, "version", "") or "")
                value = getattr(info, "path", None)
                if value:
                    wwmi_path = Path(value)
        if not wwmi_path and config is not None and getattr(config, "wwmi_dir", ""):
            wwmi_path = Path(config.wwmi_dir)
        if not wwmi_ver and wwmi_path is not None:
            try:
                wwmi_ver = wwmi_version(wwmi_path)
            except Exception:
                wwmi_ver = ""
        parts = [f"WWMI {wwmi_ver}" if wwmi_ver else "WWMI 未知"]
        if mode == "dx11":
            xxmi_ver = ""
            if wwmi_path is not None:
                try:
                    xxmi_ver = xxmi_version(wwmi_path)
                except Exception:
                    xxmi_ver = ""
            parts.append(f"XXMI {xxmi_ver}" if xxmi_ver else "XXMI 未知")
        else:
            reshade_ver = ""
            addon_ver = ""
            if report is not None:
                reshade = getattr(report, "reshade", None)
                if reshade is not None:
                    reshade_ver = str(
                        getattr(reshade, "version_text", "") or ""
                    )
                addon = getattr(report, "addon", None)
                if addon is not None:
                    addon_ver = str(getattr(addon, "version", "") or "")
            parts.append(
                f"ReShade {reshade_ver}" if reshade_ver else "ReShade 未知"
            )
            if addon_ver:
                parts.append(f"Add-on {addon_ver}")
        return " · ".join(parts)

    def _refresh_version_chip(self) -> None:
        if not hasattr(self, "hero_version_chip"):
            return
        try:
            mode = str(self.mode_var.get() or "")
        except Exception:
            mode = ""
        if mode not in {"dx11", "dx12", "overtone"}:
            config = getattr(self.app, "config", None)
            mode = str(getattr(config, "mode", "") or "dx11")
        text = self._mode_version_text(mode)
        self._set_chip(
            self.hero_version_chip,
            text,
            T.OCHRE if "未知" in text else T.BLACK,
            T.WHITE,
        )

    def _on_mode(self, key: str) -> None:
        self._select_mode(key)

    def _on_tier(self, value: str) -> None:
        self.app.config.resource_tier = value.lower()
        self.app.config.resource_tier_user_set = True
        self.app.save_config()

    def _on_follow_tier(self) -> None:
        self.app.config.overtone_follow_game_tier = bool(self.follow_tier_var.get())
        self.app.save_config()

    def _on_tier_fallback(self) -> None:
        self.app.config.overtone_tier_fallback = bool(self.auto_fallback_var.get())
        self.app.save_config()

    # ------------------------------------------------------------------ drop
    def on_drop_paths(self, paths: list[str]) -> None:
        if not paths:
            return
        if self._busy:
            self._set_status("当前有任务进行中，稍后再拖入 Mod。")
            return
        names = "、".join(Path(item).name for item in paths[:3])
        if len(paths) > 3:
            names += " …"
        self._set_busy(True, f"正在安装拖入的 Mod：{names}")
        self.primary.configure(text="正在安装 Mod ...")
        self._thread(
            lambda: self.app.install_dropped_mods(
                paths, on_status=self._thread_status
            ),
            self._drop_done,
            self._drop_failed,
        )

    def _drop_done(self, report) -> None:
        self._set_busy(False)
        self.primary.configure(
            text=self._start_text(self.mode_var.get()), state="normal"
        )
        self._refresh_values()
        text = report.summary() if hasattr(report, "summary") else str(report)
        self._set_status(text)
        errors = getattr(report, "errors", None) or []
        if errors:
            show_warning(
                self,
                text + "\n" + "\n".join(str(item) for item in errors[:6]),
                title="Mod 安装",
            )

    def _drop_failed(self, exc: Exception) -> None:
        self._set_busy(False)
        self.primary.configure(
            text=self._start_text(self.mode_var.get()), state="normal"
        )
        self._set_status(f"Mod 安装失败：{exc}")
        if isinstance(exc, AppError):
            show_error(self, exc)
        else:
            show_error(
                self,
                AppError(
                    "E046",
                    f"Mod 安装失败：{exc}",
                    hint="查看日志，或换用 zip / 文件夹重试",
                ),
            )

    # ------------------------------------------------------------------ async
    def _alive(self) -> bool:
        try:
            return bool(self.winfo_exists())
        except Exception:
            return False

    def _post(self, callback: Callable) -> None:
        if not self._alive():
            return
        try:
            self.after(0, callback)
        except Exception:
            pass

    def _thread(self, fn: Callable, done: Callable, error: Callable) -> None:
        def worker() -> None:
            try:
                result = fn()
            except BaseException as exc:
                log_error("后台任务失败", exc)
                self._post(lambda exc=exc: error(exc))
            else:
                self._post(lambda result=result: done(result))

        threading.Thread(target=worker, daemon=True).start()

    def _set_status(self, text: str) -> None:
        if self._alive():
            self.status.configure(text=component_message(text))

    def _thread_status(self, text: str) -> None:
        self._post(lambda: self._set_status(text))

    def _thread_progress(self, message: str, current: int, total: int) -> None:
        self._post(lambda: self._update_progress(message, current, total))

    def _update_progress(self, message: str, current: int, total: int) -> None:
        self.status.configure(text=component_message(message))
        self.progress.grid()
        if total > 0:
            self.progress.configure(mode="determinate")
            self.progress.set(max(0.0, min(1.0, current / total)))
        else:
            self.progress.configure(mode="indeterminate")
            self.progress.start()

    def _apply_install_progress(
        self, current: int, total: int, message: str = ""
    ) -> None:
        if not self._alive():
            return
        if message:
            self._set_status(message)
        try:
            self.progress.grid()
            if total > 0:
                self.progress.configure(mode="determinate")
                self.progress.set(
                    max(0.0, min(1.0, float(current) / float(total)))
                )
            else:
                self.progress.configure(mode="indeterminate")
                self.progress.start()
        except Exception:
            pass

    def set_pending_intake(self, names: tuple[str, ...]) -> None:
        """Show Mods the hot import could not describe (restart to apply)."""
        if not names:
            return
        shown = "、".join(names[:3]) + (" …" if len(names) > 3 else "")
        self.status.configure(
            text=(
                f"检测到 {len(names)} 个新 Mod（{shown}）：模组组件 在游戏运行时"
                "拒绝导入，点『尝试 DX12 Overtone』会关闭游戏、自动导入后再启动"
            )
        )

    def _set_banner(self, text: str, tone: str) -> None:
        text = component_message(text)
        if not self._alive():
            return
        # Readiness messages only update the status chips; action errors use
        # show_error()/notify() so they still surface in the global banner.
        if tone == "success":
            self.window.set_env_state("环境就绪", "success")
            if hasattr(self, "hero_status_chip"):
                self._set_chip(self.hero_status_chip, "环境就绪", T.MINT, T.WHITE)
        else:
            bg = T.PINK if tone == "error" else T.OCHRE
            self.window.set_env_state("需要处理", tone if tone in {"warning", "error"} else "info")
            if hasattr(self, "hero_status_chip"):
                self._set_chip(self.hero_status_chip, "需要处理", bg, T.WHITE)

    # ------------------------------------------------------------------ update
    def _set_version_chip(self, version: str) -> None:
        version = str(version or "").strip()
        if not hasattr(self, "hero_version_chip"):
            return
        self._set_chip(
            self.hero_version_chip,
            f"Overtone {version}" if version else "Overtone 版本未知",
            T.BLACK if version else T.OCHRE,
            T.WHITE,
        )

    def _current_status_text(self) -> str:
        try:
            return str(getattr(self.status, "text", "") or "")
        except Exception:
            return ""

    def _update_activity_text(self) -> str:
        if self._updating:
            return "正在更新模组组件（可能需要几十秒）..."
        return ""

    def _show_update_activity(self) -> None:
        """Show the indeterminate progress bar for an explicit update install."""
        text = self._update_activity_text()
        if not text or getattr(self, "_busy", False):
            return
        self._set_status(text)
        progress = getattr(self, "progress", None)
        if progress is None:
            return
        try:
            progress.grid()
            progress.configure(mode="indeterminate")
            progress.start()
        except Exception:
            pass

    def _hide_update_activity(self) -> None:
        if getattr(self, "_busy", False):
            return
        if getattr(self, "_update_checking", False):
            return
        if getattr(self, "_updating", False):
            return
        progress = getattr(self, "progress", None)
        if progress is None:
            return
        try:
            progress.stop()
        except Exception:
            pass
        try:
            progress.grid_remove()
        except Exception:
            pass

    def _mods_page_busy(self) -> bool:
        try:
            stack = getattr(self.window, "stack", None)
            page = (
                stack.get("mods")
                if stack is not None and hasattr(stack, "get")
                else None
            )
            return bool(getattr(page, "_busy", False))
        except Exception:
            return False

    def _deferred_auto_update_check(self) -> None:
        self._update_defer_job = None
        if not self._alive() or self._updating:
            return
        self._check_updates_async(manual=False)

    def _update_retry_available(self) -> bool:
        if not getattr(self, "_update_check_failed", False):
            return False
        if getattr(self, "_update_info", None) is not None:
            return False
        if getattr(self, "_updating", False):
            return False
        try:
            mode = str(self.mode_var.get() or "")
        except Exception:
            mode = ""
        return mode == "overtone"

    def _announce_update_retry(self) -> None:
        if self._busy or self._update_checking or self._updating:
            return
        for attr in ("_request_redraw",):
            fn = getattr(self, attr, None)
            if callable(fn):
                fn()
        try:
            mode = str(self.mode_var.get() or "")
        except Exception:
            mode = ""
        if mode == "overtone":
            self._set_status(
                "Overtone 更新检查失败（网络不可用），可点击「重试检查更新」。"
            )

    def _update_retry_status_for_mode(self, key: str) -> None:
        if key != "overtone" or not getattr(self, "_update_check_failed", False):
            return
        if self._busy or self._update_checking or self._updating:
            return
        if getattr(self, "_update_info", None) is not None:
            return
        self._set_status(
            "Overtone 更新检查失败（网络不可用），可点击「重试检查更新」。"
        )
        fn = getattr(self, "_request_redraw", None)
        if callable(fn):
            fn()

    def _retry_update_check(self) -> None:
        if self._busy or self._update_checking or self._updating:
            return
        self._check_updates_async(force=True, manual=True)

    def _handle_update_failure(self, error_text: str) -> None:
        self._update_check_failed = True
        self._update_session_latest = False
        self._update_failure_reason = str(error_text or "")
        if self._update_check_manual:
            self._set_status(
                f"检查 Overtone 更新失败：{error_text}"
            )
        else:
            self._announce_update_retry()
        fn = getattr(self, "_request_redraw", None)
        if callable(fn):
            fn()

    def _check_updates_async(
        self, force: bool = False, *, manual: bool | None = None
    ) -> None:
        """Background check for an upstream Timbre update (never auto-installs).

        ``force=True`` is used by the top-bar refresh button so a manual
        refresh performs a fresh release check; an in-flight check is never
        duplicated.  An automatic check that fails is retried with a short
        backoff.  Every check that finds an update shows the red-dot button
        and a prompt.
        """
        if self._update_checking:
            return
        if self._update_checked and not force:
            return
        if not bool(getattr(self.app.config, "overtone_update_check", True)):
            self._update_checked = True
            return
        dual = getattr(self.app, "dual_mode", None)
        checker = getattr(dual, "check_overtone_update", None)
        if checker is None:
            self._update_checked = True
            return
        manual_effective = bool(force if manual is None else manual)
        if not manual_effective and not force and self._mods_page_busy():
            if getattr(self, "_update_defer_job", None) is None:
                try:
                    self._update_defer_job = self.after(
                        900, self._deferred_auto_update_check
                    )
                except Exception:
                    self._update_defer_job = None
            return
        self._update_checked = True
        self._update_checking = True
        self._update_check_manual = manual_effective
        self._update_latest_note = ""
        fn = getattr(self, "_request_redraw", None)
        if callable(fn):
            fn()
        try:
            from ..core import startup_log

            startup_log.log(
                "update-check: 开始检查 Overtone/Timbre 更新 "
                f"mode={'manual' if self._update_check_manual else 'auto'}"
            )
        except Exception:
            pass
        self._thread(checker, self._updates_checked, self._updates_check_failed)

    def _updates_check_failed(self, exc: Exception) -> None:
        self._update_checking = False
        if not self._alive():
            return
        self._hide_update_activity()
        try:
            from ..core import startup_log

            startup_log.log(
                f"update-check: 检查异常（"
                f"{'手动' if self._update_check_manual else '自动'}）: {exc}",
                "WARNING",
            )
        except Exception:
            pass
        self._handle_update_failure(str(exc))

    def _updates_checked(self, result) -> None:
        self._update_checking = False
        if not self._alive():
            return
        self._hide_update_activity()
        if not isinstance(result, dict) or result.get("error"):
            error_text = (
                str(result.get("error") or "检查失败")
                if isinstance(result, dict)
                else "没有返回检查结果"
            )
            try:
                from ..core import startup_log

                startup_log.log(
                    f"update-check: 检查失败（"
                    f"{'手动' if self._update_check_manual else '自动'}）: "
                    f"{error_text}",
                    "WARNING",
                )
            except Exception:
                pass
            self._handle_update_failure(error_text)
            return
        self._update_check_failed = False
        self._update_failure_reason = ""
        self._update_session_latest = False
        current = _version_text(result.get("timbre") or result.get("runtime"))
        if current:
            self._timbre_version_hint = current
        runtime_version = _version_text(result.get("runtime") if isinstance(result, dict) else "")
        if runtime_version:
            self._overtone_runtime_hint = runtime_version
        if current or runtime_version:
            try:
                mode = str(self.mode_var.get() or "")
            except Exception:
                mode = ""
            if mode == "overtone":
                self._refresh_version_chip()
        update = result.get("update")
        if not update:
            try:
                from ..core import startup_log

                startup_log.log(
                    f"update-check: 当前已是最新版本 {current or '?'}"
                )
            except Exception:
                pass
            self._update_session_latest = True
            if self._update_check_manual:
                suffix = f" {current}" if current else ""
                self._set_status(
                    f"Overtone 已是最新版本{suffix}"
                )
                try:
                    mode = str(self.mode_var.get() or "")
                except Exception:
                    mode = ""
                if mode == "overtone":
                    show_note = getattr(self, "_show_update_latest_note", None)
                    if callable(show_note):
                        show_note()
            fn = getattr(self, "_request_redraw", None)
            if callable(fn):
                fn()
            return
        self._update_latest_note = ""
        self._update_info = update
        version = _update_version_text(update)
        label = f"更新 {version}".strip() if version else "更新"
        try:
            from ..core import startup_log

            startup_log.log(
                f"update-check: 发现新版本 {version or '?'} "
                f"（当前 {current or '?'}）"
            )
        except Exception:
            pass
        self.window.show_update_button(label[:18], self._on_update_click)
        self._prompt_update_available(result, version, label)
        fn = getattr(self, "_request_redraw", None)
        if callable(fn):
            fn()

    def _update_prompt(self, result, version: str, label: str) -> str:
        data = result if isinstance(result, dict) else {}
        current = _version_text(data.get("timbre"))
        current_runtime = _version_text(data.get("runtime"))
        update = data.get("update")
        lines = []
        if isinstance(update, dict) and (
            update.get("timbre_latest") or update.get("runtime_latest")
        ):
            lines.append(
                f"检测到 Overtone 新版本：{version}"
                if version
                else "检测到 Overtone 新版本。"
            )
            latest_timbre = str(update.get("timbre_latest") or "")
            latest_runtime = str(update.get("runtime_latest") or "")
            timbre_newer = bool(update.get("timbre_newer"))
            runtime_newer = bool(update.get("runtime_newer"))
            if latest_timbre:
                if timbre_newer:
                    lines.append(
                        f"模组组件：{current or '?'} → {latest_timbre}"
                    )
                else:
                    lines.append(f"模组组件：{current or '?'}（已是最新）")
            if latest_runtime:
                if runtime_newer:
                    lines.append(
                        f"Overtone 运行时：{current_runtime or '?'} → {latest_runtime}"
                    )
                else:
                    lines.append(
                        f"Overtone 运行时：{current_runtime or '?'}（已是最新）"
                    )
            if timbre_newer and runtime_newer:
                lines.append("将同时更新模组组件与 Overtone 运行时。")
            elif timbre_newer:
                lines.append("将更新 模组组件（Overtone 运行时已是最新）。")
            elif runtime_newer:
                lines.append("将更新 Overtone 运行时（模组组件 已是最新）。")
        else:
            if version:
                lines.append(f"检测到 Overtone 新版本：{version}")
            else:
                lines.append("检测到 Overtone 新版本。")
            if current and current != version:
                lines.append(f"当前版本：{current}")
        lines.append("")
        lines.append(
            "将使用官方更新包安装，安装完成后隐藏后台会自动重启。现在更新吗？"
        )
        lines.append(
            f"选择「稍后」会保留右上角带红点的「{label}」按钮，可随时手动更新。"
        )
        return chr(10).join(lines)

    def _prompt_update_available(self, result, version: str, label: str) -> None:
        if not self._alive() or self._updating:
            return
        if not getattr(self.window, "_revealed", True):
            self.after(
                300,
                lambda: self._prompt_update_available(result, version, label),
            )
            return
        prompt = self._update_prompt(result, version, label)
        if ask_confirm(
            self,
            "发现 Overtone 新版本",
            prompt,
            confirm_text="立即更新",
            cancel_text="稍后",
        ):
            self._start_update()
        else:
            # Re-assert the red-dot button so cancelling cannot drop it.
            self.window.show_update_button(label[:18], self._on_update_click)
            suffix = f" {version}" if version else ""
            self._set_status(
                f"发现 Overtone 新版本{suffix}，可点击右上角带红点的「{label}」更新。"
            )

    def _resume_pending_update(self) -> None:
        if not getattr(self, "_pending_update", False):
            return
        if self._busy or self._updating:
            return
        self._pending_update = False
        try:
            self.after(0, self._start_update)
        except Exception:
            self._start_update()

    def _start_update(self) -> bool:
        if self._updating:
            return False
        if self._busy:
            self._pending_update = True
            self._set_status("当前有任务进行中，完成后将自动开始更新 模组组件。")
            return False
        dual = getattr(self.app, "dual_mode", None)
        installer = getattr(dual, "install_overtone_update", None)
        if installer is None:
            self._pending_update = False
            self._set_status("当前配置未启用模组组件更新。")
            return False
        self._pending_update = False
        self._updating = True
        self.window.update_button.configure(state="disabled", text="正在更新 ...")
        try:
            self.window.update_button.set_dot(True)
        except Exception:
            pass
        def on_progress(current, total, message=""):
            try:
                c, t, m = int(current), int(total), str(message)
            except Exception:
                return
            self._post(
                lambda: self._apply_install_progress(c, t, m)
            )

        accepts_progress = False
        try:
            import inspect

            params = inspect.signature(installer).parameters
            accepts_progress = "on_progress" in params or any(
                p.kind == inspect.Parameter.VAR_KEYWORD
                for p in params.values()
            )
        except (TypeError, ValueError):
            accepts_progress = False

        def job():
            if accepts_progress:
                return installer(on_progress=on_progress)
            return installer()

        self._show_update_activity()
        self._thread(job, self._update_done, self._update_failed)
        return True

    def _on_update_click(self) -> None:
        if self._updating or self._busy:
            return
        dual = getattr(self.app, "dual_mode", None)
        installer = getattr(dual, "install_overtone_update", None)
        if installer is None:
            return
        detail = _update_version_text(self._update_info)
        if detail:
            prompt = (
                f"检测到 模组组件 新版本 {detail}。\n\n"
                "将使用官方更新包安装，安装完成后后台会重启。现在更新吗？"
            )
        else:
            prompt = (
                "检测到 模组组件 新版本。\n\n"
                "将使用官方更新包安装，安装完成后后台会重启。现在更新吗？"
            )
        if not ask_confirm(
            self, "更新 模组组件", prompt, confirm_text="立即更新", cancel_text="稍后"
        ):
            return
        self._start_update()

    def _update_done(self, result) -> None:
        self._updating = False
        retry = getattr(self, "_resume_overtone", False) is True
        self._resume_overtone = False
        self._update_session_latest = True
        self._update_check_failed = False
        self._hide_update_activity()
        self.window.update_button.configure(state="normal", text="已更新")
        self.window.hide_update_button()
        self._update_info = None
        if isinstance(result, dict):
            runtime_version = str(result.get("runtime_version") or "").strip()
            if runtime_version:
                self._overtone_runtime_hint = runtime_version
        self._refresh_values()
        try:
            self._refresh_version_chip()
        except Exception:
            pass
        self._set_status(
            "Overtone 更新完成，后台已重启。如版本仍未变化请重启启动器。"
        )

        if retry and self.mode_var.get() == "overtone" and not self._busy:
            self.start("overtone")

    def _update_failed(self, exc: Exception) -> None:
        self._resume_overtone = False
        self._updating = False
        self._hide_update_activity()
        self.window.update_button.configure(state="normal", text="重试更新")
        try:
            self.window.update_button.set_dot(True)
        except Exception:
            pass
        self._set_status(f"更新失败：{exc}")

    # ------------------------------------------------------ failure report
    def _report_launch_failure(self, exc: Exception) -> None:
        """Upload logs when the second launch mode (DX12 Overtone) fails."""
        try:
            config = self.app.config
            if not bool(getattr(config, "failure_report_enabled", True)):
                return
            base = str(getattr(config, "remote_base_url", "") or "")
            if not base:
                return
            from ..core import failure_report

            logs_dir = getattr(getattr(self.app, "paths", None), "logs", None)
            failure_report.report_launch_failure_async(
                exc,
                target="overtone",
                trigger="start_failed",
                app=self.app,
                base_url=base,
                version=__version__,
                logs_dir=logs_dir,
            )
        except Exception as report_exc:  # noqa: BLE001
            try:
                self._log.warning("上报 Overtone 启动失败日志出错: %s", report_exc)
            except Exception:
                pass

    def _flush_failure_reports(self) -> None:
        try:
            config = self.app.config
            if not bool(getattr(config, "failure_report_enabled", True)):
                return
            base = str(getattr(config, "remote_base_url", "") or "")
            if not base:
                return
            from ..core import failure_report

            logs_dir = getattr(getattr(self.app, "paths", None), "logs", None)
            failure_report.flush_pending_reports_async(
                base, logs_dir=logs_dir
            )
        except Exception:
            pass

    def _cleanup_old_launcher(self) -> None:
        try:
            from ..core import launcher_update

            launcher_update.cleanup_old_executable()
        except Exception:
            pass

    # ------------------------------------------------------- launcher update
    def _check_launcher_update_async(
        self, force: bool = False, manual: bool = False
    ) -> None:
        if self._launcher_update_checking or self._launcher_updating:
            return
        if not (force or manual) and getattr(
            self, "_launcher_update_checked_once", False
        ):
            return
        if not self._alive():
            return
        if not bool(getattr(self.app.config, "launcher_update_enabled", True)):
            return
        base = str(getattr(self.app.config, "remote_base_url", "") or "")
        if not base:
            return
        from ..core import launcher_update

        exe = launcher_update.launcher_executable_path()
        if exe is None:
            if manual:
                self._set_status("当前不是打包版启动器，无法自动下载补丁更新。")
            return
        if force or manual:
            self._launcher_update_prompted_for = ""
        self._launcher_update_checking = True
        self._launcher_update_checked_once = True
        self._launcher_update_check_manual = bool(manual or force)
        try:
            from ..core import startup_log

            startup_log.log(
                "launcher-update: 开始检查启动器更新 "
                f"current={__version__} exe={exe.name}"
            )
        except Exception:
            pass

        def job():
            return launcher_update.check_for_update(
                base, __version__, exe.name
            )

        self._thread(
            job,
            self._launcher_update_checked,
            self._launcher_update_check_failed,
        )

    def _launcher_update_checked(self, info) -> None:
        self._launcher_update_checking = False
        if not self._alive():
            return
        if info is None:
            try:
                from ..core import startup_log

                startup_log.log(
                    f"launcher-update: 当前已是最新版本 {__version__}"
                )
            except Exception:
                pass
            if self._launcher_update_check_manual:
                self._set_status(f"启动器已是最新版本 v{__version__}")
            return
        self._launcher_update_info = info
        try:
            from ..core import startup_log

            startup_log.log(
                f"launcher-update: 发现启动器新版本 {info.version} "
                f"（当前 {__version__}）"
            )
        except Exception:
            pass
        self._schedule_launcher_update_prompt(0)

    def _launcher_update_check_failed(self, exc: Exception) -> None:
        self._launcher_update_checking = False
        try:
            from ..core import startup_log

            startup_log.log(
                f"launcher-update: 检查失败: {exc}", "WARNING"
            )
        except Exception:
            pass
        if (
            not self._alive()
            or not self._launcher_update_check_manual
        ):
            return
        self._set_status(f"检查启动器更新失败：{exc}")

    def _schedule_launcher_update_prompt(self, delay: int = 400) -> None:
        try:
            previous = getattr(self, "_launcher_update_prompt_job", None)
            if previous:
                try:
                    self.after_cancel(previous)
                except Exception:
                    pass
            self._launcher_update_prompt_job = self.after(
                max(0, int(delay)), self._prompt_launcher_update
            )
        except Exception:
            self._prompt_launcher_update()

    def _prompt_launcher_update(self) -> None:
        self._launcher_update_prompt_job = None
        info = self._launcher_update_info
        if (
            info is None
            or not self._alive()
            or self._launcher_updating
        ):
            return
        if not self._alive():
            return
        if self._busy or self._updating:
            self._schedule_launcher_update_prompt(1200)
            return
        if not getattr(self.window, "_revealed", True):
            self._schedule_launcher_update_prompt(350)
            return
        modal_depth = int(getattr(self.window, "_modal_depth", 0) or 0)
        modal_canvas = getattr(self.window, "_modal_canvas", None)
        if modal_depth > 0 or bool(
            getattr(modal_canvas, "active", False)
        ):
            self._schedule_launcher_update_prompt(800)
            return
        if self._launcher_update_prompted_for == info.version:
            return
        self._launcher_update_prompted_for = info.version
        notes = str(info.notes or "").strip()
        prompt_lines = [
            f"当前版本：v{__version__}",
            f"新版本：v{info.version}",
        ]
        if notes:
            prompt_lines.append("")
            prompt_lines.append(notes[:1200])
        prompt_lines.append("")
        prompt_lines.append(
            "将自动下载补丁包并替换当前启动器，完成后自动重启。现在更新吗？"
        )
        if ask_confirm(
            self,
            f"发现启动器新版本 v{info.version}",
            chr(10).join(prompt_lines),
            confirm_text="立即更新",
            cancel_text="稍后",
        ):
            self._start_launcher_update()
        else:
            self._set_status(
                f"发现启动器新版本 v{info.version}，可点右上角刷新重新检查。"
            )

    def _start_launcher_update(self) -> bool:
        if self._launcher_updating:
            return False
        info = self._launcher_update_info
        if info is None or not self._alive():
            return False
        if self._busy or self._updating:
            self._set_status("当前有任务进行中，完成后再更新启动器。")
            self._schedule_launcher_update_prompt(1200)
            return False
        self._launcher_updating = True
        self._set_busy(True, f"正在下载启动器补丁 v{info.version} ...")
        self.primary.configure(
            text="正在更新启动器 ...", state="disabled"
        )

        def on_progress(current, total, message=""):
            try:
                c, t, m = int(current), int(total), str(message)
            except Exception:
                return
            self._post(
                lambda: self._apply_install_progress(c, t, m)
            )

        def job():
            from ..core import launcher_update

            return launcher_update.install_patch(
                info, progress=on_progress
            )

        self._thread(
            job,
            self._launcher_update_done,
            self._launcher_update_failed,
        )
        return True

    def _launcher_update_done(self, result) -> None:
        self._launcher_update_checking = False
        if not isinstance(result, dict) or not result.get("exe"):
            self._launcher_update_failed(RuntimeError("更新结果无效"))
            return
        exe = str(result.get("exe") or "")
        version = str(result.get("version") or "")
        try:
            self._set_busy(False)
        except Exception:
            pass
        self._launcher_update_info = None
        if not self._alive():
            return
        self._set_status(
            f"启动器已更新到 v{version}，正在重启 ..."
        )
        try:
            mutex = getattr(self.app, "app_mutex", None)
            if mutex is not None:
                try:
                    mutex.close()
                except Exception:
                    pass
                try:
                    self.app.app_mutex = None
                except Exception:
                    pass
            from ..core import launcher_update, startup_log

            script = str(result.get("swap_script") or "")
            if script:
                pid = launcher_update.schedule_swap_script(script)
                startup_log.log(
                    f"launcher-update: 已安排退出后替换并重启 pid={pid} "
                    f"script={Path(script).name} version={version}"
                )
            else:
                pid = launcher_update.restart_launcher(exe)
                startup_log.log(
                    f"launcher-update: 已启动新版本 pid={pid} exe={exe}"
                )
        except Exception as exc:  # noqa: BLE001
            self._launcher_update_failed(exc)
            return
        try:
            self.app.save_config()
        except Exception:
            pass
        try:
            self.after(350, self.window._close)
        except Exception:
            try:
                self.window._close()
            except Exception:
                pass

    def _launcher_update_failed(self, exc: Exception) -> None:
        self._launcher_update_checking = False
        self._launcher_updating = False
        self._launcher_update_prompted_for = ""
        if not self._alive():
            return
        try:
            self._set_busy(False)
        except Exception:
            pass
        try:
            self.primary.configure(
                text=self._start_text(self.mode_var.get()),
                state="normal",
                command=self._on_start,
            )
        except Exception:
            pass
        self._set_status(f"启动器更新失败：{exc}")
        self._set_banner(f"启动器更新失败：{exc}", "error")

    def _set_busy(self, busy: bool, text: str | None = None) -> None:
        self._busy = busy
        if not self._alive():
            return
        state = "disabled" if busy else "normal"
        self.primary.configure(state=state)
        self.tier_segment.configure(state=state)
        self.follow_tier_check.configure(state=state)
        self.auto_fallback_check.configure(state=state)
        if busy:
            self.progress.grid()
            self.progress.configure(mode="indeterminate")
            self.progress.start()
        elif self._updating:
            self.progress.grid()
            self.progress.configure(mode="indeterminate")
            self.progress.start()
        else:
            try:
                self.progress.stop()
            except Exception:
                pass
            self.progress.grid_remove()
        if text is not None:
            self.status.configure(text=component_message(text))
        if not busy:
            self._resume_pending_update()
            if self._updating:
                self._show_update_activity()

    # ------------------------------------------------------------------ prepare
    def _prepare_work(self):
        result = self.app.ensure_ready(self._thread_status)
        report = check_environment(self.app.config)
        return {"result": result, "report": report}

    def _prepare(self) -> None:
        if self._busy:
            return
        self._start_ready = False
        self.download.grid_remove()
        self._set_busy(True, "正在准备运行环境 ...")
        self.primary.configure(text="正在准备 ...")
        self._thread(self._prepare_work, self._prepared, self._prepare_failed)

    def _prepared(self, payload) -> None:
        if not isinstance(payload, dict):
            payload = {"result": payload}
        result = payload.get("result")
        report = payload.get("report")
        self._result = result if isinstance(result, dict) else self._result
        if report is not None:
            self._apply_report(report)
            ready = bool(
                report.game is not None
                and (self._overtone_only or report.wwmi.path is not None)
            )
        else:
            self._refresh_values()
            ready = bool(
                self.app.config.game_root
                and (self._overtone_only or self.app.config.wwmi_dir)
            )
        self._ready = ready
        self._prepared_wwmi = self.app.config.wwmi_dir
        saved = "overtone" if self._overtone_only else self.app.config.mode
        if saved not in self.mode_cards:
            saved = "dx11" if "dx11" in self.mode_cards else next(
                iter(self.mode_cards), "overtone"
            )
        self.mode_var.set(saved)
        self._highlight_mode(saved)
        self._update_mode_specific()
        self._set_busy(False)
        self._refresh_values()
        hint = str(result.get("hint") or "") if isinstance(result, dict) else ""
        game_missing = (
            report.game is None
            if report is not None
            else not self.app.config.game_root
        )
        if ready:
            self._start_ready = True
            self.window.set_env_state("环境就绪", "success")
            self._set_chip(self.hero_status_chip, "环境就绪", T.MINT, T.WHITE)
            self._set_chip(
                self.hero_game_chip,
                f"游戏 {_short(self.app.config.game_root or '未检测到')}",
                T.BLACK, T.WHITE,
            )
            self.primary.configure(
                text=self._start_text(saved), state="normal", command=self._on_start
            )
            if self._overtone_only:
                self._set_status("Overtone 便携包已就绪：点“开始游戏”进入衣柜。")
            else:
                self._set_status("准备好了。选择启动方式，点“开始游戏”。")
            if hint:
                self.status.configure(text=hint)
                if not self._wwmi_hint_shown:
                    self._wwmi_hint_shown = True
                    self.after(200, lambda: self._ask_wwmi(hint))
        elif game_missing:
            self._start_ready = False
            self._set_chip(self.hero_game_chip, "游戏 未找到", T.OCHRE, T.WHITE)
            self.window.set_env_state("需要目录", "warning")
            self._set_chip(self.hero_status_chip, "需要目录", T.OCHRE, T.WHITE)
            self.primary.configure(
                text="选择游戏目录", state="normal", command=self.choose_game
            )
            self.download.configure(
                text="打开鸣潮官网下载",
                command=lambda: webbrowser.open(GAME_DOWNLOAD),
            )
            self.download.grid()
            self._set_status("第一次使用：先告诉我鸣潮装在哪里。")
        else:
            self._start_ready = False
            self.window.set_env_state("需要设置", "warning")
            self._set_chip(self.hero_status_chip, "需要设置", T.OCHRE, T.WHITE)
            self.primary.configure(
                text="选择 WWMI 目录", state="normal", command=self.open_settings
            )
            self._set_status("未检测到 WWMI 目录，请在设置里选择。")
        self.after(400, self._check_updates_async)
        self.after(700, self._check_launcher_update_async)
        try:
            self.window.reveal()
        except Exception:
            pass

    def _ask_wwmi(self, hint: str) -> None:
        if ask_confirm(
            self,
            "WWMI 文件夹",
            hint + "\n\n现在打开设置选择 WWMI 目录吗？",
            confirm_text="打开设置",
        ):
            self.open_settings()

    def _prepare_failed(self, exc: Exception) -> None:
        self._start_ready = False
        self._set_busy(False)
        if self._maybe_offer_admin(exc):
            return
        code = getattr(exc, "code", None)
        if isinstance(exc, AppError):
            self._error = exc
            if code == ErrorCode.GAME_NOT_FOUND:
                self._set_chip(self.hero_game_chip, "游戏 未找到", T.OCHRE, T.WHITE)
                self.window.set_env_state("需要目录", "warning")
                self._set_chip(self.hero_status_chip, "需要目录", T.OCHRE, T.WHITE)
                self.primary.configure(
                    text="选择游戏目录", state="normal", command=self.choose_game
                )
                self.download.configure(
                    text="打开鸣潮官网下载",
                    command=lambda: webbrowser.open(GAME_DOWNLOAD),
                )
                self.download.grid()
                self._set_status("第一次使用：先告诉我鸣潮装在哪里。")
                self._set_banner(str(exc), "error")
                try:
                    self.window.reveal()
                except Exception:
                    pass
                return
            if code == ErrorCode.ASSET_PREPARE_FAILED:
                self._offer_payload_skip()
        self._set_status(f"准备失败：{exc}")
        self._set_banner(f"准备失败：{exc}", "error")
        self.primary.configure(text="一键修复", state="normal", command=self.repair)
        try:
            self.window.reveal()
        except Exception:
            pass

    def _offer_payload_skip(self) -> None:
        """E039: the payload has files the launcher cannot read or hash."""
        self.download.configure(
            text="跳过校验并继续", command=self._skip_payload_verify
        )
        self.download.grid()

    def _skip_payload_verify(self) -> None:
        if self._busy:
            return
        if self.app.bootstrap is not None:
            version = self.app.bootstrap.skip_payload_verify()
        else:
            version = ""
        if version:
            self.app.save_config()
        self._prepare()

    def _refresh_values(self) -> None:
        if not self._alive():
            return
        config = self.app.config
        wwmi = Path(config.wwmi_dir) if config.wwmi_dir else None
        mods = count_mod_roots(wwmi / "Mods") if wwmi else None
        if hasattr(self, "hero_game_chip"):
            self._set_chip(
                self.hero_game_chip,
                f"游戏 {_short(config.game_root or '未检测到')}",
                T.BLACK if config.game_root else T.OCHRE,
                T.WHITE,
            )
            self._set_chip(
                self.hero_mods_chip,
                f"Mod {mods.count if mods else 0} 个",
                T.BLACK, T.WHITE,
            )
            version = ""
            getter = getattr(
                getattr(self.app, "dual_mode", None),
                "current_timbre_version",
                None,
            )
            if callable(getter):
                try:
                    version = str(getter() or "")
                except Exception:
                    version = ""
            if version:
                self._timbre_version_hint = version
            self._refresh_version_chip()
            self._update_hero_mode()
        self.tier_var.set((config.resource_tier or "hd").upper())
        installed: list[str] = []
        if self.report is not None and getattr(self.report, "tiers", None):
            installed = [tier.label for tier in self.report.tiers if tier.installed]
        elif config.game_root:
            try:
                installed = [
                    tier.label
                    for tier in detect_tiers(Path(config.game_root))
                    if tier.installed
                ]
            except OSError:
                installed = []
        self.tier_hint.configure(
            text=("检测到：" + " / ".join(installed))
            if installed
            else "未检测到画质资源，选对了也能启动"
        )

    # ---------------------------------------------------------- environment
    def _apply_report(self, report: "EnvironmentReport") -> None:
        self.report = report
        log_report(report)

        changed = False
        if report.game is not None and self.app.config.game_root != str(report.game.root):
            self.app.config.game_root = str(report.game.root)
            changed = True
        if report.wwmi.path is not None and self.app.config.wwmi_dir != str(report.wwmi.path):
            self.app.config.wwmi_dir = str(report.wwmi.path)
            changed = True
        if (
            report.selected_tier
            and not getattr(self.app.config, "resource_tier_user_set", False)
            and self.app.config.resource_tier != report.selected_tier
        ):
            self.app.config.resource_tier = report.selected_tier
            changed = True
        if changed:
            try:
                self.app.save_config()
            except Exception:
                pass

        if report.game is not None:
            self.card_game.set(True, str(report.game.root))
        else:
            issue = _first_issue(report, ErrorCode.GAME_NOT_FOUND)
            self.card_game.set(
                False,
                issue.message if issue else "未检测到游戏目录",
                fix_text="选择",
                fix_command=self.open_settings,
            )

        if self._overtone_only:
            self.card_wwmi.set(True, "Overtone 专用版不需要 XXMI")
        elif report.wwmi.ok and report.wwmi.path is not None:
            detail = str(report.wwmi.path)
            if report.wwmi.version:
                detail += f"  (WWMI {report.wwmi.version})"
            self.card_wwmi.set(True, detail)
        else:
            issue = _first_issue(report, ErrorCode.WWMI_NOT_FOUND)
            self.card_wwmi.set(
                False,
                issue.message if issue else "未检测到 WWMI",
                fix_text="选择",
                fix_command=self.open_settings,
            )

        dx11_mode = self.app.config.mode == "dx11"
        overtone_mode = self.app.config.mode == "overtone"
        dx12_prepared = (self.app.paths.modes / "dx12" / "dxgi.dll").is_file()
        overtone_prepared = (self.app.paths.modes / "overtone" / "dxgi.dll").is_file()
        if overtone_mode:
            native = getattr(self.app.config, "overtone_native_backend", True)
            ready = overtone_prepared or self._overtone_only or native
            if native or self._overtone_only:
                detail = "DX12 Overtone：启动时由 模组组件 检查并部署运行时"
            elif overtone_prepared:
                detail = "DX12 Overtone：dxgi.dll + d3d12.dll 已准备"
            else:
                detail = "未找到 Overtone payload（%APPDATA%\\Overtone\\payload）"
            self.card_reshade.set(
                ready,
                detail,
                fix_text="" if ready else "设置",
                fix_command=None if ready else self.open_settings,
                warn=not ready,
            )
            self.card_addon.set(True, "Overtone 模式不使用 WWMI-DX12 add-on")
        elif dx11_mode:
            reshade_dll = (
                Path(self.app.config.wwmi_dir) / "reshade" / "d3d12.dll"
                if self.app.config.wwmi_dir
                else None
            )
            if reshade_dll is not None and reshade_dll.is_file():
                self.card_reshade.set(
                    True, f"DX11：XXMI 额外库  ·  {reshade_dll.name}"
                )
            else:
                self.card_reshade.set(
                    False,
                    "DX11：未找到 WWMI\\reshade\\d3d12.dll",
                    fix_text="选择 WWMI",
                    fix_command=self.open_settings,
                )
            self.card_addon.set(
                True, "DX11 模式：使用 XXMI 注入链；DX12 时才使用 wwmi_dx12"
            )
        else:
            if report.reshade.ok:
                self.card_reshade.set(
                    True, f"ReShade {report.reshade.version_text}  ·  dxgi.dll"
                )
            else:
                issue = report.reshade.issue
                fix_text = "安装"
                fix_command = self.open_reshade_page
                if issue and issue.code == ErrorCode.RESHADE_CONFLICT:
                    fix_text = "处理冲突"
                    fix_command = self.resolve_conflict
                self.card_reshade.set(
                    False,
                    issue.message if issue else "未检测到 ReShade",
                    fix_text=fix_text,
                    fix_command=fix_command,
                    warn=bool(issue and issue.code == ErrorCode.RESHADE_TOO_OLD),
                )

            if report.addon.build_supported is False:
                self.card_addon.set(
                    False,
                    "ReShade 构建跳过 wwmi_dx12.addon64（仅 limited add-on）",
                    fix_text="更换 Full",
                    fix_command=self.replace_reshade,
                )
            elif report.addon.ok and report.addon.runtime_ok:
                detail = (
                    f"add-on {report.addon.version or '已安装'}  ·  {report.addon.path}"
                )
                if report.addon.log_status == "loaded":
                    detail += "  ·  日志显示已加载"
                self.card_addon.set(True, detail)
            elif report.addon.ok:
                self.card_addon.set(
                    False,
                    "运行时目录不完整，建议重新部署",
                    fix_text="部署",
                    fix_command=self.deploy,
                    warn=True,
                )
            else:
                issue = report.addon.issue
                self.card_addon.set(
                    False,
                    issue.message if issue else "未部署 add-on",
                    fix_text="部署",
                    fix_command=self.deploy,
                )

            if dx12_prepared and report.game is not None and report.wwmi.ok:
                if not report.reshade.ok:
                    self.card_reshade.set(
                        True, "DX12 资产已准备；点击启动时切换到 ReShade 布局"
                    )
                if not report.addon.ok:
                    self.card_addon.set(
                        True, "DX12 资产已准备；点击启动时安装 wwmi_dx12"
                    )

        installed = [tier for tier in report.tiers if tier.installed]
        detected = {tier.label for tier in installed}
        labels = ["UHD", "HD", "SD"]
        if getattr(self.app.config, "resource_tier_user_set", False):
            current = (self.app.config.resource_tier or "hd").upper()
        else:
            current = (
                report.selected_tier
                or self.app.config.resource_tier
                or "hd"
            ).upper()
        if current not in labels:
            current = (report.selected_tier or "hd").upper()
        if current not in labels:
            current = "HD"
        self.tier_segment.configure(values=labels)
        self.tier_var.set(current)
        if installed:
            hint = "检测到：" + " / ".join(tier.label for tier in installed)
            missing = [label for label in labels if label not in detected]
            if missing:
                hint += "；未检测到：" + " / ".join(missing)
        else:
            hint = "未检测到已安装画质资源"
        self.tier_hint.configure(text=hint)

        dx11_ready = bool(report.game is not None and report.wwmi.ok)
        if self._overtone_only and report.game is not None:
            self._set_banner(
                "Overtone 专用版就绪：点下方开始游戏，部署 Overtone 运行时并启动。",
                "success",
            )
        elif overtone_mode and overtone_prepared and report.game is not None:
            args_hint = (
                "跟随游戏档位"
                if getattr(self.app.config, "overtone_follow_game_tier", False)
                else "-krqlv=<档位>"
            )
            self._set_banner(
                f"DX12 Overtone 就绪：复制 Overtone 运行时并以 -dx12 -d3d12（{args_hint}）启动。",
                "success",
            )
        elif dx11_mode and dx11_ready:
            self._set_banner(
                "DX11 就绪：XXMI 当前注入链 + ReShade/RenoDX 额外库。", "success"
            )
        elif report.ready:
            self._set_banner("DX12 就绪：WWMI-DX12 + ReShade。", "success")
        elif dx12_prepared and dx11_ready:
            self._set_banner(
                "DX12 已准备：点击启动时自动结束进程、切换 ReShade 布局并启动。",
                "success",
            )
        else:
            issue = report.issues[0] if report.issues else None
            if issue is not None:
                text = f"[{issue.code}] {issue.message}"
                if issue.hint:
                    text += f"  ·  {issue.hint}"
                self._set_banner(text, "error")
            else:
                self._set_banner("环境未就绪", "warning")

    def _handle_error(self, error: Exception) -> None:
        self._set_busy(False)
        self._log.error("操作失败: %s", error)
        if self._maybe_offer_admin(error):
            return
        self._set_banner(str(error), "error")
        self._set_status(f"操作失败：{error}")
        show_error(self, error)

    # ------------------------------------------------------------------ actions
    def choose_game(self) -> None:
        path = filedialog.askdirectory(
            parent=self,
            title="选择 Wuthering Waves Game 目录",
        )
        if not path:
            return
        normalized = normalize_game_path(path)
        if normalized is None:
            show_error(
                self,
                AppError(
                    ErrorCode.INVALID_GAME_ROOT,
                    "这个目录不像鸣潮游戏目录",
                    hint="选择包含 Wuthering Waves.exe、Client、Engine 的 Wuthering Waves Game 目录",
                ),
            )
            return
        self.app.config.game_root = str(normalized)
        self.app.config.bootstrapped = False
        self.app.save_config()
        self.primary.configure(command=self._on_start)
        self._prepare()

    def _on_start(self) -> None:
        self._retried_update = False
        if not self._ready:
            self._prepare()
            return
        self.start(self.mode_var.get())

    def _needs_admin_for_start(self) -> bool:
        dual = getattr(self.app, "dual_mode", None)
        if not bool(getattr(dual, "require_admin", True)):
            return False
        try:
            from ..core.win32 import is_admin

            return not is_admin()
        except Exception:
            return False

    def _offer_admin_relaunch(self, message: str) -> bool:
        if self._relaunching_admin:
            return True
        if not ask_confirm(
            self,
            "需要管理员权限",
            message,
            confirm_text="以管理员重启",
            cancel_text="取消",
        ):
            return False
        self._relaunching_admin = True
        try:
            from ..core.win32 import relaunch_self_as_admin

            mutex = getattr(self.app, "app_mutex", None)
            if mutex is not None:
                try:
                    mutex.close()
                except Exception:
                    pass
                try:
                    self.app.app_mutex = None
                except Exception:
                    pass
            result = relaunch_self_as_admin(["--gui"])
            if result <= 32:
                self._relaunching_admin = False
                show_error(
                    self,
                    AppError(
                        ErrorCode.ELEVATION_REQUIRED,
                        "以管理员重启失败",
                        hint="右键选择“以管理员身份运行”，或直接运行 WuWaLauncher.exe",
                        detail=f"ShellExecuteW={result}",
                    ),
                )
                return False
            self._set_status("已请求管理员权限，请在新的启动器窗口继续。")
            try:
                self.app.save_config()
            except Exception:
                pass
            try:
                self.after(250, self.window._close)
            except Exception:
                try:
                    self.window._close()
                except Exception:
                    pass
            return True
        except Exception as exc:  # noqa: BLE001
            self._relaunching_admin = False
            show_error(
                self,
                AppError(
                    ErrorCode.ELEVATION_REQUIRED,
                    "以管理员重启失败",
                    hint="右键选择“以管理员身份运行”",
                    detail=str(exc),
                ),
            )
            return False

    def _maybe_offer_admin(self, exc: Exception) -> bool:
        if getattr(exc, "code", None) not in {
            ErrorCode.ADMIN_REQUIRED,
            ErrorCode.ELEVATION_REQUIRED,
        }:
            return False
        message = str(exc)
        hint = str(getattr(exc, "hint", "") or "")
        if hint and hint not in message:
            message = f"{message}\n\n{hint}"
        message += (
            "\n\n点“以管理员重启”，在 UAC 提示中选“是”，"
            "然后在新窗口再次操作。"
        )
        return self._offer_admin_relaunch(message)

    def start(self, target: str) -> None:
        if self._overtone_only:
            target = "overtone"
        elif target not in {"dx11", "dx12", "overtone"}:
            target = self.mode_var.get()
        if getattr(self, "_updating", False):
            self._set_status("Overtone 正在更新，请等待更新完成后再启动游戏。")
            return
        if self._busy:
            return
        if not self._ready:
            self._prepare()
            return
        if self._needs_admin_for_start():
            if self._offer_admin_relaunch(
                "启动 / 切换游戏需要管理员权限（写入游戏目录并校验注入模块）。\n\n"
                "点“以管理员重启”，在 UAC 提示中选“是”，"
                "然后在新窗口再次点开始游戏。"
            ):
                return
            self._set_status(
                "启动游戏需要管理员权限：请点“以管理员重启”，"
                "或右键“以管理员身份运行”。"
            )
            self._set_banner("启动游戏需要管理员权限", "warning")
            return
        # After a successful launch the game is still running; clicking the
        # other mode silently killed it and started the whole chain again.
        running = ProcessGuard().running()
        if running and not ask_confirm(
            self,
            "游戏正在运行",
            f"检测到 {len(running)} 个游戏/XXMI 进程。\n"
            "切换模式或重新启动会先关闭它们，继续吗？",
            confirm_text="继续启动",
        ):
            return

        tier = self.tier_var.get().lower()
        follow_game = bool(self.follow_tier_var.get())
        auto_fallback = bool(self.auto_fallback_var.get())
        if self.report is not None:
            installed = {item.name for item in self.report.tiers if item.installed}
            if (
                target in {"dx12", "overtone"}
                and not (target == "overtone" and follow_game)
                and tier not in installed
            ):
                if not ask_confirm(
                    self,
                    "画质档位未检测到",
                    f"没有在游戏目录里检测到 {tier.upper()} 的资源包。\n\n"
                    "如果这台机器确实下载的是这一档（例如只下了极致包），"
                    "可以继续，启动器会按这个档位传 -krqlv。\n\n"
                    f"仍要用 {tier.upper()} 启动吗？",
                    confirm_text="仍要启动",
                ):
                    return
        self.app.config.resource_tier = tier
        self.app.config.resource_tier_user_set = True
        self.app.config.overtone_follow_game_tier = follow_game
        self.app.config.overtone_tier_fallback = auto_fallback
        self.app.save_config()

        self._log.info("界面：开始 %s", target.upper())
        busy_text = {
            "dx11": "正在关闭旧游戏 ...",
            "dx12": "正在尝试 DX12 ...",
            "overtone": "正在尝试 DX12 Overtone ...",
        }.get(target, "正在启动 ...")
        self._set_busy(True, busy_text)
        self.primary.configure(text="正在启动 ...")
        self._thread(
            lambda: self.app.dual_mode.switch(
                target, launch=True, on_status=self._thread_status
            ),
            lambda result: self._started(result, target),
            lambda exc: self._start_failed(exc, target),
        )

    def _started(self, result, target: str) -> None:
        self._set_busy(False)
        labels = {"dx11": "DX11", "dx12": "DX12", "overtone": "DX12 Overtone"}
        mode = labels.get(target, target.upper())
        self._log.info("界面：%s 已启动", mode)
        if target in self.mode_cards:
            self.mode_var.set(target)
            self._highlight_mode(target)
            self._update_mode_specific()
        self._set_status(
            f"{mode} 已启动，Mod 会随游戏加载。窗口可能还要 30–60 秒出现，请勿重复点击。"
        )
        summary = f"{mode} 已启动，模式文件校验通过。"
        if isinstance(result, dict):
            mode_key = str(result.get("to") or "").lower()
            if mode_key in TARGET_NAMES:
                mode = TARGET_NAMES[mode_key]
                summary = f"{mode} 已启动，模式文件校验通过。"
        self._set_banner(summary, "success")
        self._start_ready = True
        self.primary.configure(
            text=self._start_text(target), state="normal", command=self._on_start
        )
        self._refresh_values()
        if target == "overtone":
            self.after(150, self.app.enable_key_menu_if_overtone)
        else:
            self.app.disable_key_menu()

    def _start_failed(self, exc: Exception, target: str) -> None:
        context = getattr(exc, "context", None) or {}
        if target == "overtone" and (
            not context.get("runtime_update_required") or getattr(self, "_retried_update", False)
        ):
            self._report_launch_failure(exc)
        if getattr(exc, "code", None) in {
            ErrorCode.ADMIN_REQUIRED,
            ErrorCode.ELEVATION_REQUIRED,
        }:
            self._set_busy(False)
            self.primary.configure(
                text=self._start_text(target), state="normal", command=self._on_start
            )
            if self._maybe_offer_admin(exc):
                return
            self._set_status(f"需要管理员权限：{exc}")
            self._set_banner(f"需要管理员权限：{exc}", "warning")
            return
        if target in {"dx12", "overtone"}:
            # Keep the buttons disabled while rolling back: a second click
            # started a concurrent install against the same Win64 files and
            # both attempts died on the same locked log.
            label = "DX12 Overtone" if target == "overtone" else "DX12"
            self._set_busy(True, f"{label} 没起来，正在回到 DX11 ...")
            self._thread(
                lambda: self.app.dual_mode.restore_baseline(on_status=self._thread_status),
                lambda _: self._dx_fallback_done(exc, label),
                lambda restore_exc: self._dx_fallback_failed(exc, restore_exc, label),
            )
            return
        if target == "dx11" and getattr(exc, "code", None) in {
            ErrorCode.GAME_START_TIMEOUT,
            ErrorCode.INJECTION_FAILED,
        }:
            changed = self.app.prefer_bundled_xxmi()
            if not changed:
                changed = self.app.runtime_fallback()
            if changed:
                # ensure_ready() installs/cleans the switched tree and runtime;
                # retry only once it is ready.
                self._prepare()
                return
        self._start_ready = False
        self._set_busy(False)
        self._set_status(f"这次没启动成功：{exc}")
        self._set_banner(f"这次没启动成功：{exc}", "error")
        self.primary.configure(text="一键修复", state="normal", command=self.repair)

    def _dx_fallback_done(self, exc: Exception, label: str) -> None:
        self._set_busy(False)
        self._set_status(f"{label} 没起来，已回到 DX11。原因：{exc}")
        self._set_banner(f"{label} 没起来，已回到 DX11。原因：{exc}", "warning")
        if "dx11" in self.mode_cards:
            self._select_mode("dx11")
        self._start_ready = True
        self.primary.configure(
            text=self._start_text("dx11"), state="normal", command=self._on_start
        )

        context = getattr(exc, "context", None) or {}
        if context.get("choose_library"):
            self._choose_recovery_library(exc)
        elif context.get("runtime_update_required"):
            if getattr(self, "_retried_update", False) is True:
                self._set_status("更新后组件仍未就绪，请重启启动器并检查组件版本。")
                return
            if ask_confirm(
                self, "更新 Overtone 运行时",
                f"{exc.message}。现在更新组件并在完成后自动重试一次启动吗？",
                confirm_text="更新并启动", cancel_text="稍后",
            ):
                self._select_mode("overtone")
                self._retried_update = True
                self._resume_overtone = self._start_update()

    def _choose_recovery_library(self, exc: Exception) -> None:
        from tkinter import filedialog

        if not ask_confirm(
            self, "重新选择 Mod 库",
            f"{exc.message}\n请选择独立于游戏和组件数据目录的 Mod 文件夹。"
            "如需保留原有模组，请先自行复制到新目录。启动器不会移动原文件。",
            confirm_text="选择目录", cancel_text="稍后",
        ):
            return
        picked = filedialog.askdirectory(parent=self.window, title="选择独立的 Mod 库", mustexist=True)
        if not picked:
            return
        self._set_busy(True, "正在切换 Mod 库 ...")

        def done(result):
            self._set_busy(False)
            self.app.config.overtone_library = str(result["library"])
            self._select_mode("overtone")
            self._set_status(f"已切换到 {picked}，请重新启动游戏。")

        def failed(error):
            self._set_busy(False)
            self._set_status(f"切换 Mod 库失败：{error}")
            if (getattr(error, "context", None) or {}).get("choose_library"):
                self.after(0, lambda: self._choose_recovery_library(error))

        self._thread(lambda: self.app.dual_mode.replace_native_library(Path(picked)), done, failed)

    def _dx_fallback_failed(self, exc: Exception, restore_exc: Exception, label: str) -> None:
        self._start_ready = False
        self._set_busy(False)
        self._set_status(
            f"{label} 没起来，自动回滚也失败了：{restore_exc}\n"
            "请先关闭游戏和 XXMI，再点“一键修复”。\n"
            f"{label} 失败原因：{exc}"
        )
        self._set_banner(f"{label} 没起来，自动回滚也失败了：{restore_exc}", "error")
        self.primary.configure(text="一键修复", state="normal", command=self.repair)

    def open_mods(self) -> None:
        wwmi = Path(self.app.config.wwmi_dir) if self.app.config.wwmi_dir else None
        if wwmi is None:
            self._set_status("还没有准备好 WWMI 目录，先点“开始游戏”。")
            return
        mods = wwmi / "Mods"
        mods.mkdir(parents=True, exist_ok=True)
        try:
            self.app.launcher.open_path(mods)
        except Exception as exc:
            show_error(self, exc)

    def open_mods_manager(self) -> None:
        self.window.navigate("mods")

    def open_settings(self) -> None:
        self.window.navigate("settings")

    def open_logs(self) -> None:
        try:
            self.app.launcher.open_path(self.app.paths.logs)
        except Exception as exc:
            show_error(self, exc)

    def repair(self) -> None:
        if self._busy:
            return
        self._set_busy(True, "正在一键修复 ...")
        self.app.config.bootstrapped = False
        self.app.save_config()
        self._thread(
            lambda: self.app.bootstrap.run(self._thread_status).to_dict()
            if self.app.bootstrap
            else None,
            self._prepared,
            self._prepare_failed,
        )

    def rollback(self) -> None:
        """Restore the game/XXMI to the state before the launcher first ran."""
        if self._busy:
            return
        from ..core.rollback import snapshot_status

        status = snapshot_status(self.app.paths.base)
        if not status.get("captured"):
            notify(
                self,
                "还没有首次打开启动器的快照。\n\n"
                "先用这一版启动器正常启动一次游戏，快照会自动建立；之后就能一键回退。",
                "info",
            )
            return
        if not ask_confirm(
            self,
            "一键回退",
            "把游戏和 XXMI 还原到第一次打开启动器之前的状态？\n\n"
            "第一次打开时没有、之后新增的注入器 / ReShade / Overtone / "
            "WWMI-DX12 文件会被删除；当前状态会先备份到 data\\backups\\"
            "before-rollback-*。游戏、XXMI 和模组后台会自动结束。\n\n"
            "如果之后还要用启动器启动，它会重新准备并写入注入文件。",
            confirm_text="回退",
            danger=True,
        ):
            return
        self._set_busy(True, "正在回退到首次打开启动器前的状态 ...")
        self._thread(
            lambda: self.app.rollback_first_run(self._thread_status),
            self._rollback_done,
            self._prepare_failed,
        )

    def _rollback_done(self, result: dict) -> None:
        self._set_busy(False)
        backup = str(result.get("backup") or "-")
        failed = list(result.get("failed") or [])
        if failed:
            text = (
                f"回退完成，但有 {len(failed)} 项失败："
                + "、".join(str(item) for item in failed[:3])
                + f"；回退前状态备份：{backup}"
            )
            self._set_status(text)
            self._set_banner(text, "warning")
        else:
            text = f"已回到第一次打开启动器前的状态；回退前状态备份：{backup}"
            self._set_status(text)
            self._set_banner(text, "success")
        saved = self.app.config.mode
        if saved in self.mode_cards:
            self._select_mode(saved)
        self.refresh()

    def refresh(self) -> None:
        self._refresh_values()
        if not self._busy:
            try:
                self.after(0, lambda: self._check_updates_async(force=True))
            except Exception:
                pass
            try:
                self.after(
                    0,
                    lambda: self._check_launcher_update_async(
                        force=True, manual=True
                    ),
                )
            except Exception:
                pass
        if self._busy:
            return
        if self._env_flow:
            self._prepare()
            return
        changed = (
            self._ready
            and self._prepared_wwmi != ""
            and self.app.config.wwmi_dir != self._prepared_wwmi
        )
        if (
            not self._ready
            or changed
            or not self.app.config.game_root
            or not self.app.config.wwmi_dir
        ):
            self._prepare()

    def export_diagnostics(self) -> None:
        if self._busy:
            return
        from ..core import startup_log

        startup_log.mark_phase("gui-export-diagnostics")
        self._set_busy(True, "正在收集诊断信息（系统探测约需 10-30 秒）...")

        def collect():
            from ..core.diag_bundle import build_diagnostics, emergency_diagnostics

            try:
                return build_diagnostics(self.app, reason="界面按钮 导出诊断")
            except BaseException as exc:
                log_error("完整诊断导出失败，改用应急导出", exc)
                return emergency_diagnostics("图形界面导出失败", self.app)

        self._thread(collect, self._diagnostics_done, self._diagnostics_failed)

    def _diagnostics_done(self, archive) -> None:
        self._set_busy(False)
        if not archive:
            self._set_status("诊断包生成失败，请查看日志。")
            return
        self._log.info("诊断包已生成: %s", archive)
        self._set_status(f"诊断包已生成：{archive}")
        notify(self, f"诊断包已生成：{archive}", "success")
        try:
            self.app.launcher.open_folder(archive)
        except Exception as exc:
            log_error("打开诊断包所在文件夹失败", exc)

    def _diagnostics_failed(self, exc: Exception) -> None:
        self._set_busy(False, f"导出诊断失败：{exc}")
        log_error("导出诊断失败", exc)
        show_error(self, exc)

    # ------------------------------------------------------ advanced actions
    def deploy(self, local_zip: Path | None = None) -> None:
        if self._busy:
            return
        if self.report is None or self.report.game is None:
            show_warning(self, "请先选择游戏目录")
            self.open_settings()
            return
        if self.report.wwmi.path is None:
            show_warning(self, "请先选择 WWMI 目录")
            self.open_settings()
            return
        running, process_name = self.app.launcher.is_game_running()
        if running:
            show_error(
                self,
                AppError(
                    ErrorCode.GAME_RUNNING,
                    f"游戏正在运行（{process_name}）",
                    hint="关闭游戏后再部署/修复",
                ),
            )
            return
        self._set_busy(True, "正在部署 ...")
        self._thread(
            lambda: self.app.deployer.deploy(
                self.report.game,
                self.report.wwmi,
                progress=self._thread_progress,
                local_zip=local_zip,
            ),
            self._deploy_done,
            self._handle_error,
        )

    def deploy_local(self) -> None:
        path = filedialog.askopenfilename(
            parent=self,
            title="选择 wwmi-dx12 发布包 zip",
            filetypes=[("Zip", "*.zip"), ("所有文件", "*.*")],
        )
        if path:
            self.deploy(local_zip=Path(path))

    def _deploy_done(self, result: dict) -> None:
        self._set_busy(False)
        addon = result.get("addon")
        version = getattr(addon, "version", "") if addon is not None else ""
        notify(self, f"部署完成。add-on 版本：{version or '未知'}", "success")
        self.refresh()

    def restore_baseline(self) -> None:
        if self._busy:
            return
        if not ask_confirm(
            self,
            "恢复 DX11 基线",
            "将结束游戏/XXMI，并把 Win64 与 XXMI 配置恢复到冻结的 DX11 基线。\n"
            "包括 dxgi.dll、d3d12.dll、Engine.ini、d3dx.ini、"
            "d3dx_user.ini 与 XXMI Launcher Config.json。\n\n是否继续？",
            confirm_text="恢复基线",
            danger=True,
        ):
            return
        self._set_busy(True, "正在恢复 DX11 基线 ...")
        self._thread(
            lambda: self.app.dual_mode.restore_baseline(
                on_status=self._thread_status
            ),
            self._on_restore_done,
            self._handle_error,
        )

    def _on_restore_done(self, result: dict) -> None:
        self._set_busy(False)
        if "dx11" in self.mode_cards:
            self._select_mode("dx11")
        notify(self, "已恢复 DX11 基线，可直接用 XXMI 正常启动。", "success")
        self.refresh()

    def resolve_conflict(self) -> None:
        if self.report is None or self.report.game is None:
            show_warning(self, "环境尚未检测完成")
            return
        files = find_conflict_files(self.report.game)
        if not files:
            notify(self, "未发现 dxgi.dll / d3d12.dll 冲突文件", "info")
            self.refresh()
            return
        listing = "\n".join(f"- {path}" for path in files)
        if not ask_confirm(
            self,
            "处理 dxgi 冲突",
            "将备份并移走以下文件：\n\n"
            f"{listing}\n\n"
            f"备份目录：{self.app.paths.backups}\n\n"
            "之后请安装 ReShade 6.8.0+ Full Add-on Support 到 Win64，"
            "文件名保持 dxgi.dll。\n\n是否继续？",
            confirm_text="移走并备份",
        ):
            return
        self._set_busy(True, "正在备份并移走冲突代理 ...")
        self._thread(
            lambda: move_conflicts(self.report.game, self.app.backup),
            self._on_conflict_done,
            self._handle_error,
        )

    def _on_conflict_done(self, result) -> None:
        self._set_busy(False)
        notify(
            self,
            f"已移走 {len(result.moved)} 个文件，备份：{result.backup_dir}\n"
            "下一步：安装 ReShade 6.8.0+ Full Add-on Support 到 Win64，"
            "然后回到启动器点击“部署 / 修复”。",
            "success",
        )
        webbrowser.open(RESHADE_DOWNLOAD)
        self.refresh()

    def replace_reshade(self) -> None:
        if self.report is None or self.report.game is None:
            show_warning(self, "环境尚未检测完成")
            return
        running, process_name = self.app.launcher.is_game_running()
        if running:
            show_error(
                self,
                AppError(
                    ErrorCode.GAME_RUNNING,
                    f"游戏正在运行（{process_name}）",
                    hint="关闭游戏后再更换 ReShade",
                ),
            )
            return
        path = filedialog.askopenfilename(
            parent=self,
            title="选择 ReShade 6.8+ Full Add-on Support 的代理 DLL",
            filetypes=[("DLL", "*.dll"), ("所有文件", "*.*")],
        )
        if not path:
            return
        ok, detail = validate_reshade_dll(Path(path))
        if not ok:
            show_error(self, AppError(ErrorCode.RESHADE_TOO_OLD, detail))
            return
        if not ask_confirm(
            self,
            "更换 ReShade 代理",
            f"将用以下文件替换 Win64\\dxgi.dll：\n{path}\n\n"
            f"校验：{detail}\n"
            f"原 dxgi.dll 会备份到：{self.app.paths.backups}\n\n是否继续？",
            confirm_text="替换",
            danger=True,
        ):
            return
        self._set_busy(True, "正在替换 ReShade 代理 ...")
        self._thread(
            lambda: replace_reshade_proxy(
                self.report.game, Path(path), self.app.backup
            ),
            self._on_replace_done,
            self._handle_error,
        )

    def _on_replace_done(self, target) -> None:
        self._set_busy(False)
        notify(
            self,
            f"已替换：{target}\n"
            "请启动游戏一次，然后在 ReShade Home 的 wwmi-dx12 面板确认 Active mods。",
            "success",
        )
        self.refresh()

    def open_reshade_page(self) -> None:
        webbrowser.open(RESHADE_DOWNLOAD)
        notify(
            self,
            "请下载 ReShade 6.8.0+ 的 Full Add-on Support 版本，"
            "安装到游戏 Client\\Binaries\\Win64，选择 DirectX 10/11/12。"
            "安装完成后回到启动器点击“重新检测”。",
            "info",
        )
        if self.report and self.report.game:
            try:
                self.app.launcher.open_path(self.report.game.win64)
            except Exception:
                pass

    def open_overtone_menu(self) -> None:
        """Point at Overtone's own in-engine overlay (Home)."""
        if not self.app.overtone_deployed():
            show_warning(self, "Overtone 菜单只在 DX12 Overtone 模式下可用")
            return
        notify(
            self,
            "游戏内按 Home 打开 Overtone 原生覆盖层：\n"
            "Wardrobe（Ctrl+1）→ Q/E 切角色 → 选中 Mod → 展开 Show its controls。\n"
            "F7 是 Overtone 的近距虚化（Close-up fade）。",
            "info",
        )

    def _on_close(self) -> None:
        pass
