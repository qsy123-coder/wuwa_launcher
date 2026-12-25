"""Launch page: mode selection, readiness and one-click start."""

from __future__ import annotations

import threading
import webbrowser
from pathlib import Path
from tkinter import filedialog
from typing import TYPE_CHECKING, Callable

import customtkinter as ctk

from ..core.conflict import find_conflict_files, move_conflicts
from ..core.diagnostics import get_logger, log_error, log_report
from ..core.errors import AppError, ErrorCode
from ..core.mods import count_mod_roots
from ..core.paths import check_environment, detect_tiers, normalize_game_path
from ..core.process_guard import ProcessGuard
from ..core.reshade_replace import replace_reshade_proxy, validate_reshade_dll
from . import theme as T
from .widgets import (
    FlatButton,
    FlatCheckBox,
    FlatFrame,
    FlatLabel,
    FlatScrollFrame,
    FlatSegmented,
    InlineBanner,
    StatusCard,
    ask_confirm,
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
        "Overtone 衣柜（简体中文）· 模组按角色管理 · 不含滤镜 / DLSS5",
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


def _first_issue(report: "EnvironmentReport", code: str):
    for issue in report.issues:
        if issue.code == code:
            return issue
    return None


class LaunchPage(ctk.CTkFrame):
    def __init__(self, master, window: "AppWindow") -> None:
        super().__init__(master, fg_color=T.WHITE)
        self.window = window
        self.app: "Application" = window.app
        self.title = "启动"

        self.report: "EnvironmentReport | None" = None
        self._log = get_logger()
        self._busy = False
        self._ready = False
        # True while the primary button is the launch button (not 选择游戏目录 /
        # 一键修复), so a mode change may relabel it.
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
        self._update_info: object | None = None
        self._updating = False
        self.mode_cards: dict[str, dict] = {}
        initial = "overtone" if self._overtone_only else (
            self.app.config.mode
            if self.app.config.mode in {"dx11", "dx12", "overtone"}
            else "dx11"
        )
        self.mode_var = ctk.StringVar(value=initial)
        self._post = make_threadsafe_post(self)

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)
        self._build()
        self.after(1, self._prepare)
        self.after(1400, self._check_updates_async)

    # ------------------------------------------------------------------ ui
    def _section_header(self, parent, row: int, title: str, hint: str = "") -> int:
        head = FlatFrame(parent, fg_color="transparent")
        head.grid(row=row, column=0, sticky="ew", pady=(20, 8))
        head.grid_columnconfigure(0, weight=1)
        FlatLabel(
            head, text=title, anchor="w",
            font=T.Fonts.section, text_color=T.TEXT,
        ).grid(row=0, column=0, sticky="w")
        if hint:
            hint_label = FlatLabel(
                head, text=hint, anchor="e",
                font=T.Fonts.small, text_color=T.TEXT,
            )
            hint_label.grid(row=0, column=1, sticky="e")
            self._hint_labels[title] = hint_label
        FlatFrame(parent, height=2, fg_color=T.BLACK).grid(
            row=row + 1, column=0, sticky="ew", pady=(0, 12)
        )
        return row + 2

    def _chip(self, parent, text: str, bg: str, fg: str) -> ctk.CTkFrame:
        frame = FlatFrame(parent, fg_color=bg, corner_radius=0)
        label = FlatLabel(
            frame, text=text, font=T.Fonts.label, text_color=fg,
            fg_color=bg, corner_radius=0, height=24,
        )
        label.pack(padx=8, pady=2)
        frame.label = label
        return frame

    def _set_chip(self, chip: ctk.CTkFrame, text: str, bg: str, fg: str) -> None:
        state = (text, bg, fg)
        if getattr(chip, "_flat_chip_state", None) == state:
            return
        chip._flat_chip_state = state
        chip.configure(fg_color=bg)
        chip.label.configure(text=text, fg_color=bg, text_color=fg)

    def _build(self) -> None:
        self._body_scroll = FlatScrollFrame(self, fg_color=T.WHITE)
        self._body_scroll.grid(row=0, column=0, sticky="nsew")
        self.body = self._body_scroll.inner
        self.body.grid_columnconfigure(0, weight=1)
        body = self.body
        self._hint_labels: dict[str, ctk.CTkLabel] = {}

        # ---- hero: white block + black current-mode panel
        hero = FlatFrame(
            body, fg_color=T.WHITE, border_width=T.BORDER_W,
            border_color=T.BLACK, corner_radius=0,
        )
        hero.grid(row=0, column=0, sticky="ew")
        hero.grid_columnconfigure(0, weight=1)

        left = FlatFrame(hero, fg_color=T.WHITE)
        left.grid(row=0, column=0, sticky="nsew", padx=20, pady=14)
        left.grid_columnconfigure(0, weight=1)

        eyebrow = FlatFrame(left, fg_color="transparent")
        eyebrow.grid(row=0, column=0, sticky="w", pady=(0, 12))
        FlatLabel(
            eyebrow, text="■", width=14, font=T.Fonts.small, text_color=T.BLACK
        ).grid(row=0, column=0, padx=(0, 8))
        FlatLabel(
            eyebrow, text="WUTHERING WAVES · MOD LAUNCHER",
            anchor="w", font=T.Fonts.label, text_color=T.BLACK,
        ).grid(row=0, column=1)

        title_row = FlatFrame(left, fg_color="transparent")
        title_row.grid(row=1, column=0, sticky="w")
        FlatLabel(
            title_row, text="鸣潮 ", anchor="w",
            font=T.Fonts.display, text_color=T.BLACK,
        ).grid(row=0, column=0)
        highlight = FlatFrame(title_row, fg_color=T.YELLOW, corner_radius=0)
        highlight.grid(row=0, column=1)
        FlatLabel(
            highlight, text="启动台", font=T.Fonts.display,
            text_color=T.BLACK, fg_color=T.YELLOW, corner_radius=0,
        ).pack(padx=6)

        self.hero_sub = FlatLabel(
            left,
            text="三种启动链路共存，自动准备环境、切换文件、校验模块与日志。选好方式，点一下就行。",
            anchor="w", justify="left", wraplength=420,
            font=T.Fonts.body, text_color=T.BLACK,
        )
        self.hero_sub.grid(row=2, column=0, sticky="ew", pady=(12, 0))

        meta = FlatFrame(left, fg_color="transparent")
        meta.grid(row=3, column=0, sticky="w", pady=(18, 0))
        self.hero_status_chip = self._chip(meta, "环境检测中", T.BLACK, T.WHITE)
        self.hero_status_chip.grid(row=0, column=0, padx=(0, 8), sticky="w")
        self.hero_mods_chip = self._chip(meta, "Mod 0 个", T.BLACK, T.WHITE)
        self.hero_mods_chip.grid(row=0, column=1, sticky="w")
        self.hero_game_chip = self._chip(meta, "游戏 检测中", T.BLACK, T.WHITE)
        self.hero_game_chip.grid(row=1, column=0, columnspan=2, pady=(8, 0), sticky="w")

        side = FlatFrame(hero, fg_color=T.BLACK, corner_radius=0, width=240)
        side.grid(row=0, column=1, sticky="nsew")
        side.grid_columnconfigure(0, weight=1)
        side.grid_rowconfigure(1, weight=1)
        side_top = FlatFrame(side, fg_color="transparent")
        side_top.grid(row=0, column=0, sticky="new", padx=20, pady=(14, 8))
        side_top.grid_columnconfigure(0, weight=1)
        FlatLabel(
            side_top, text="当前启动方式", anchor="w",
            font=T.Fonts.label, text_color=T.WHITE,
        ).grid(row=0, column=0, sticky="w")
        mode_line = FlatFrame(side_top, fg_color="transparent")
        mode_line.grid(row=1, column=0, sticky="w", pady=(10, 0))
        self.hero_mode_icon = FlatLabel(
            mode_line, text="▤", width=34, height=34,
            font=ctk.CTkFont(size=16, weight="bold"),
            fg_color=T.WHITE, text_color=T.BLACK, corner_radius=0,
        )
        self.hero_mode_icon.grid(row=0, column=0, padx=(0, 10))
        self.hero_mode_name = FlatLabel(
            mode_line, text="DX11 XXMI", anchor="w",
            width=150, height=32,
            font=T.Fonts.section, text_color=T.WHITE,
        )
        self.hero_mode_name.grid(row=0, column=1, sticky="w")
        self.hero_mode_desc = FlatLabel(
            side_top, text="", anchor="nw", justify="left", wraplength=190,
            width=200, height=48,
            font=T.Fonts.small, text_color=T.WHITE,
        )
        self.hero_mode_desc.grid(row=2, column=0, sticky="ew", pady=(8, 0))
        self.hero_tags = FlatFrame(
            side, fg_color="transparent", width=200, height=26
        )
        self.hero_tags.grid(row=1, column=0, sticky="sw", padx=20, pady=(8, 18))
        self.hero_tags.grid_propagate(False)
        for col in range(3):
            self.hero_tags.grid_columnconfigure(col, weight=1, uniform="hero_tags")

        # ---- 启动方式
        row = self._section_header(body, 1, "启动方式", "点击卡片切换 · 3 种模式")
        mode_grid = FlatFrame(body, fg_color="transparent")
        mode_grid.grid(row=row, column=0, sticky="ew")
        options = [
            item for item in MODE_OPTIONS
            if not self._overtone_only or item[0] == "overtone"
        ]
        for index, (key, title, desc) in enumerate(options):
            mode_grid.grid_columnconfigure(index, weight=1)
            self._mode_card(mode_grid, index, key, title, desc)
        row += 1

        # ---- 画质与选项
        self.tier_var = ctk.StringVar(
            value=(self.app.config.resource_tier or "hd").upper()
        )
        opts = FlatFrame(
            body, fg_color=T.WHITE, border_width=T.BORDER_W,
            border_color=T.BLACK, corner_radius=0,
        )
        opts.grid(row=row, column=0, sticky="ew", pady=(16, 0))
        opts.grid_columnconfigure(3, weight=1)
        FlatLabel(
            opts, text="画质", anchor="w",
            font=T.Fonts.label, text_color=T.TEXT,
        ).grid(row=0, column=0, padx=(24, 12), pady=12)
        self.tier_segment = FlatSegmented(
            opts,
            values=["UHD", "HD", "SD"],
            variable=self.tier_var,
            command=self._on_tier,
        )
        self.tier_segment.grid(row=0, column=1, pady=12, sticky="w")
        self.tier_hint = FlatLabel(
            opts, text="", anchor="w",
            font=T.Fonts.small, text_color=T.TEXT,
        )
        self.tier_hint.grid(row=0, column=2, padx=(14, 0), pady=12, sticky="w")

        self.follow_tier_var = ctk.BooleanVar(
            value=bool(getattr(self.app.config, "overtone_follow_game_tier", False))
        )
        self.follow_tier_check = FlatCheckBox(
            opts,
            text="实验：不传 -krqlv，跟随游戏档位（已知会让封装卡在启动前，别开）",
            variable=self.follow_tier_var,
            command=self._on_follow_tier,
            font=T.Fonts.small,
            text_color=T.TEXT,
            fg_color=T.BLACK,
            hover_color=T.PINK,
            border_color=T.BLACK,
            border_width=T.BORDER_W,
            corner_radius=0,
            checkmark_color=T.WHITE,
            checkbox_width=18,
            checkbox_height=18,
        )
        self.follow_tier_check.grid(
            row=1, column=0, columnspan=4, padx=24, pady=(0, 8), sticky="w"
        )
        self.auto_fallback_var = ctk.BooleanVar(
            value=bool(getattr(self.app.config, "overtone_tier_fallback", True))
        )
        self.auto_fallback_check = FlatCheckBox(
            opts,
            text="启动后 2 分钟内因资源图集缺失崩溃时，自动换档重试",
            variable=self.auto_fallback_var,
            command=self._on_tier_fallback,
            font=T.Fonts.small,
            text_color=T.TEXT,
            fg_color=T.BLACK,
            hover_color=T.PINK,
            border_color=T.BLACK,
            border_width=T.BORDER_W,
            corner_radius=0,
            checkmark_color=T.WHITE,
            checkbox_width=18,
            checkbox_height=18,
        )
        self.auto_fallback_check.grid(
            row=2, column=0, columnspan=4, padx=24, pady=(0, 12), sticky="w"
        )
        row += 1

        # ---- 主启动按钮
        launch_row = FlatFrame(body, fg_color="transparent")
        launch_row.grid(row=row, column=0, sticky="ew", pady=(16, 0))
        launch_row.grid_columnconfigure(0, weight=1)
        self.primary = FlatButton(
            launch_row,
            text="正在准备 ...",
            height=56,
            variant="primary",
            font=T.Fonts.hero_button,
            command=self._on_start,
            state="disabled",
        )
        self.primary.grid(row=0, column=0, sticky="ew")
        row += 1

        self.status = FlatLabel(
            body, text="", anchor="w", justify="left",
            font=T.Fonts.small, text_color=T.TEXT,
        )
        self.status.grid(row=row, column=0, sticky="ew", pady=(10, 0))
        row += 1

        self.progress = ctk.CTkProgressBar(
            body, height=6, corner_radius=0,
            progress_color=T.BLACK, fg_color=T.WHITE,
        )
        self.progress.grid(row=row, column=0, sticky="ew", pady=(8, 0))
        self.progress.set(0)
        self.progress.grid_remove()
        row += 1

        self.download = FlatButton(
            body,
            text="打开鸣潮官网下载",
            height=40,
            variant="secondary",
            command=lambda: webbrowser.open(GAME_DOWNLOAD),
        )
        self.download.grid(row=row, column=0, sticky="ew", pady=(10, 0))
        self.download.grid_remove()
        row += 1

        quick = FlatFrame(body, fg_color="transparent")
        quick.grid(row=row, column=0, sticky="ew", pady=(16, 0))
        for index in range(4):
            quick.grid_columnconfigure(index, weight=1)
        for index, (text, command) in enumerate(
            [
                ("✦  一键修复", self.repair),
                ("◷  一键回退", self.rollback),
                ("↓  导出诊断", self.export_diagnostics),
                ("›_ 打开日志", self.open_logs),
            ]
        ):
            FlatButton(
                quick,
                text=text,
                height=44,
                variant="secondary",
                command=command,
            ).grid(row=0, column=index, padx=(0 if index == 0 else 8, 0), sticky="ew")
        row += 1

        # ---- 运行环境
        row = self._section_header(body, row, "运行环境", "2 / 4 项就绪")
        env_details = FlatFrame(body, fg_color="transparent")
        env_details.grid(row=row, column=0, sticky="ew")
        env_details.grid_columnconfigure(0, weight=1)
        env_details.grid_columnconfigure(1, weight=1)
        self.card_game = StatusCard(env_details, "游戏目录", self.open_settings)
        self.card_game.grid(row=0, column=0, padx=(0, 8), pady=(0, 8), sticky="ew")
        self.card_wwmi = StatusCard(env_details, "WWMI 目录", self.open_settings)
        self.card_wwmi.grid(row=0, column=1, padx=(8, 0), pady=(0, 8), sticky="ew")
        self.card_reshade = StatusCard(env_details, "ReShade 滤镜", self.open_settings)
        self.card_reshade.grid(row=1, column=0, padx=(0, 8), sticky="ew")
        self.card_addon = StatusCard(env_details, "WWMI-DX12 Add-on", self.deploy)
        self.card_addon.grid(row=1, column=1, padx=(8, 0), sticky="ew")

        self._update_hero_mode()
        self._update_mode_specific()

    def _mode_card(self, parent, column: int, key: str, title: str, desc: str) -> None:
        glyphs = {"dx11": "▤", "overtone": "✦", "dx12": "▣"}
        badges = {"dx11": "推荐", "overtone": "衣柜", "dx12": "原生"}
        badge_text = badges.get(key, "")
        badge_hl = key == "dx11"

        frame = FlatFrame(
            parent,
            corner_radius=0,
            fg_color=T.WHITE,
            border_width=T.BORDER_W,
            border_color=T.BLACK,
        )
        frame.grid(row=0, column=column, sticky="nsew", padx=(0 if column == 0 else 8, 0))
        frame.grid_columnconfigure(0, weight=1)

        top = FlatFrame(frame, fg_color="transparent")
        top.grid(row=0, column=0, sticky="ew", padx=16, pady=(16, 10))
        top.grid_columnconfigure(0, weight=1)
        icon_frame = FlatFrame(
            top, width=40, height=40, fg_color=T.WHITE,
            border_width=T.BORDER_W, border_color=T.BLACK, corner_radius=0,
        )
        icon_frame.grid(row=0, column=0, sticky="w")
        icon_frame.grid_propagate(False)
        icon_label = FlatLabel(
            icon_frame, text=glyphs.get(key, "◆"),
            font=ctk.CTkFont(size=16, weight="bold"),
            fg_color=T.WHITE, text_color=T.BLACK,
        )
        icon_label.place(relx=0.5, rely=0.5, anchor="center")

        check_frame = FlatFrame(
            top, width=22, height=22, fg_color=T.WHITE,
            border_width=T.BORDER_W, border_color=T.BLACK, corner_radius=0,
        )
        check_frame.grid(row=0, column=1, sticky="ne")
        check_frame.grid_propagate(False)
        check_mark = FlatLabel(
            check_frame, text="", font=ctk.CTkFont(size=11, weight="bold"),
            fg_color="transparent", text_color=T.WHITE,
        )
        check_mark.place(relx=0.5, rely=0.5, anchor="center")

        name_row = FlatFrame(frame, fg_color="transparent")
        name_row.grid(row=1, column=0, sticky="ew", padx=16)
        clean_title = title.replace("（推荐）", "").replace(" 版本", "")
        title_label = FlatLabel(
            name_row, text=clean_title, anchor="w",
            font=T.Fonts.button, text_color=T.BLACK,
        )
        title_label.pack(side="left")
        badge = FlatLabel(
            name_row, text=badge_text, height=22, corner_radius=0,
            font=T.Fonts.small,
            fg_color=T.YELLOW if badge_hl else T.BLACK,
            text_color=T.BLACK if badge_hl else T.WHITE,
        )
        badge.pack(side="left", padx=(8, 0))

        desc_label = FlatLabel(
            frame, text=desc, anchor="w", justify="left", wraplength=200,
            font=T.Fonts.small, text_color=T.BLACK, fg_color=T.WHITE,
        )
        desc_label.grid(row=2, column=0, sticky="ew", padx=16, pady=(8, 12))

        tags_frame = FlatFrame(frame, fg_color="transparent")
        tags_frame.grid(row=3, column=0, sticky="w", padx=16, pady=(0, 16))
        tag_texts = {
            "dx11": ("3DMigoto", "ReShade", "DLSS5"),
            "overtone": ("Timbre 原生", "按角色", "热重载"),
            "dx12": ("DX12", "WWMI", "ReShade"),
        }.get(key, ())
        tag_labels = []
        for index, tag in enumerate(tag_texts):
            label = FlatLabel(
                tags_frame, text=tag, height=22, corner_radius=0,
                font=T.Fonts.small, fg_color=T.BLACK, text_color=T.WHITE,
            )
            label.grid(row=0, column=index, padx=(0 if index == 0 else 6, 0))
            tag_labels.append(label)

        card = {
            "frame": frame,
            "top": top,
            "icon_frame": icon_frame,
            "icon": icon_label,
            "top": top,
            "check_frame": check_frame,
            "check_mark": check_mark,
            "name_row": name_row,
            "title": title_label,
            "badge": badge,
            "badge_hl": badge_hl,
            "desc": desc_label,
            "tags_frame": tags_frame,
            "tags": tag_labels,
        }
        self.mode_cards[key] = card
        widgets = [
            frame, top, icon_frame, icon_label, check_frame, check_mark,
            name_row, title_label, badge, desc_label, tags_frame, *tag_labels,
        ]
        for widget in widgets:
            widget.configure(cursor="hand2")
            widget.bind("<Button-1>", lambda _e, k=key: self._select_mode(k))
            widget.bind("<Enter>", lambda _e, k=key: self._hover_mode(k, True))
            widget.bind("<Leave>", lambda _e, k=key: self._hover_mode(k, False))
        self._paint_mode_card(card, self.mode_var.get() == key, self.mode_var.get() == key)

    def _paint_mode_card(self, card, active: bool, dark: bool) -> None:
        visual = (bool(active), bool(dark))
        if card.get("_painted") == visual:
            return
        card["_painted"] = visual
        try:
            dark_bg = T.BLACK if dark else T.WHITE
            card["frame"].configure(fg_color=dark_bg)
            if "top" in card:
                card["top"].configure(fg_color=dark_bg)
            card["name_row"].configure(fg_color=dark_bg)
            card["tags_frame"].configure(fg_color=dark_bg)
            card["title"].configure(
                text_color=T.WHITE if dark else T.BLACK,
                fg_color=dark_bg,
            )
            card["desc"].configure(
                text_color=T.WHITE if dark else T.BLACK,
                fg_color=dark_bg,
            )
            card["icon_frame"].configure(border_color=T.WHITE if dark else T.BLACK)
            check_bg = T.PINK if active else (T.BLACK if dark else T.WHITE)
            card["check_frame"].configure(
                fg_color=check_bg,
                border_color=T.PINK if active else (T.WHITE if dark else T.BLACK),
            )
            card["check_mark"].configure(
                text="✓" if dark else "", text_color=T.WHITE, fg_color=check_bg
            )
            if card["badge_hl"]:
                card["badge"].configure(fg_color=T.YELLOW, text_color=T.BLACK)
            else:
                card["badge"].configure(
                    fg_color=T.WHITE if dark else T.BLACK,
                    text_color=T.BLACK if dark else T.WHITE,
                )
            for tag in card["tags"]:
                tag.configure(
                    fg_color=T.WHITE if dark else T.BLACK,
                    text_color=T.BLACK if dark else T.WHITE,
                )
        except Exception:
            pass

    def _hover_mode(self, key: str, hovering: bool) -> None:
        if self._busy or key not in self.mode_cards:
            return
        if self.mode_var.get() == key:
            return
        self._paint_mode_card(self.mode_cards[key], False, hovering)

    def _highlight_mode(self, key: str) -> None:
        for name, card in self.mode_cards.items():
            self._paint_mode_card(card, name == key, name == key)
        self._update_hero_mode()

    def _update_hero_mode(self) -> None:
        key = self.mode_var.get()
        if getattr(self, "_hero_mode_key", None) == key:
            return
        self._hero_mode_key = key
        glyphs = {"dx11": "▤", "overtone": "✦", "dx12": "▣"}
        tags_map = {
            "dx11": ("3DMigoto", "ReShade", "DLSS5"),
            "overtone": ("Timbre 原生", "按角色", "热重载"),
            "dx12": ("DX12", "WWMI", "ReShade"),
        }
        desc_map = {item[0]: item[2] for item in MODE_OPTIONS}
        if not hasattr(self, "hero_mode_name"):
            return
        self.hero_mode_icon.configure(text=glyphs.get(key, "◆"))
        self.hero_mode_name.configure(text=MODE_LABELS.get(key, "DX11 XXMI"))
        self.hero_mode_desc.configure(text=desc_map.get(key, ""))
        tags = tags_map.get(key, ())
        boxes = getattr(self, "_hero_tag_widgets", None)
        if boxes is None:
            boxes = []
            for index in range(3):
                box = FlatFrame(
                    self.hero_tags, fg_color=T.BLACK, height=24,
                    border_width=T.BORDER_W, border_color=T.WHITE, corner_radius=0,
                )
                box.grid(
                    row=0, column=index, sticky="nsew",
                    padx=(0 if index == 0 else 4, 0),
                )
                box.grid_propagate(False)
                label = FlatLabel(
                    box, text="", height=20, font=T.Fonts.small,
                    fg_color=T.BLACK, text_color=T.WHITE, corner_radius=0,
                )
                label.pack(fill="both", expand=True)
                boxes.append((box, label))
            self._hero_tag_widgets = boxes
        for index, (box, label) in enumerate(boxes):
            text = tags[index] if index < len(tags) else ""
            try:
                label.configure(text=text)
            except Exception:
                pass

    def _update_mode_specific(self) -> None:
        overtone = self.mode_var.get() == "overtone"
        if getattr(self, "_overtone_specific", None) == overtone:
            return
        self._overtone_specific = overtone
        state = "normal" if overtone else "disabled"
        for widget in (self.follow_tier_check, self.auto_fallback_check):
            try:
                widget.configure(state=state)
            except Exception:
                pass

    # ------------------------------------------------------------------ modes
    def _start_text(self, key: str) -> str:
        label = self.window._START_LABELS.get(key, key.upper())
        return f"用 {label} 开始游戏"

    def _select_mode(self, key: str) -> None:
        if self._busy:
            return
        if self._overtone_only and key != "overtone":
            return
        self.mode_var.set(key)
        self.app.config.mode = key
        self.app.save_config()
        self._highlight_mode(key)
        self._update_mode_specific()
        if self._start_ready and not self._busy:
            self.primary.configure(
                text=self._start_text(key), state="normal", command=self._on_start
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
            self.status.configure(text=text)

    def _thread_status(self, text: str) -> None:
        self._post(lambda: self._set_status(text))

    def _thread_progress(self, message: str, current: int, total: int) -> None:
        self._post(lambda: self._update_progress(message, current, total))

    def _update_progress(self, message: str, current: int, total: int) -> None:
        self.status.configure(text=message)
        self.progress.grid()
        if total > 0:
            self.progress.configure(mode="determinate")
            self.progress.set(max(0.0, min(1.0, current / total)))
        else:
            self.progress.configure(mode="indeterminate")
            self.progress.start()

    def set_pending_intake(self, names: tuple[str, ...]) -> None:
        """Show Mods the hot import could not describe (restart to apply)."""
        if not names:
            return
        shown = "、".join(names[:3]) + (" …" if len(names) > 3 else "")
        self.status.configure(
            text=(
                f"检测到 {len(names)} 个新 Mod（{shown}）：Timbre 在游戏运行时"
                "拒绝导入，点『尝试 DX12 Overtone』会关闭游戏、自动导入后再启动"
            )
        )

    def _set_banner(self, text: str, tone: str) -> None:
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
    def _check_updates_async(self) -> None:
        """One background check for an upstream Timbre update (never installs)."""
        if self._update_checked:
            return
        self._update_checked = True
        if not bool(getattr(self.app.config, "overtone_update_check", True)):
            return
        dual = getattr(self.app, "dual_mode", None)
        checker = getattr(dual, "check_overtone_update", None)
        if checker is None:
            return
        self._thread(checker, self._updates_checked, lambda _exc: None)

    def _updates_checked(self, result) -> None:
        if not isinstance(result, dict) or result.get("error"):
            return
        update = result.get("update")
        if not update:
            return
        self._update_info = update
        version = ""
        if isinstance(update, dict):
            version = str(
                update.get("version")
                or update.get("name")
                or update.get("id")
                or ""
            )
        elif isinstance(update, str):
            version = update
        label = f"更新 {version}".strip() if version else "更新"
        self.window.show_update_button(label[:18], self._on_update_click)

    def _on_update_click(self) -> None:
        if self._updating or self._busy:
            return
        dual = getattr(self.app, "dual_mode", None)
        installer = getattr(dual, "install_overtone_update", None)
        if installer is None:
            return
        detail = ""
        if isinstance(self._update_info, dict):
            detail = str(
                self._update_info.get("version")
                or self._update_info.get("name")
                or self._update_info.get("id")
                or ""
            )
        if detail:
            prompt = (
                f"检测到 Timbre 新版本 {detail}。\n\n"
                "将使用 Timbre 自己的更新包安装，安装完成后后台会重启。现在更新吗？"
            )
        else:
            prompt = (
                "检测到 Timbre 新版本。\n\n"
                "将使用 Timbre 自己的更新包安装，安装完成后后台会重启。现在更新吗？"
            )
        if not ask_confirm(
            self, "更新 Timbre", prompt, confirm_text="立即更新"
        ):
            return
        self._updating = True
        self.window.update_button.configure(state="disabled", text="正在更新 ...")
        self._set_status("正在通过 Timbre 更新包更新（可能需要几十秒）...")
        self._thread(installer, self._update_done, self._update_failed)

    def _update_done(self, result) -> None:
        self._updating = False
        self.window.update_button.configure(state="normal", text="已更新")
        self.window.hide_update_button()
        self._update_info = None
        self._set_status("Timbre 更新完成，后台已重启。如版本仍未变化请重启启动器。")

    def _update_failed(self, exc: Exception) -> None:
        self._updating = False
        self.window.update_button.configure(state="normal", text="重试更新")
        self._set_status(f"更新失败：{exc}")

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
        else:
            try:
                self.progress.stop()
            except Exception:
                pass
            self.progress.grid_remove()
        if text is not None:
            self.status.configure(text=text)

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
            ready = overtone_prepared or self._overtone_only
            if self._overtone_only:
                detail = "DX12 Overtone：点开始游戏时部署 Overtone 运行时"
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
            self.card_addon.set(
                True, "Overtone 模式不使用 ReShade / wwmi_dx12；启动时部署 5 个文件"
            )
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
        if not self._ready:
            self._prepare()
            return
        self.start(self.mode_var.get())

    def start(self, target: str) -> None:
        if self._overtone_only:
            target = "overtone"
        elif target not in {"dx11", "dx12", "overtone"}:
            target = self.mode_var.get()
        if self._busy:
            return
        if not self._ready:
            self._prepare()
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
            "before-rollback-*。游戏、XXMI 和 Timbre 会自动结束。\n\n"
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
