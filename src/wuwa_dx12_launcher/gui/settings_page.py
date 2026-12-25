"""Settings page: paths, filters, network/advanced, maintenance."""

from __future__ import annotations

import shutil
import threading
from pathlib import Path
from tkinter import filedialog
from typing import TYPE_CHECKING

import tkinter as tk

import customtkinter as ctk

from ..core.diagnostics import get_logger, setup_logging
from ..core.paths import (
    check_environment,
    clean_path_input,
    detect_game_roots,
    detect_wwmi_dirs,
    detect_xxmi_exe,
    expected_xxmi_exe,
    find_wwmi_near,
    missing_xxmi_parts,
    normalize_game_path,
    normalize_wwmi_selection,
    validate_wwmi_dir,
    xxmi_root_from_wwmi,
)
from ..core.proxy import normalize_proxy_url, test_connection
from ..core.reshade_filters import ensure_light_preset, split_paths
from ..core.xxmi_repair import repair_xxmi
from . import theme as T
from .widgets import (
    FlatButton,
    FlatSegmented,
    FlatSwitch,
    ask_confirm,
    choose_from_list,
    notify,
    show_error,
    show_info,
    show_warning,
)

if TYPE_CHECKING:
    from ..app import Application
    from .app_window import AppWindow


class _StaticTabBar(FlatSegmented):
    """Tab bar copy inside a tab surface: pre-selected, never repaints on click."""

    def _select(self, value: str) -> None:
        if self._state == "disabled":
            return
        if self._command is not None:
            self._command(value)


class SettingsPage(ctk.CTkFrame):
    title = "设置"

    def __init__(self, master, window: "AppWindow") -> None:
        super().__init__(master, fg_color=T.WHITE)
        self.window = window
        self.app: "Application" = window.app
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)

        config = self.app.config
        self.game_var = ctk.StringVar(value=config.game_root)
        self.wwmi_var = ctk.StringVar(value=config.wwmi_dir)
        self.xxmi_var = ctk.StringVar(value=config.xxmi_exe)
        self.extra_args_var = ctk.StringVar(value=config.extra_args)
        self.backup_keep_var = ctk.StringVar(value=str(config.backup_keep))
        self.debug_var = ctk.BooleanVar(value=config.debug_log)
        self.coexist_var = ctk.BooleanVar(value=bool(config.coexist))
        self.coexist_delay_var = ctk.StringVar(value=str(config.coexist_delay_ms))
        self.proxy_mode_var = ctk.StringVar(
            value={"auto": "自动", "manual": "手动", "direct": "直连"}.get(
                config.proxy.normalized_mode(), "自动"
            )
        )
        self.proxy_url_var = ctk.StringVar(value=config.proxy.url)
        self.reshade_enabled_var = ctk.BooleanVar(value=bool(config.reshade_enabled))
        self.reshade_preset_var = ctk.StringVar(value=config.reshade_preset)
        self.reshade_shader_dirs_var = ctk.StringVar(value=config.reshade_shader_dirs)
        self.reshade_preset_dirs_var = ctk.StringVar(value=config.reshade_preset_dirs)
        # Overtone no longer loads ReShade; both options stay off and
        # disabled so a stale config cannot imply otherwise.
        self.reshade_chain_var = ctk.BooleanVar(value=False)
        self.reshade_light_var = ctk.BooleanVar(value=False)
        self.overtone_auto_intake_var = ctk.BooleanVar(
            value=bool(getattr(config, "overtone_auto_intake", True))
        )
        self.overtone_official_var = ctk.BooleanVar(
            value=bool(getattr(config, "overtone_official", False))
        )
        self.status_var = ctk.StringVar(value="")
        # Warn about a Chinese/non-ASCII XXMI path once per page instead of
        # silently replacing the user's choice with the bundled tree.
        self._non_ascii_warned = False

        head = ctk.CTkFrame(self, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", pady=(0, 20))
        head.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            head,
            text="设置",
            anchor="w",
            font=T.Fonts.display,
            text_color=T.BLACK,
        ).grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(
            head,
            text="路径、滤镜、网络与维护。所有更改保存在本地 config.json，切换模式前会自动备份。",
            anchor="w",
            justify="left",
            font=T.Fonts.body,
            text_color=T.BLACK,
        ).grid(row=1, column=0, sticky="w", pady=(6, 0))

        self._tab_names = ("路径", "滤镜", "网络与高级", "维护")
        self.tab_bar = FlatSegmented(
            self,
            values=list(self._tab_names),
            command=self._switch_tab,
        )
        self.tab_bar.grid(row=1, column=0, sticky="w", pady=(0, 16))
        self.tab_bar.set(self._tab_names[0])

        self.tab_body = ctk.CTkFrame(
            self,
            corner_radius=0,
            fg_color=T.WHITE,
            border_width=T.BORDER_W,
            border_color=T.BLACK,
        )
        self.tab_body.grid(row=2, column=0, sticky="nsew")
        self.tab_body.grid_columnconfigure(0, weight=1)
        self.tab_body.grid_rowconfigure(0, weight=1)
        self._tab_builders = {
            "路径": self._build_paths_tab,
            "滤镜": self._build_filters_tab,
            "网络与高级": self._build_network_tab,
            "维护": self._build_maintenance_tab,
        }
        self.tab_frames: dict[str, ctk.CTkScrollableFrame] = {}
        self._tab_tops: dict[str, tk.Toplevel] = {}
        self._tab_bars: dict[str, FlatSegmented] = {}
        self._tabs_activated = False
        self._current_tab = ""
        self.tab_body.bind("<Configure>", self._on_tab_body_configure)
        self._switch_tab(self._tab_names[0])

        footer = ctk.CTkFrame(self, fg_color="transparent")
        footer.grid(row=3, column=0, sticky="ew", pady=(16, 0))
        footer.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            footer,
            textvariable=self.status_var,
            anchor="w",
            justify="left",
            font=T.Fonts.small,
            text_color=T.BLACK,
        ).grid(row=0, column=0, sticky="ew")
        FlatButton(
            footer,
            text="还原",
            width=96,
            height=40,
            variant="secondary",
            command=self._reload_values,
        ).grid(row=0, column=1, padx=(8, 0))
        FlatButton(
            footer,
            text="保存设置",
            width=116,
            height=40,
            variant="primary",
            command=self.save,
        ).grid(row=0, column=2, padx=(8, 0))

        self._update_proxy_state()

    def warm_tab(self, name: str) -> None:
        """Build one tab (its own tab bar + body) in an owned top-level."""
        if name in self.tab_frames:
            return
        top = tk.Toplevel(self.window, bg=T.WHITE)
        top.withdraw()
        top.title("")
        top.overrideredirect(True)
        top.configure(bg=T.WHITE)
        if not getattr(self.window, "_revealed", False):
            try:
                top.attributes("-alpha", 0.0)
            except Exception:
                pass
        holder = ctk.CTkFrame(top, fg_color=T.WHITE)
        holder.pack(fill="both", expand=True)
        bar = _StaticTabBar(
            holder,
            values=list(self._tab_names),
            command=self._switch_tab,
        )
        bar.pack(anchor="w", pady=(0, 16))
        bar.set(name)
        body = ctk.CTkFrame(
            holder,
            corner_radius=0,
            fg_color=T.WHITE,
            border_width=T.BORDER_W,
            border_color=T.BLACK,
        )
        body.pack(fill="both", expand=True)
        frame = ctk.CTkScrollableFrame(body, fg_color=T.WHITE)
        frame.pack(fill="both", expand=True)
        self._tab_tops[name] = top
        self._tab_bars[name] = bar
        self.tab_frames[name] = frame
        try:
            self.window._adopt_top(top)
            self.window._register_satellite(top, 3)
        except Exception:
            pass
        builder = self._tab_builders.get(name)
        if builder is not None:
            builder(frame)

    def _tab_rect(self) -> tuple[int, int, int, int] | None:
        try:
            bw = self.tab_body.winfo_width()
            bh = self.tab_body.winfo_height()
            if bw <= 50 or bh <= 50:
                return None
            x0 = min(self.tab_bar.winfo_rootx(), self.tab_body.winfo_rootx())
            y0 = min(self.tab_bar.winfo_rooty(), self.tab_body.winfo_rooty())
            x1 = max(
                self.tab_bar.winfo_rootx() + self.tab_bar.winfo_width(),
                self.tab_body.winfo_rootx() + bw,
            )
            y1 = self.tab_body.winfo_rooty() + bh
            return (x0, y0, x1 - x0, y1 - y0)
        except Exception:
            return None

    def _sync_tab_geometry(self) -> None:
        rect = self._tab_rect()
        if rect is None:
            return
        x, y, w, h = rect
        for top in self._tab_tops.values():
            try:
                top.geometry(f"{w}x{h}+{x}+{y}")
            except Exception:
                pass

    def _on_tab_body_configure(self, _event=None) -> None:
        if not self._tabs_activated:
            return
        try:
            job = getattr(self, "_tab_sync_job", None)
            if job:
                self.after_cancel(job)
        except Exception:
            pass
        try:
            self._tab_sync_job = self.after(10, self._sync_tab_geometry)
        except Exception:
            self._sync_tab_geometry()

    def activate_surfaces(self) -> None:
        """Map all tab surfaces below the active page (called at page activation)."""
        rect = self._tab_rect()
        if rect is None:
            try:
                self.after(20, self.activate_surfaces)
            except Exception:
                pass
            return
        x, y, w, h = rect
        for name, top in self._tab_tops.items():
            try:
                top.geometry(f"{w}x{h}+{x}+{y}")
                top.deiconify()
            except Exception:
                pass
        self._tabs_activated = True
        try:
            self.window._refresh_satellites()
        except Exception:
            pass
        self.raise_active_tab()

    def raise_active_tab(self) -> None:
        if not self._tabs_activated:
            self.activate_surfaces()
            return
        name = self._current_tab or self._tab_names[0]
        top = self._tab_tops.get(name)
        if top is not None:
            try:
                self.window._raise_top_level_window(top)
            except Exception:
                pass

    def _switch_tab(self, name: str) -> None:
        self.warm_tab(name)
        self._current_tab = name
        if self._tabs_activated:
            self._sync_tab_geometry()
            top = self._tab_tops.get(name)
            if top is not None:
                try:
                    self.window._raise_top_level_window(top)
                except Exception:
                    pass

    def _reload_values(self) -> None:
        config = self.app.config
        self.game_var.set(config.game_root)
        self.wwmi_var.set(config.wwmi_dir)
        self.xxmi_var.set(config.xxmi_exe)
        self.extra_args_var.set(config.extra_args)
        self.backup_keep_var.set(str(config.backup_keep))
        self.debug_var.set(config.debug_log)
        self.coexist_var.set(bool(config.coexist))
        self.coexist_delay_var.set(str(config.coexist_delay_ms))
        self.proxy_mode_var.set(
            {"auto": "自动", "manual": "手动", "direct": "直连"}.get(
                config.proxy.normalized_mode(), "自动"
            )
        )
        self.proxy_url_var.set(config.proxy.url)
        self.reshade_enabled_var.set(bool(config.reshade_enabled))
        self.reshade_preset_var.set(config.reshade_preset)
        self.reshade_shader_dirs_var.set(config.reshade_shader_dirs)
        self.reshade_preset_dirs_var.set(config.reshade_preset_dirs)
        self.overtone_auto_intake_var.set(
            bool(getattr(config, "overtone_auto_intake", True))
        )
        self.overtone_official_var.set(
            bool(getattr(config, "overtone_official", False))
        )
        self._update_proxy_state()
        self._refresh_preset_menu()
        self.status_var.set("已还原为当前保存的设置")

    # ------------------------------------------------------------------ helpers
    def _path_row(self, parent, row: int, label: str, variable, browse, detect) -> None:
        frame = ctk.CTkFrame(parent, fg_color="transparent")
        frame.grid(row=row, column=0, sticky="ew", padx=12, pady=8)
        frame.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(
            frame, text=label, width=96, anchor="w",
            font=T.Fonts.body, text_color=T.TEXT,
        ).grid(row=0, column=0, padx=(0, 8), sticky="w")
        ctk.CTkEntry(
            frame,
            textvariable=variable,
            height=38,
            corner_radius=0,
            border_width=T.BORDER_W,
            fg_color=T.WHITE,
            border_color=T.BLACK,
            text_color=T.BLACK,
            font=T.Fonts.body,
        ).grid(row=0, column=1, sticky="ew", padx=(0, 8))
        FlatButton(
            frame, text="浏览", width=62, height=34, command=browse,
            **T.secondary_button_kwargs(),
        ).grid(row=0, column=2, padx=(0, 6))
        FlatButton(
            frame, text="检测", width=62, height=34, command=detect,
            **T.secondary_button_kwargs(),
        ).grid(row=0, column=3)

    def _help_label(self, parent, text: str, **grid_kwargs):
        label = ctk.CTkLabel(
            parent,
            text=text,
            justify="left",
            anchor="w",
            wraplength=540,
            font=T.Fonts.small,
            text_color=T.BLACK,
        )
        label.grid(**grid_kwargs)
        return label

    def _card(self, parent, row: int, **grid_kwargs):
        frame = ctk.CTkFrame(
            parent,
            corner_radius=0,
            fg_color=T.WHITE,
            border_width=T.BORDER_W,
            border_color=T.BLACK,
        )
        frame.grid(row=row, sticky="ew", **grid_kwargs)
        return frame

    def _checkbox(self, parent, text: str, variable, **kwargs):
        kwargs.setdefault("font", T.Fonts.body)
        kwargs.setdefault("text_color", T.BLACK)
        kwargs.setdefault("text_color_disabled", T.BLACK)
        kwargs.setdefault("fg_color", T.BLACK)
        kwargs.setdefault("hover_color", T.PINK)
        kwargs.setdefault("border_color", T.BLACK)
        kwargs.setdefault("border_width", T.BORDER_W)
        kwargs.setdefault("corner_radius", 0)
        kwargs.setdefault("checkmark_color", T.WHITE)
        kwargs.setdefault("checkbox_width", 18)
        kwargs.setdefault("checkbox_height", 18)
        return ctk.CTkCheckBox(parent, text=text, variable=variable, **kwargs)

    # ------------------------------------------------------------------ paths
    def _build_paths_tab(self, parent) -> None:
        parent.grid_columnconfigure(0, weight=1)
        self._help_label(
            parent,
            "游戏根目录应包含 Wuthering Waves.exe、Client、Engine。\n"
            "WWMI 目录应包含 d3dx.ini 与 Core\\WWMI。",
            row=0, column=0, sticky="ew", padx=14, pady=(12, 4),
        )
        self._path_row(parent, 1, "游戏根目录", self.game_var, self._browse_game, self._detect_game)
        self._path_row(parent, 2, "WWMI 目录", self.wwmi_var, self._browse_wwmi, self._detect_wwmi)
        self._path_row(parent, 3, "XXMI 启动器", self.xxmi_var, self._browse_xxmi, self._detect_xxmi)

        hint = ctk.CTkFrame(
            parent, corner_radius=0, fg_color=T.WHITE,
            border_width=T.BORDER_W, border_color=T.BLACK,
        )
        hint.grid(row=4, column=0, sticky="ew", padx=14, pady=(16, 8))
        self._help_label(
            hint,
            "提示：留空表示自动检测。自动检测会读取 Kuro 启动器、XXMI 配置、Steam/Epic 库。",
            row=0, column=0, sticky="ew", padx=12, pady=10,
        )

        auto = ctk.CTkFrame(parent, fg_color="transparent")
        auto.grid(row=5, column=0, sticky="ew", padx=14, pady=(4, 12))
        self._checkbox(
            auto,
            "启动 Overtone 时自动导入新 Mod（便携包自带 Timbre，推荐）",
            self.overtone_auto_intake_var,
        ).pack(anchor="w")
        ctk.CTkLabel(
            auto,
            text=(
                "JASM/XXMI 新装的 Mod 需要 Timbre 生成 overtone.mod.toml；"
                "勾选后启动前自动完成，Home 里直接可见。"
            ),
            justify="left",
            anchor="w",
            wraplength=540,
            text_color=T.TEXT_MUTED,
            font=T.Fonts.small,
        ).pack(anchor="w", pady=(4, 0))
        self._checkbox(
            auto,
            "跟随官方 Overtone/Timbre（不锁版本，使用官方 payload）",
            self.overtone_official_var,
        ).pack(anchor="w", pady=(12, 0))
        ctk.CTkLabel(
            auto,
            text=(
                "开启后不再部署内置 26.1223.0 运行时，也不校验固定哈希；"
                "五个文件取自 %APPDATA%\\Overtone\\payload，由官方 Timbre 随版本更新。"
                "自动导入交给官方 Timbre（上面的自动导入选项在此模式下不生效），"
                "游戏运行中的热导入也会停用。官方新版已带 zh-CN 翻译表，"
                "界面语言仍按 [Overtone] Language 自动选择。"
            ),
            justify="left",
            anchor="w",
            wraplength=540,
            text_color=T.TEXT_MUTED,
            font=T.Fonts.small,
        ).pack(anchor="w", pady=(4, 0))

    # ------------------------------------------------------------- filters
    def _preset_roots(self) -> list[Path]:
        roots: list[Path] = []
        try:
            roots.append(self.app.paths.presets)
        except Exception:
            pass
        for value in split_paths(self.reshade_preset_dirs_var.get()):
            roots.append(Path(value))
        wwmi = self.wwmi_var.get().strip()
        if wwmi:
            reshade = Path(wwmi) / "reshade"
            roots.append(reshade / "presets")
            roots.append(reshade)
        game_root = self.app.config.game_root
        if game_root:
            win64 = Path(game_root) / "Client" / "Binaries" / "Win64"
            roots.append(win64 / "presets")
            roots.append(win64)
        unique: dict[str, Path] = {}
        for root in roots:
            unique.setdefault(str(root).lower(), root)
        return [root for root in unique.values() if root.is_dir()]

    def _collect_presets(self) -> list[Path]:
        presets: list[Path] = []
        seen: set[str] = set()
        for root in self._preset_roots():
            try:
                files = sorted(root.glob("*.ini"))
            except OSError:
                continue
            for path in files:
                key = str(path).lower()
                if key in seen or path.name.lower() == "reshade.ini":
                    continue
                seen.add(key)
                presets.append(path)
        return presets

    def _refresh_preset_menu(self) -> None:
        if not hasattr(self, "preset_menu"):
            return
        presets = self._collect_presets()
        labels = ["（沿用 ReShade.ini 当前预设）"] + [p.stem for p in presets]
        self._preset_map = {p.stem: p for p in presets}
        self.preset_menu.configure(values=labels)
        current = self.reshade_preset_var.get().strip()
        selected = "（沿用 ReShade.ini 当前预设）"
        if current:
            for path in presets:
                if str(path).lower() == current.lower() or path.stem == current:
                    selected = path.stem
                    break
            else:
                selected = Path(current).stem if Path(current).suffix else current
        self.preset_menu.set(selected)

    def _on_preset_selected(self, label: str) -> None:
        if label.startswith("（"):
            self.reshade_preset_var.set("")
            return
        path = getattr(self, "_preset_map", {}).get(label)
        self.reshade_preset_var.set(str(path) if path else label)

    def _add_shader_dir(self) -> None:
        path = filedialog.askdirectory(parent=self, title="选择 ReShade Shaders 目录")
        if not path:
            return
        current = self.reshade_shader_dirs_var.get().strip()
        self.reshade_shader_dirs_var.set(f"{current};{path}" if current else path)

    def _add_preset_dir(self) -> None:
        path = filedialog.askdirectory(parent=self, title="选择 ReShade 预设目录")
        if not path:
            return
        current = self.reshade_preset_dirs_var.get().strip()
        self.reshade_preset_dirs_var.set(f"{current};{path}" if current else path)
        self._refresh_preset_menu()

    def _build_filters_tab(self, parent) -> None:
        parent.grid_columnconfigure(0, weight=1)
        box = ctk.CTkFrame(parent, fg_color="transparent")
        box.grid(row=0, column=0, sticky="nsew", padx=14, pady=14)
        box.grid_columnconfigure(1, weight=1)

        self._help_label(
            box,
            "启动前把 Shader 搜索路径与预设写进对应模式的 ReShade.ini。\n"
            "DX11 用 WWMI\\reshade\\ReShade.ini；DX12 用 Win64\\ReShade.ini；"
            "Overtone 模式不加载 ReShade；DX11/DX12 各自使用自己的 ReShade。",
            row=0, column=0, columnspan=3, sticky="w", pady=(0, 10),
        )

        self._checkbox(
            box, "启用 ReShade 滤镜", self.reshade_enabled_var,
            onvalue=True, offvalue=False,
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(0, 8))

        ctk.CTkLabel(
            box, text="预设", width=96, anchor="w",
            font=T.Fonts.body, text_color=T.TEXT,
        ).grid(row=2, column=0, sticky="w", pady=6)
        preset_wrap = ctk.CTkFrame(
            box, fg_color=T.WHITE, border_width=T.BORDER_W,
            border_color=T.BLACK, corner_radius=0,
        )
        preset_wrap.grid(row=2, column=1, sticky="ew", padx=(0, 8), pady=6)
        preset_wrap.grid_columnconfigure(0, weight=1)
        self.preset_menu = ctk.CTkOptionMenu(
            preset_wrap,
            values=["（沿用 ReShade.ini 当前预设）"],
            command=self._on_preset_selected,
            width=360,
            height=34,
            corner_radius=0,
            fg_color=T.WHITE,
            button_color=T.WHITE,
            button_hover_color=T.YELLOW,
            text_color=T.BLACK,
            dropdown_fg_color=T.WHITE,
            dropdown_hover_color=T.YELLOW,
            dropdown_text_color=T.BLACK,
            font=T.Fonts.body,
        )
        self.preset_menu.grid(row=0, column=0, sticky="ew", padx=2, pady=2)
        FlatButton(
            box, text="刷新", width=62, height=34,
            command=self._refresh_preset_menu,
            **T.secondary_button_kwargs(),
        ).grid(row=2, column=2, sticky="e", pady=6)

        ctk.CTkLabel(
            box, text="Shaders", width=96, anchor="w",
            font=T.Fonts.body, text_color=T.TEXT,
        ).grid(row=3, column=0, sticky="w", pady=6)
        ctk.CTkEntry(
            box, textvariable=self.reshade_shader_dirs_var,
            corner_radius=0, border_width=T.BORDER_W, fg_color=T.WHITE,
            border_color=T.BLACK, text_color=T.BLACK, font=T.Fonts.body,
        ).grid(row=3, column=1, sticky="ew", padx=(0, 8), pady=6)
        FlatButton(
            box, text="添加", width=62, height=34, command=self._add_shader_dir,
            **T.secondary_button_kwargs(),
        ).grid(row=3, column=2, sticky="e", pady=6)

        ctk.CTkLabel(
            box, text="预设目录", width=96, anchor="w",
            font=T.Fonts.body, text_color=T.TEXT,
        ).grid(row=4, column=0, sticky="w", pady=6)
        ctk.CTkEntry(
            box, textvariable=self.reshade_preset_dirs_var,
            corner_radius=0, border_width=T.BORDER_W, fg_color=T.WHITE,
            border_color=T.BLACK, text_color=T.BLACK, font=T.Fonts.body,
        ).grid(row=4, column=1, sticky="ew", padx=(0, 8), pady=6)
        FlatButton(
            box, text="添加", width=62, height=34, command=self._add_preset_dir,
            **T.secondary_button_kwargs(),
        ).grid(row=4, column=2, sticky="e", pady=6)

        self._checkbox(
            box,
            "Overtone 模式加载 ReShade（已停用：Overtone 不再链式加载）",
            self.reshade_chain_var, onvalue=True, offvalue=False, state="disabled",
        ).grid(row=5, column=0, columnspan=3, sticky="w", pady=(10, 4))

        self._checkbox(
            box,
            "Overtone 链式时使用轻量预设（已停用）",
            self.reshade_light_var, onvalue=True, offvalue=False, state="disabled",
        ).grid(row=6, column=0, columnspan=3, sticky="w", pady=(2, 4))
        self._help_label(
            box,
            "Overtone 模式不加载 ReShade：不部署 dxgi.reshade.dll，也不写滤镜。"
            "DX11 / DX12 的 ReShade 与滤镜保持原样。",
            row=7, column=0, columnspan=3, sticky="w", pady=(0, 4),
        )

        self._help_label(
            box,
            "预设选择留空时保留 ReShade.ini 里已有的 PresetPath；"
            "多个目录用 ; 分隔。",
            row=8, column=0, columnspan=3, sticky="w", pady=(4, 0),
        )

        try:
            ensure_light_preset(self.app.paths.presets)
        except Exception:
            pass
        self._refresh_preset_menu()

    # ------------------------------------------------------- network/advanced
    def _build_network_tab(self, parent) -> None:
        parent.grid_columnconfigure(0, weight=1)

        proxy_frame = ctk.CTkFrame(
            parent, corner_radius=0, fg_color=T.WHITE,
            border_width=T.BORDER_W, border_color=T.BLACK,
        )
        proxy_frame.grid(row=0, column=0, sticky="ew", padx=14, pady=(14, 8))
        proxy_frame.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(
            proxy_frame, text="下载代理", anchor="w", width=96,
            font=T.Fonts.body, text_color=T.TEXT,
        ).grid(row=0, column=0, padx=12, pady=(12, 4), sticky="w")
        self.proxy_segment = FlatSegmented(
            proxy_frame,
            values=["自动", "手动", "直连"],
            variable=self.proxy_mode_var,
            command=lambda _value: self._update_proxy_state(),
        )
        self.proxy_segment.grid(row=0, column=1, padx=12, pady=(12, 4), sticky="w")
        ctk.CTkLabel(
            proxy_frame, text="代理地址", anchor="w", width=96,
            font=T.Fonts.body, text_color=T.TEXT,
        ).grid(row=1, column=0, padx=12, pady=4, sticky="w")
        self.proxy_entry = ctk.CTkEntry(
            proxy_frame,
            textvariable=self.proxy_url_var,
            placeholder_text="http://127.0.0.1:7897",
            height=38,
            corner_radius=0,
            border_width=T.BORDER_W,
            fg_color=T.WHITE,
            border_color=T.BLACK,
            text_color=T.BLACK,
            placeholder_text_color=T.BLACK,
            font=T.Fonts.body,
        )
        self.proxy_entry.grid(row=1, column=1, padx=12, pady=4, sticky="ew")
        self.proxy_test_button = FlatButton(
            proxy_frame, text="测试连接", width=94, height=34,
            command=self._test_proxy,
            **T.secondary_button_kwargs(),
        )
        self.proxy_test_button.grid(row=1, column=2, padx=(0, 12), pady=4)
        self.proxy_status = ctk.CTkLabel(
            proxy_frame,
            text="",
            anchor="w",
            justify="left",
            text_color=T.BLACK,
            font=T.Fonts.small,
        )
        self.proxy_status.grid(row=2, column=0, columnspan=3, padx=12, pady=(0, 10), sticky="ew")

        advanced = ctk.CTkFrame(
            parent, corner_radius=0, fg_color=T.WHITE,
            border_width=T.BORDER_W, border_color=T.BLACK,
        )
        advanced.grid(row=1, column=0, sticky="ew", padx=14, pady=8)
        advanced.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(
            advanced, text="调试日志", anchor="w", width=96,
            font=T.Fonts.body, text_color=T.TEXT,
        ).grid(row=0, column=0, padx=12, pady=(12, 4), sticky="w")
        debug_row = ctk.CTkFrame(advanced, fg_color="transparent")
        debug_row.grid(row=0, column=1, padx=12, pady=(12, 4), sticky="w")
        FlatSwitch(debug_row, variable=self.debug_var).grid(row=0, column=0, padx=(0, 10))
        ctk.CTkLabel(
            debug_row, text="写入更多启动器日志",
            font=T.Fonts.body, text_color=T.BLACK,
        ).grid(row=0, column=1, sticky="w")
        ctk.CTkLabel(
            advanced, text="备份保留", anchor="w", width=96,
            font=T.Fonts.body, text_color=T.TEXT,
        ).grid(row=1, column=0, padx=12, pady=4, sticky="w")
        ctk.CTkEntry(
            advanced, textvariable=self.backup_keep_var, width=80,
            corner_radius=0, border_width=T.BORDER_W, fg_color=T.WHITE,
            border_color=T.BLACK, text_color=T.BLACK, font=T.Fonts.body,
        ).grid(row=1, column=1, padx=12, pady=4, sticky="w")
        ctk.CTkLabel(
            advanced, text="附加参数", anchor="w", width=96,
            font=T.Fonts.body, text_color=T.TEXT,
        ).grid(row=2, column=0, padx=12, pady=(4, 12), sticky="w")
        ctk.CTkEntry(
            advanced,
            textvariable=self.extra_args_var,
            placeholder_text="例如 -SkipSplash",
            corner_radius=0, border_width=T.BORDER_W, fg_color=T.WHITE,
            border_color=T.BLACK, text_color=T.BLACK, font=T.Fonts.body,
        ).grid(row=2, column=1, padx=12, pady=(4, 12), sticky="ew")
        self._help_label(
            advanced,
            "DX12 模式会强制保留 -dx12 与 -krqlv，附加参数里的同名项会被忽略。",
            row=3, column=0, columnspan=2, sticky="ew", padx=12, pady=(0, 10),
        )

    # ----------------------------------------------------------- maintenance
    def _build_maintenance_tab(self, parent) -> None:
        parent.grid_columnconfigure(0, weight=1)
        grid = ctk.CTkFrame(parent, fg_color="transparent")
        grid.grid(row=0, column=0, sticky="nsew", padx=14, pady=14)
        grid.grid_columnconfigure(0, weight=1)
        grid.grid_columnconfigure(1, weight=1)

        buttons = [
            ("重新检测并刷新", self._recheck),
            ("恢复备份", self._restore_backup),
            ("清除 Engine.ini 只读", self._clear_readonly),
            ("清理下载缓存", self._clear_cache),
            ("打开启动器日志", lambda: self.app.launcher.open_path(self.app.paths.logs)),
            ("打开 Mods 目录", self._open_mods),
            ("打开 WWMI 目录", self._open_wwmi),
            ("打开游戏 Win64", self._open_win64),
            ("从本地 zip 部署", self._deploy_local_zip),
        ]
        for index, (text, command) in enumerate(buttons):
            FlatButton(
                grid,
                text=text,
                height=46,
                variant="secondary",
                command=self._guard(command),
            ).grid(row=index // 2, column=index % 2, padx=4, pady=4, sticky="ew")

        extra_row = (len(buttons) + 1) // 2
        extra = ctk.CTkFrame(grid, fg_color="transparent")
        extra.grid(
            row=extra_row, column=0, columnspan=2,
            padx=4, pady=(8, 4), sticky="ew",
        )
        extra.grid_columnconfigure(0, weight=1)
        extra.grid_columnconfigure(1, weight=1)
        extra_buttons = [
            ("恢复 DX11 基线", self._restore_baseline),
            ("处理 dxgi 冲突", self._resolve_conflict),
            ("更换 ReShade 代理", self._replace_reshade),
            ("打开 ReShade 下载页", self._open_reshade_page),
        ]
        for index, (text, command) in enumerate(extra_buttons):
            FlatButton(
                extra,
                text=text,
                height=46,
                variant="secondary",
                command=self._guard(command),
            ).grid(row=index // 2, column=index % 2, padx=4, pady=4, sticky="ew")

        coexist_row = ctk.CTkFrame(grid, fg_color="transparent")
        coexist_row.grid(
            row=extra_row + 2,
            column=0,
            columnspan=2,
            padx=4,
            pady=(12, 4),
            sticky="ew",
        )
        coexist_row.grid_columnconfigure(1, weight=1)
        self._checkbox(
            coexist_row,
            "插帧共存（把 3DMigoto 初始化提前到 150ms）",
            self.coexist_var, onvalue=True, offvalue=False,
        ).grid(row=0, column=0, sticky="w")
        self._help_label(
            coexist_row,
            "开启后 NVIDIA App 的 Smooth Motion 与 Mod 可同时工作；"
            "个别机器 150ms 会导致进游戏卡死，可把延迟改成 250/300 再试。",
            row=1, column=0, columnspan=3, sticky="w", pady=(4, 0),
        )
        ctk.CTkLabel(
            coexist_row, text="延迟(ms)", font=T.Fonts.body, text_color=T.TEXT
        ).grid(row=0, column=1, sticky="e", padx=(8, 4))
        ctk.CTkEntry(
            coexist_row, textvariable=self.coexist_delay_var, width=70,
            corner_radius=0, border_width=T.BORDER_W, fg_color=T.WHITE,
            border_color=T.BLACK, text_color=T.BLACK, font=T.Fonts.body,
        ).grid(row=0, column=2, sticky="e")

    def _guard(self, command):
        def wrapped():
            try:
                command()
            except Exception as exc:
                show_error(self, exc)

        return wrapped

    def _update_proxy_state(self) -> None:
        if not hasattr(self, "proxy_entry"):
            return
        manual = self.proxy_mode_var.get() == "手动"
        self.proxy_entry.configure(state="normal" if manual else "disabled")
        self.proxy_test_button.configure(state="normal")

    def _test_proxy(self) -> None:
        mode = self.proxy_mode_var.get()
        if mode == "手动" and not self.proxy_url_var.get().strip():
            show_warning(self, "手动代理需要填写地址")
            return
        self.proxy_status.configure(text="正在测试 ...", text_color=T.TEXT_MUTED)
        self.proxy_test_button.configure(state="disabled")

        class TempProxy:
            def __init__(self, mode: str, url: str) -> None:
                self.mode = mode
                self.url = url

            def normalized_mode(self) -> str:
                return self.mode

        proxy = TempProxy(
            {"自动": "auto", "手动": "manual", "直连": "direct"}[mode],
            self.proxy_url_var.get().strip(),
        )

        def worker() -> None:
            ok, message = test_connection(proxy)
            self.after(0, lambda: self._finish_proxy_test(ok, message))

        threading.Thread(target=worker, daemon=True).start()

    def _finish_proxy_test(self, ok: bool, message: str) -> None:
        self.proxy_status.configure(
            text=message, text_color=T.SUCCESS if ok else T.DANGER
        )
        self.proxy_test_button.configure(state="normal")

    def _browse_game(self) -> None:
        path = filedialog.askdirectory(parent=self, title="选择游戏根目录")
        if not path:
            return
        normalized = normalize_game_path(path)
        if normalized is None:
            show_warning(self, "该目录不是有效的游戏根目录")
            return
        self.game_var.set(str(normalized))

    def _apply_wwmi(self, wwmi: Path) -> None:
        self.wwmi_var.set(str(wwmi))
        launcher = expected_xxmi_exe(wwmi)
        if launcher.is_file():
            self.xxmi_var.set(str(launcher))

    def _reset_conflicts(self) -> None:
        """Force the next prepare to install add-on/runtime into a new XXMI."""
        portable = getattr(self.app, "portable", None)
        if portable is None:
            return
        for marker in portable.data.glob("conflicts-cleaned-*"):
            try:
                marker.unlink()
            except OSError as exc:
                get_logger().warning("设置：删除冲突标记失败 %s: %s", marker, exc)
        try:
            self.app._conflicts_checked = False
        except AttributeError:
            pass

    def _bundled_wwmi(self) -> Path | None:
        portable = getattr(self.app, "portable", None)
        if portable is None:
            return None
        candidate = portable.xxmi / "WWMI"
        try:
            return candidate.resolve() if validate_wwmi_dir(candidate) else None
        except OSError:
            return None

    def _repair_incomplete_xxmi(self, root: Path) -> bool:
        """Fill required files from the payload; True when *root* is now ready."""
        missing = missing_xxmi_parts(root)
        if not missing:
            return True
        portable = getattr(self.app, "portable", None)
        if portable is None:
            return False
        # Record this XXMI as the user's pre-launcher state before repair
        # writes the missing runtime files into it.
        try:
            self.app.capture_first_run(root)
        except Exception:
            pass
        get_logger().info(
            "设置：XXMI 不完整 %s（缺少 %s），尝试从内置 XXMI 自动补全",
            root,
            "、".join(missing),
        )
        copied = repair_xxmi(root, portable.payload)
        remaining = missing_xxmi_parts(root)
        if remaining:
            get_logger().warning(
                "设置：自动补全 XXMI 失败 %s（仍缺少 %s，已复制 %d 个文件）",
                root,
                "、".join(remaining),
                len(copied),
            )
            return False
        get_logger().info(
            "设置：已自动补全 XXMI %s（复制 %d 个文件）", root, len(copied)
        )
        self.status_var.set(f"已自动补全 XXMI：{root}")
        return True

    def _warn_non_ascii(self, root: Path) -> None:
        """Keep the user's Chinese path, but say clearly what may happen."""
        if self._non_ascii_warned:
            return
        self._non_ascii_warned = True
        get_logger().warning(
            "设置：XXMI 路径含非 ASCII 字符 %s；按用户选择保存，"
            "若 DX11 启动失败请改用纯英文路径或内置 XXMI",
            root,
        )
        show_warning(
            self,
            "所选 XXMI 路径包含中文/非 ASCII 字符：\n"
            f"{root}\n\n"
            "部分 3DMigoto/XXMI 版本会因此启动失败。启动器会按你的选择保存并"
            "使用这个目录；如果 DX11 启动后立即退出，请把 XXMI 放到纯英文路径，"
            "或在主界面点“一键修复”改用内置 XXMI。",
        )

    def _fallback_to_bundled(self, root: Path, reason: str) -> bool:
        """Switch the fields to data\\XXMI; True when the bundle exists."""
        bundled = self._bundled_wwmi()
        if bundled is None:
            return False
        get_logger().warning(
            "设置：自选 XXMI %s 不可用（%s），自动改用内置 XXMI %s",
            root,
            reason,
            bundled,
        )
        self._apply_wwmi(bundled)
        self.status_var.set(f"已自动改用内置 XXMI：{bundled}")
        show_warning(
            self,
            f"自选 XXMI 不可用（{reason}）：\n{root}\n\n"
            f"已自动改用内置 XXMI：\n{bundled}\n\n"
            "内置 XXMI 是默认兜底路径，不含你原来的 Mod。",
        )
        return True

    def _warn_incomplete_xxmi(self, root: Path) -> bool:
        """False when *root* cannot drive DX11; falls back to the bundle."""
        missing = missing_xxmi_parts(root)
        if not missing:
            return True
        detail = "、".join(missing)
        get_logger().warning("设置：XXMI 不完整 %s（缺少 %s）", root, detail)
        # Repair before judging the path: the copy is Unicode-safe, and the
        # user may deliberately keep a Chinese folder.  Only fall back when the
        # tree still cannot be made complete.
        if self._repair_incomplete_xxmi(root):
            return True
        if self._fallback_to_bundled(root, f"缺少 {detail}"):
            return False
        show_warning(
            self,
            f"这套 XXMI 不完整，DX11 会启动失败：\n{root}\n"
            f"缺少：{detail}\n\n"
            "自动补全失败，且没有可用的内置 XXMI。"
            "请检查目录写入权限或重新解压完整便携包。",
        )
        return False

    def _browse_wwmi(self) -> None:
        path = filedialog.askdirectory(parent=self, title="选择 WWMI 目录（或 XXMI 根目录）")
        if not path:
            return
        path = clean_path_input(path)
        normalized = normalize_wwmi_selection(path)
        if normalized is None:
            # Picking ...\WWMI\Mods, ...\WWMI\Core or the launcher root is the
            # common case; recover silently before showing a failure dialog.
            nearby = find_wwmi_near(path)
            if nearby is not None:
                get_logger().info("设置：WWMI 选择 %s 自动识别为 %s", path, nearby)
                nearby_root = xxmi_root_from_wwmi(nearby)
                if not str(nearby_root).isascii():
                    self._warn_non_ascii(nearby_root)
                if not self._warn_incomplete_xxmi(nearby_root):
                    return
                self._apply_wwmi(nearby)
                self.status_var.set(f"已自动识别 WWMI 目录：{nearby}")
                return

            missing: list[str] = []
            probe = Path(path)
            if not (probe / "d3dx.ini").is_file() and not (probe / "WWMI" / "d3dx.ini").is_file():
                missing.append("d3dx.ini")
            if not (probe / "Core" / "WWMI").is_dir() and not (probe / "WWMI" / "Core" / "WWMI").is_dir():
                missing.append("Core\\WWMI")
            detail = "、".join(missing) or "d3dx.ini 与 Core\\WWMI"
            get_logger().warning(
                "设置：选择的 WWMI 目录无效 %s（缺少 %s）", path, detail
            )
            bundled = self._bundled_wwmi()
            if bundled is not None:
                use_bundled = ask_confirm(
                    self,
                    "该目录不是 WWMI",
                    f"该目录缺少：{detail}\n\n"
                    f"已检查：{path}\n\n"
                    f"要改为使用完整的内置 XXMI 吗？\n{bundled}\n\n"
                    "内置 XXMI 是默认兜底路径，不含你原来的 Mod；"
                    "要用原来的 Mod 请选择它的 WWMI 目录。",
                    confirm_text="改用内置 XXMI",
                )
                if use_bundled:
                    self._apply_wwmi(bundled)
                    self.status_var.set(f"已改用内置 XXMI：{bundled}")
                else:
                    self.status_var.set("WWMI 目录未修改")
                return
            show_warning(
                self,
                f"该目录缺少：{detail}\n\n"
                f"已检查：{path}\n\n"
                "WWMI 目录要包含 d3dx.ini 和 Core\\WWMI；也可以选 XXMI 根目录"
                "（里面有 WWMI 子目录）。\n\n"
                "如果这是 C:\\XXMI 这类不完整安装，直接选它的 WWMI 目录即可，"
                "启动器会自动补全缺少的运行时文件；\n"
                "内置 XXMI 只作默认兜底，不含你原来的 Mod。",
            )
            return
        get_logger().info("设置：WWMI 目录 %s", normalized)
        normalized_root = xxmi_root_from_wwmi(normalized)
        if not str(normalized_root).isascii():
            self._warn_non_ascii(normalized_root)
        if not self._warn_incomplete_xxmi(normalized_root):
            return
        self._apply_wwmi(normalized)

    def _browse_xxmi(self) -> None:
        path = filedialog.askopenfilename(
            parent=self,
            title="选择 XXMI Launcher.exe",
            filetypes=[("可执行文件", "*.exe"), ("所有文件", "*.*")],
        )
        if not path:
            return
        path = clean_path_input(path)
        parent = Path(path).parent
        if parent.name.lower() == "bin" and parent.parent.name.lower() == "resources":
            root = parent.parent.parent
        elif parent.name.lower() == "bin":
            root = parent.parent
        else:
            root = parent
        wwmi = root / "WWMI"
        if not validate_wwmi_dir(wwmi):
            show_warning(
                self,
                f"这套 XXMI 不完整：{wwmi}\n缺少 d3dx.ini 或 Core\\WWMI。\n\n"
                "保持使用内置 XXMI 即可，主界面“一键修复”会导入旧 Mods。",
            )
            return
        if not str(root).isascii():
            self._warn_non_ascii(root)
        if not self._warn_incomplete_xxmi(root):
            return
        self.xxmi_var.set(path)
        self.wwmi_var.set(str(wwmi.resolve()))

    def _detect_game(self) -> None:
        candidates = detect_game_roots()
        if not candidates:
            show_info(self, "未检测到游戏目录，请手动选择")
            return
        selected = choose_from_list(
            self, "选择游戏目录", candidates, labeler=lambda item: str(item.root)
        )
        if selected is not None:
            self.game_var.set(str(selected.root))

    def _detect_wwmi(self) -> None:
        game_root = normalize_game_path(self.game_var.get()) if self.game_var.get() else None
        candidates = detect_wwmi_dirs(game_root)
        if not candidates:
            show_info(self, "未检测到 WWMI 目录，请先用 XXMI 安装或手动选择")
            return
        selected = choose_from_list(
            self,
            "选择 WWMI 目录",
            candidates,
            labeler=lambda item: f"{item.path}  (版本 {item.version or '未知'})",
        )
        if selected is not None and selected.path is not None:
            self.wwmi_var.set(str(selected.path))

    def _detect_xxmi(self) -> None:
        path = detect_xxmi_exe()
        if path is None:
            show_info(self, "未检测到 XXMI Launcher")
            return
        self.xxmi_var.set(str(path))

    def _recheck(self) -> None:
        self.app.save_config()
        self.window.refresh()
        self.status_var.set("已刷新主界面")

    def _restore_backup(self) -> None:
        self.window.navigate("backup")

    def _restore_baseline(self) -> None:
        launch = self.window.launch_page
        if launch is not None:
            launch.restore_baseline()

    def _resolve_conflict(self) -> None:
        launch = self.window.launch_page
        if launch is not None:
            launch.resolve_conflict()

    def _replace_reshade(self) -> None:
        launch = self.window.launch_page
        if launch is not None:
            launch.replace_reshade()

    def _open_reshade_page(self) -> None:
        launch = self.window.launch_page
        if launch is not None:
            launch.open_reshade_page()

    def _clear_readonly(self) -> None:
        report = check_environment(self.app.config)
        if report.game is None:
            show_warning(self, "未检测到游戏目录")
            return
        self.app.deployer.clear_engine_readonly(report.game)
        self.status_var.set(f"已清除只读：{report.game.engine_ini}")

    def _clear_cache(self) -> None:
        shutil.rmtree(self.app.paths.cache, ignore_errors=True)
        self.app.paths.cache.mkdir(parents=True, exist_ok=True)
        self.status_var.set("下载缓存已清理")

    def _open_mods(self) -> None:
        report = check_environment(self.app.config)
        if report.wwmi.path is None:
            show_warning(self, "未检测到 WWMI 目录")
            return
        self.app.launcher.open_path(report.wwmi.path / "Mods")

    def _open_wwmi(self) -> None:
        report = check_environment(self.app.config)
        if report.wwmi.path is None:
            show_warning(self, "未检测到 WWMI 目录")
            return
        self.app.launcher.open_path(report.wwmi.path)

    def _open_win64(self) -> None:
        report = check_environment(self.app.config)
        if report.game is None:
            show_warning(self, "未检测到游戏目录")
            return
        self.app.launcher.open_path(report.game.win64)

    def _deploy_local_zip(self) -> None:
        report = check_environment(self.app.config)
        if report.game is None or report.wwmi.path is None:
            show_warning(self, "本地 zip 部署需要先配置游戏与 WWMI 目录")
            return
        path = filedialog.askopenfilename(
            parent=self,
            title="选择 wwmi-dx12 发布包 zip",
            filetypes=[("Zip", "*.zip"), ("所有文件", "*.*")],
        )
        if not path:
            return
        try:
            result = self.app.deployer.deploy(
                report.game,
                report.wwmi,
                progress=lambda message, current, total: self.status_var.set(message),
                local_zip=Path(path),
            )
            addon = result.get("addon")
            version = getattr(addon, "version", "") if addon is not None else ""
            notify(self, f"本地部署完成。add-on 版本：{version or '未知'}", "success")
            self.window.refresh()
        except Exception as exc:
            show_error(self, exc)

    def save(self) -> None:
        # Explorer's "copy as path" adds quotes and users paste %VAR% paths;
        # normalize before validating so a pasted path is not silently lost.
        game_text = clean_path_input(self.game_var.get())
        if game_text:
            normalized = normalize_game_path(game_text)
            if normalized is None:
                show_error(self, "游戏根目录无效：需要包含 Wuthering Waves.exe、Client、Engine")
                return
            game_text = str(normalized)

        wwmi_text = clean_path_input(self.wwmi_var.get())
        if wwmi_text:
            if not validate_wwmi_dir(wwmi_text):
                fixed = find_wwmi_near(wwmi_text)
                if fixed is None:
                    show_error(self, "WWMI 目录无效：需要包含 d3dx.ini 与 Core\\WWMI")
                    return
                wwmi_text = str(fixed)
                self.wwmi_var.set(wwmi_text)
            else:
                wwmi_text = str(Path(wwmi_text).resolve())
            xxmi_root = xxmi_root_from_wwmi(wwmi_text)
            # A Chinese folder is the user's choice; warn, do not replace it.
            if not str(xxmi_root).isascii():
                self._warn_non_ascii(xxmi_root)
            missing = missing_xxmi_parts(xxmi_root)
            if missing and self._repair_incomplete_xxmi(xxmi_root):
                missing = []
            if missing:
                if self._fallback_to_bundled(
                    xxmi_root, f"缺少 {'、'.join(missing)}"
                ):
                    wwmi_text = self.wwmi_var.get().strip()
                    self.xxmi_var.set(str(expected_xxmi_exe(wwmi_text)))
                else:
                    get_logger().warning(
                        "设置：拒绝保存不完整的 XXMI %s（缺少 %s）",
                        xxmi_root,
                        "、".join(missing),
                    )
                    show_error(
                        self,
                        f"这套 XXMI 不完整，DX11 会启动失败：\n{xxmi_root}\n"
                        f"缺少：{'、'.join(missing)}\n\n"
                        "自动补全失败，且没有可用的内置 XXMI。"
                        "请检查目录写入权限或重新解压完整便携包。",
                    )
                    return

        xxmi_text = clean_path_input(self.xxmi_var.get())
        if wwmi_text:
            expected = expected_xxmi_exe(wwmi_text)
            if expected.is_file():
                # Follow the WWMI tree.  A pasted WWMI path used to fail here
                # because the entry still held the XXMI.exe from the previous
                # selection ("not the same XXMI"), so the paste looked ignored.
                if xxmi_text:
                    try:
                        same_tree = Path(xxmi_text).resolve() == expected.resolve()
                    except OSError:
                        same_tree = False
                    if not same_tree:
                        get_logger().info(
                            "设置：XXMI 跟随 WWMI 目录更新 %s -> %s",
                            xxmi_text,
                            expected,
                        )
                xxmi_text = str(expected)
                self.xxmi_var.set(xxmi_text)
        if xxmi_text and not Path(xxmi_text).is_file():
            show_error(self, "XXMI Launcher.exe 不存在")
            return

        try:
            keep = max(1, min(100, int(self.backup_keep_var.get().strip() or "10")))
        except ValueError:
            show_error(self, "备份保留数量需要是 1-100 的整数")
            return

        try:
            coexist_delay = int(self.coexist_delay_var.get().strip() or "150")
        except ValueError:
            show_error(self, "插帧共存延迟需要是 50-5000 的整数（毫秒）")
            return
        if not 50 <= coexist_delay <= 5000:
            show_error(self, "插帧共存延迟需要是 50-5000 的整数（毫秒）")
            return

        mode = {"自动": "auto", "手动": "manual", "直连": "direct"}[self.proxy_mode_var.get()]
        url = self.proxy_url_var.get().strip()
        if mode == "manual":
            url = normalize_proxy_url(url)
            if not url:
                show_warning(self, "手动代理地址为空，将按直连处理")

        old_wwmi = self.app.config.wwmi_dir
        old_xxmi = self.app.config.xxmi_exe
        config = self.app.config
        config.game_root = game_text
        config.wwmi_dir = wwmi_text
        config.xxmi_exe = xxmi_text
        # Picking the user's own WWMI must clear a sticky "use the bundle"
        # fallback, or the next bootstrap ignores the folder they just chose.
        portable = getattr(self.app, "portable", None)
        if portable is not None and wwmi_text:
            try:
                chosen = Path(wwmi_text).resolve()
                bundled = (portable.xxmi / "WWMI").resolve()
            except OSError:
                chosen = bundled = None
            if chosen is not None and chosen != bundled:
                config.use_bundled_xxmi = False
        config.extra_args = self.extra_args_var.get().strip()
        config.backup_keep = keep
        config.debug_log = bool(self.debug_var.get())
        config.coexist = bool(self.coexist_var.get())
        config.coexist_delay_ms = coexist_delay
        config.proxy.mode = mode
        config.proxy.url = url
        config.reshade_enabled = bool(self.reshade_enabled_var.get())
        config.reshade_preset = self.reshade_preset_var.get().strip()
        config.reshade_shader_dirs = self.reshade_shader_dirs_var.get().strip()
        config.reshade_preset_dirs = self.reshade_preset_dirs_var.get().strip()
        config.reshade_overtone_chain = bool(self.reshade_chain_var.get())
        config.reshade_light_for_overtone = bool(self.reshade_light_var.get())
        config.overtone_auto_intake = bool(self.overtone_auto_intake_var.get())
        config.overtone_official = bool(self.overtone_official_var.get())
        from ..core.overtone_mods import set_official_mode

        set_official_mode(config.overtone_official)

        self.app.save_config()
        if wwmi_text != old_wwmi or xxmi_text != old_xxmi:
            self._reset_conflicts()
        self.app.backup.keep = keep
        setup_logging(self.app.paths.logs, config.debug_log)
        self.window.refresh()
        self.status_var.set("设置已保存")
        notify(self, "设置已保存", "success")


# Backwards-compatible name: the page used to be a Toplevel window.
SettingsWindow = SettingsPage
