from __future__ import annotations

import threading
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox
from typing import TYPE_CHECKING, Callable

import customtkinter as ctk

from .. import APP_NAME, __version__
from ..core.conflict import find_conflict_files, move_conflicts
from ..core.diagnostics import get_logger, log_error, log_report
from ..core.errors import AppError, ErrorCode
from ..core.paths import check_environment, detect_xxmi_exe
from ..core.reshade_replace import replace_reshade_proxy, validate_reshade_dll
from .backup_window import BackupWindow
from .settings_window import SettingsWindow
from .widgets import StatusCard, show_error, show_info, show_warning

if TYPE_CHECKING:
    from ..app import Application
    from ..core.models import EnvironmentReport

RESHADE_DOWNLOAD = "https://reshade.me/#download"

MODE_LABELS = {"dx12": "DX12 WWMI", "overtone": "DX12 Overtone", "dx11": "DX11 XXMI"}

# The three launch chains, described where the user picks one.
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
MODE_VALUES = list(MODE_LABELS.values())
LABEL_MODES = {label: key for key, label in MODE_LABELS.items()}
TARGET_NAMES = {"dx11": "DX11", "dx12": "DX12", "overtone": "DX12 Overtone"}


class MainWindow(ctk.CTk):
    def __init__(self, app: "Application") -> None:
        super().__init__()
        self.app = app
        self.report: "EnvironmentReport | None" = None
        self._busy = False
        self._log = get_logger()
        self._overtone_only = bool(
            getattr(app, "portable", None)
            and app.portable.overtone_only
        )
        if self._overtone_only:
            self.app.config.mode = "overtone"
        self._update_checked = False
        self._update_info: object | None = None
        self._updating = False
        self.mode_radios: dict[str, ctk.CTkRadioButton] = {}
        self.mode_frames: dict[str, ctk.CTkFrame] = {}
        self._initial_mode = "overtone" if self._overtone_only else (
            self.app.config.mode
            if self.app.config.mode in {"dx11", "dx12", "overtone"}
            else "dx11"
        )

        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")
        self.title(f"{APP_NAME}  v{__version__}")
        self.geometry("1000x820+20+20")
        self.minsize(900, 700)
        self.after(60, self._fit_to_screen)
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)
        self._build()
        self._mods_window = None
        self._setup_drop()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        if app.startup_error:
            self.after(250, lambda: show_error(self, app.startup_error))
        self.after(120, self.refresh)
        self.after(1200, self._check_updates_async)

    def _fit_to_screen(self) -> None:
        """Size the window in physical pixels so 150%+ DPI does not clip it.

        CustomTkinter scales a ``geometry("900x600")`` request again by the
        display scaling factor, which pushed the launcher past the right edge
        of a 1920-wide screen.  Asking Tk directly for the content's requested
        size and clamping it to the work area keeps every control on-screen.
        """
        try:
            self.update_idletasks()
            screen_w = self.winfo_screenwidth()
            screen_h = self.winfo_screenheight()
            width = min(max(self.winfo_reqwidth(), 900), screen_w - 60)
            height = min(max(self.winfo_reqheight(), 640), screen_h - 80)
            self.tk.call("wm", "geometry", self._w, f"{width}x{height}+30+30")
        except Exception:
            pass

    # ------------------------------------------------------------------ update
    def _thread(self, fn, done, error) -> None:
        def worker() -> None:
            try:
                result = fn()
            except BaseException as exc:
                try:
                    self.after(0, lambda exc=exc: error(exc))
                except Exception:
                    pass
            else:
                try:
                    self.after(0, lambda result=result: done(result))
                except Exception:
                    pass

        threading.Thread(target=worker, daemon=True).start()

    def _set_status(self, message: str) -> None:
        self.status_label.configure(text=message)

    # ------------------------------------------------------------------ drop
    def _setup_drop(self) -> None:
        try:
            from ..core.drop_target import enable_drop

            enable_drop(self, self._on_drop_paths)
        except Exception as exc:
            self._log.warning("启用拖放安装失败: %s", exc)

    def _on_drop_paths(self, paths: list[str]) -> None:
        if not paths:
            return
        if self._busy:
            self._set_status("当前有任务进行中，稍后再拖入 Mod。")
            return
        names = "、".join(Path(item).name for item in paths[:3])
        if len(paths) > 3:
            names += " …"
        self._set_busy(True, f"正在安装拖入的 Mod：{names}")
        self._run_async(
            lambda: self.app.install_dropped_mods(
                paths, on_status=self._thread_status
            ),
            self._drop_done,
            self._drop_failed,
        )

    def _drop_done(self, report) -> None:
        self._set_busy(False)
        text = report.summary() if hasattr(report, "summary") else str(report)
        errors = getattr(report, "errors", None) or []
        self._set_banner(text, "#f87171" if errors else "#4ade80")
        self._set_status(text)
        if errors:
            messagebox.showwarning(
                "Mod 安装",
                text + "\n\n" + "\n".join(str(item) for item in errors[:6]),
                parent=self,
            )
        self.refresh()

    def _drop_failed(self, exc: Exception) -> None:
        self._set_busy(False)
        self._handle_error(exc)

    def _check_updates_async(self) -> None:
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
        self.update_button.configure(text=(f"更新 {version}" if version else "更新")[:18])
        self.update_button.grid()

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
        message = (
            f"检测到 Timbre 新版本 {detail}。\n\n" if detail
            else "检测到 Timbre 新版本。\n\n"
        ) + "将使用 Timbre 自己的更新包安装，安装完成后后台会重启。现在更新吗？"
        if not messagebox.askyesno("更新 Timbre", message, parent=self):
            return
        self._updating = True
        self.update_button.configure(state="disabled", text="正在更新 ...")
        self._set_status("正在通过 Timbre 更新包更新（可能需要几十秒）...")
        self._thread(installer, self._update_done, self._update_failed)

    def _update_done(self, result) -> None:
        self._updating = False
        self.update_button.configure(state="normal", text="已更新")
        self.update_button.grid_remove()
        self._update_info = None
        self._set_status("Timbre 更新完成，后台已重启。如版本仍未变化请重启启动器。")

    def _update_failed(self, exc: Exception) -> None:
        self._updating = False
        self.update_button.configure(state="normal", text="重试更新")
        self._set_status(f"更新失败：{exc}")

    def _build(self) -> None:
        hero = ctk.CTkFrame(self, corner_radius=18, fg_color=("gray90", "#0d1520"))
        hero.grid(row=0, column=0, padx=18, pady=(16, 8), sticky="ew")
        hero.grid_columnconfigure(0, weight=1)

        hero_left = ctk.CTkFrame(hero, fg_color="transparent")
        hero_left.grid(row=0, column=0, padx=24, pady=(16, 14), sticky="w")

        title_row = ctk.CTkFrame(hero_left, fg_color="transparent")
        title_row.grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(
            title_row, text="鸣潮", font=ctk.CTkFont(size=32, weight="bold")
        ).grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(
            title_row,
            text="WUTHERING WAVES",
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color=("gray45", "gray55"),
        ).grid(row=0, column=1, padx=(12, 0), pady=(10, 0), sticky="w")

        ctk.CTkLabel(
            hero_left,
            text=(
                "DX12 Overtone 专用版"
                if self._overtone_only
                else "DX11 XXMI  ·  DX12 Overtone  ·  DX12 WWMI　｜　可把 Mod（zip / exe / 文件夹）拖进窗口安装"
            ),
            font=ctk.CTkFont(size=12),
            text_color=("gray40", "gray60"),
            anchor="w",
        ).grid(row=1, column=0, sticky="w", pady=(2, 10))

        chips = ctk.CTkFrame(hero_left, fg_color="transparent")
        chips.grid(row=2, column=0, sticky="w")
        self.mode_chip = ctk.CTkLabel(
            chips,
            text=MODE_LABELS.get(self.app.config.mode, "DX12 Mod"),
            font=ctk.CTkFont(size=11, weight="bold"),
            fg_color=("gray80", "#1b2a3d"),
            corner_radius=10,
            padx=10,
            pady=3,
        )
        self.mode_chip.grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(
            chips,
            text=f"v{__version__}",
            font=ctk.CTkFont(size=11),
            fg_color=("gray85", "#16202c"),
            corner_radius=10,
            padx=10,
            pady=3,
            text_color=("gray30", "gray70"),
        ).grid(row=0, column=1, padx=(8, 0))
        self.update_button = ctk.CTkButton(
            chips,
            text="更新",
            width=96,
            height=26,
            command=self._on_update_click,
        )
        self.update_button.grid(row=0, column=2, padx=(8, 0))
        self.update_button.grid_remove()

        # The banner and the utility button sit on their own full-width rows.
        # A second hero column overflowed the window once the work area was
        # smaller than the content's requested width.
        self.banner = ctk.CTkLabel(
            hero,
            text="正在检测环境 ...",
            anchor="w",
            justify="left",
            wraplength=760,
            font=ctk.CTkFont(size=12),
            text_color=("gray35", "gray70"),
        )
        self.banner.grid(
            row=1, column=0, columnspan=2, padx=24, pady=(0, 6), sticky="ew"
        )

        self.deploy_button = ctk.CTkButton(
            hero,
            text="部署 / 修复",
            height=30,
            width=130,
            fg_color="transparent",
            border_width=1,
            text_color=("gray20", "gray80"),
            hover_color=("gray85", "gray28"),
            command=self.on_deploy,
        )
        self.deploy_button.grid(row=2, column=0, padx=24, pady=(0, 14), sticky="w")

        options = ctk.CTkFrame(self, corner_radius=14, fg_color=("gray92", "gray17"))
        options.grid(row=1, column=0, padx=18, pady=(6, 6), sticky="ew")
        options.grid_columnconfigure(4, weight=1)

        ctk.CTkLabel(
            options,
            text="启动方式",
            width=64,
            anchor="w",
            font=ctk.CTkFont(size=12, weight="bold"),
        ).grid(row=0, column=0, padx=(18, 8), pady=(10, 4), sticky="w")
        self.mode_var = ctk.StringVar(value=self._initial_mode)
        mode_rows = [
            item
            for item in MODE_OPTIONS
            if not self._overtone_only or item[0] == "overtone"
        ]
        for offset, (key, title, desc) in enumerate(mode_rows):
            self._mode_card(options, 1 + offset, key, title, desc)

        tier_row = 1 + len(mode_rows)
        ctk.CTkLabel(options, text="画质", width=44, anchor="w").grid(
            row=tier_row, column=0, padx=(18, 8), pady=(6, 10), sticky="w"
        )
        self.tier_var = ctk.StringVar(value=self.app.config.resource_tier.upper())
        self.tier_segment = ctk.CTkSegmentedButton(
            options,
            values=["UHD", "HD", "SD"],
            variable=self.tier_var,
            command=self._on_tier,
        )
        self.tier_segment.grid(
            row=tier_row, column=1, padx=(0, 12), pady=(6, 10), sticky="w"
        )
        self.tier_hint = ctk.CTkLabel(
            options,
            text="",
            anchor="w",
            text_color=("gray40", "gray65"),
            font=ctk.CTkFont(size=11),
        )
        self.tier_hint.grid(
            row=tier_row,
            column=2,
            columnspan=3,
            padx=(0, 18),
            pady=(6, 10),
            sticky="w",
        )
        self.follow_tier_var = ctk.BooleanVar(
            value=bool(getattr(self.app.config, "overtone_follow_game_tier", False))
        )
        self.follow_tier_check = ctk.CTkCheckBox(
            options,
            text="实验：不传 -krqlv，跟随游戏档位（已知会让封装卡在启动前，别开）",
            variable=self.follow_tier_var,
            command=self._on_follow_tier,
            font=ctk.CTkFont(size=11),
        )
        self.follow_tier_check.grid(
            row=tier_row + 1,
            column=0,
            columnspan=5,
            padx=(18, 18),
            pady=(0, 2),
            sticky="w",
        )
        self.auto_fallback_var = ctk.BooleanVar(
            value=bool(getattr(self.app.config, "overtone_tier_fallback", True))
        )
        self.auto_fallback_check = ctk.CTkCheckBox(
            options,
            text="启动后 2 分钟内因资源图集缺失崩溃时，自动换档重试",
            variable=self.auto_fallback_var,
            command=self._on_tier_fallback,
            font=ctk.CTkFont(size=11),
        )
        self.auto_fallback_check.grid(
            row=tier_row + 2,
            column=0,
            columnspan=5,
            padx=(18, 18),
            pady=(0, 6),
            sticky="w",
        )
        # One full-width start button under the mode cards: the hero column is
        # too narrow for it once the window is clamped to a small work area.
        self.launch_button = ctk.CTkButton(
            options,
            text=f"用 {MODE_LABELS.get(self.mode_var.get(), 'DX12 WWMI')} 开始游戏",
            height=52,
            corner_radius=12,
            font=ctk.CTkFont(size=17, weight="bold"),
            command=self.on_launch,
        )
        self.launch_button.grid(
            row=tier_row + 3,
            column=0,
            columnspan=5,
            padx=(18, 18),
            pady=(2, 14),
            sticky="ew",
        )

        env = ctk.CTkFrame(self, fg_color="transparent")
        env.grid(row=2, column=0, padx=18, pady=(6, 2), sticky="nsew")
        env.grid_columnconfigure(0, weight=1)
        env.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(
            env,
            text="运行环境",
            anchor="w",
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color=("gray35", "gray60"),
        ).grid(row=0, column=0, columnspan=2, sticky="w", padx=6, pady=(2, 2))
        self.card_game = StatusCard(env, "游戏", self.open_settings)
        self.card_game.grid(row=1, column=0, padx=(0, 6), pady=4, sticky="ew")
        self.card_wwmi = StatusCard(env, "WWMI", self.open_settings)
        self.card_wwmi.grid(row=1, column=1, padx=(6, 0), pady=4, sticky="ew")
        self.card_reshade = StatusCard(env, "ReShade / 滤镜", self.open_settings)
        self.card_reshade.grid(row=2, column=0, padx=(0, 6), pady=4, sticky="ew")
        self.card_addon = StatusCard(env, "WWMI-DX12 Add-on", self.on_deploy)
        self.card_addon.grid(row=2, column=1, padx=(6, 0), pady=4, sticky="ew")

        actions = ctk.CTkFrame(self, fg_color="transparent")
        actions.grid(row=3, column=0, padx=18, pady=(4, 2), sticky="ew")
        quick = [
            ("Mod 管理", self.on_mods_manager),
            ("Overtone 菜单", self.on_overtone_menu),
            ("本地 zip 部署", self.on_deploy_local),
            ("打开日志", self.on_logs),
            ("备份 / 恢复", self.on_backup),
            ("恢复基线", self.on_restore_baseline),
            ("一键回退", self.on_rollback),
            ("设置", self.open_settings),
        ]
        if self._overtone_only:
            quick = [
                item
                for item in quick
                if item[0] not in {"本地 zip 部署", "恢复基线"}
            ]
        for index, (text, command) in enumerate(quick):
            actions.grid_columnconfigure(index, weight=1)
            ctk.CTkButton(
                actions,
                text=text,
                height=32,
                fg_color="transparent",
                border_width=1,
                text_color=("gray20", "gray80"),
                hover_color=("gray85", "gray28"),
                command=command,
            ).grid(row=0, column=index, padx=4, sticky="ew")

        status = ctk.CTkFrame(self, fg_color="transparent")
        status.grid(row=4, column=0, padx=22, pady=(2, 8), sticky="ew")
        status.grid_columnconfigure(1, weight=1)
        self.status_label = ctk.CTkLabel(
            status,
            text="就绪",
            anchor="w",
            font=ctk.CTkFont(size=11),
            text_color=("gray40", "gray65"),
        )
        self.status_label.grid(row=0, column=0, sticky="w")
        self.progress = ctk.CTkProgressBar(status, height=4)
        self.progress.grid(row=0, column=1, padx=12, sticky="ew")
        self.progress.set(0)
        self.progress.grid_remove()
        self.version_label = ctk.CTkLabel(
            status,
            text=f"v{__version__}",
            anchor="e",
            font=ctk.CTkFont(size=11),
            text_color=("gray50", "gray50"),
        )
        self.version_label.grid(row=0, column=2, sticky="e")

    def _on_close(self) -> None:
        try:
            self.app.save_config()
        except Exception:
            pass
        self.destroy()

    def refresh(self) -> None:
        if self._busy:
            return
        self._set_busy(True, "正在检测环境 ...")
        self._run_async(
            lambda: check_environment(self.app.config),
            self._apply_report,
            self._handle_error,
        )

    def _run_async(self, function: Callable, on_done: Callable, on_error: Callable) -> None:
        def worker() -> None:
            try:
                result = function()
            except BaseException as exc:
                log_error("后台任务失败", exc)
                try:
                    self.after(0, lambda exc=exc: on_error(exc))
                except Exception:
                    self._log.exception("无法把后台错误投递到界面")
            else:
                try:
                    self.after(0, lambda result=result: on_done(result))
                except Exception:
                    self._log.exception("无法把后台结果投递到界面")

        threading.Thread(target=worker, daemon=True).start()

    def _thread_status(self, message: str) -> None:
        self.after(0, lambda: self.status_label.configure(text=message))

    def _thread_progress(self, message: str, current: int, total: int) -> None:
        self.after(0, lambda: self._update_progress(message, current, total))

    def _update_progress(self, message: str, current: int, total: int) -> None:
        self.status_label.configure(text=message)
        self.progress.grid()
        if total > 0:
            self.progress.configure(mode="determinate")
            self.progress.set(max(0.0, min(1.0, current / total)))
        else:
            self.progress.configure(mode="indeterminate")
            self.progress.start()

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
                    fix_command = self.on_resolve_conflict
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
                    fix_command=self.on_replace_reshade,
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
                    fix_command=self.on_deploy,
                    warn=True,
                )
            else:
                issue = report.addon.issue
                self.card_addon.set(
                    False,
                    issue.message if issue else "未部署 add-on",
                    fix_text="部署",
                    fix_command=self.on_deploy,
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
        # 三个档位始终可选：探测只看目录，会把没装全的档位也算进来；真正
        # 有没有资源，启动前会再确认一次。否则只装极致包的机器上会连
        # UHD 都选不到。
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
                "#4ade80",
            )
        elif overtone_mode and overtone_prepared and report.game is not None:
            args_hint = (
                "跟随游戏档位"
                if getattr(self.app.config, "overtone_follow_game_tier", False)
                else "-krqlv=<档位>"
            )
            self._set_banner(
                f"DX12 Overtone 就绪：复制 Overtone 运行时并以 -dx12 -d3d12（{args_hint}）启动。",
                "#4ade80",
            )
        elif dx11_mode and dx11_ready:
            self._set_banner(
                "DX11 就绪：XXMI 当前注入链 + ReShade/RenoDX 额外库。",
                "#4ade80",
            )
        elif report.ready:
            self._set_banner(
                "DX12 就绪：WWMI-DX12 + ReShade。",
                "#4ade80",
            )
        elif dx12_prepared and dx11_ready:
            self._set_banner(
                "DX12 已准备：点击启动时自动结束进程、切换 ReShade 布局并启动。",
                "#4ade80",
            )
        else:
            issue = report.issues[0] if report.issues else None
            if issue is not None:
                text = f"[{issue.code}] {issue.message}"
                if issue.hint:
                    text += f"  ·  {issue.hint}"
                self._set_banner(text, "#f87171")
            else:
                self._set_banner("环境未就绪", "#fbbf24")

        self.status_label.configure(
            text=(
                f"{TARGET_NAMES.get(self.app.config.mode, 'DX12')}  ·  "
                f"游戏 {report.game.root if report.game else '未检测到'}  ·  "
                f"WWMI {report.wwmi.version or '未检测到'}"
            )
        )
        self._set_busy(False)
        self._update_launch_state()

    def _handle_error(self, error: Exception) -> None:
        self._set_busy(False)
        self._log.error("操作失败: %s", error)
        self._set_banner(str(error), "#f87171")
        show_error(self, error)

    def _set_busy(self, busy: bool, message: str | None = None) -> None:
        self._busy = busy
        state = "disabled" if busy else "normal"
        self.deploy_button.configure(state=state)
        for radio in self.mode_radios.values():
            radio.configure(state=state)
        self.tier_segment.configure(state=state)
        self.follow_tier_check.configure(state=state)
        self.auto_fallback_check.configure(state=state)
        if busy:
            self.progress.grid()
            self.progress.configure(mode="indeterminate")
            self.progress.start()
        else:
            self.progress.stop()
            self.progress.grid_remove()
        if message:
            self.status_label.configure(text=message)
        self._update_launch_state()

    def _update_launch_state(self) -> None:
        if self._busy:
            self.launch_button.configure(state="disabled")
            return
        target = self.mode_var.get()
        if hasattr(self, "mode_chip"):
            self.mode_chip.configure(text=MODE_LABELS.get(target, "DX12 WWMI"))
        ready = bool(
            self.report
            and self.report.game is not None
            and (self._overtone_only or self.report.wwmi.path is not None)
        )
        self.launch_button.configure(
            text=f"用 {MODE_LABELS.get(target, 'DX12 WWMI')} 开始游戏",
            state="normal" if ready else "disabled",
        )
        # 这两项只对 Overtone 生效，别的模式藏起来免得误改。
        overtone = target == "overtone"
        for widget in (self.follow_tier_check, self.auto_fallback_check):
            if overtone:
                widget.grid()
            else:
                widget.grid_remove()

    def _set_banner(self, text: str, color: str) -> None:
        self.banner.configure(text=text, text_color=color)

    def _mode_card(self, parent, row: int, key: str, title: str, desc: str) -> None:
        frame = ctk.CTkFrame(
            parent,
            corner_radius=8,
            fg_color=("gray90", "gray22"),
            border_width=1,
            border_color=("gray78", "gray32"),
        )
        frame.grid(
            row=row, column=0, columnspan=5, padx=(18, 18), pady=(0, 6), sticky="ew"
        )
        frame.grid_columnconfigure(2, weight=1)
        radio = ctk.CTkRadioButton(
            frame,
            text="",
            width=20,
            variable=self.mode_var,
            value=key,
            command=lambda k=key: self._on_mode(k),
        )
        radio.grid(row=0, column=0, rowspan=2, padx=(10, 6), pady=6, sticky="n")
        title_label = ctk.CTkLabel(
            frame, text=title, anchor="w", font=ctk.CTkFont(size=13, weight="bold")
        )
        title_label.grid(row=0, column=1, columnspan=2, sticky="w", pady=(4, 0))
        desc_label = ctk.CTkLabel(
            frame,
            text=desc,
            anchor="w",
            justify="left",
            wraplength=520,
            font=ctk.CTkFont(size=11),
            text_color=("gray40", "gray65"),
        )
        desc_label.grid(
            row=1, column=1, columnspan=2, sticky="w", pady=(0, 4), padx=(0, 10)
        )
        for widget in (frame, title_label, desc_label):
            widget.bind("<Button-1>", lambda _e, k=key: self._select_mode(k))
        self.mode_radios[key] = radio
        self.mode_frames[key] = frame
        if self.mode_var.get() == key:
            self._highlight_mode(key)

    def _highlight_mode(self, key: str) -> None:
        # Paint the border only.  All radios share mode_var, so setting it is
        # what checks one; deselect() on the others cleared that variable.
        for name, frame in self.mode_frames.items():
            frame.configure(
                border_color=(
                    ("#3b82f6", "#60a5fa") if name == key else ("gray78", "gray32")
                )
            )

    def _select_mode(self, key: str) -> None:
        if self._overtone_only and key != "overtone":
            return
        self.mode_var.set(key)
        self.app.config.mode = key
        self.app.save_config()
        self._highlight_mode(key)
        self._update_launch_state()
        if self.report is not None:
            self._apply_report(self.report)

    def _on_mode(self, value: str) -> None:
        self._select_mode(value)

    def _on_tier(self, value: str) -> None:
        self.app.config.resource_tier = value.lower()
        self.app.config.resource_tier_user_set = True
        self.app.save_config()

    def _on_follow_tier(self) -> None:
        self.app.config.overtone_follow_game_tier = bool(self.follow_tier_var.get())
        self.app.save_config()
        self._update_launch_state()

    def _on_tier_fallback(self) -> None:
        self.app.config.overtone_tier_fallback = bool(self.auto_fallback_var.get())
        self.app.save_config()

    def on_launch(self) -> None:
        if self.report is None:
            self.refresh()
            return
        if self.report.game is None or (
            not self._overtone_only and self.report.wwmi.path is None
        ):
            show_warning(self, "请先选择游戏目录与 WWMI 目录")
            self.open_settings()
            return

        target = self.mode_var.get()
        tier = self.tier_var.get().lower()
        follow_game = bool(self.follow_tier_var.get())
        auto_fallback = bool(self.auto_fallback_var.get())
        installed = {item.name for item in self.report.tiers if item.installed}
        # 目录探测不可靠：只装极致包的机器上 HD 目录也可能在，反之亦然。
        # 没探测到就提醒一次，用户确认是这个档位就照他的选择启动。
        if (
            target in {"dx12", "overtone"}
            and not (target == "overtone" and follow_game)
            and tier not in installed
        ):
            from tkinter import messagebox

            if not messagebox.askyesno(
                "画质档位未检测到",
                f"没有在游戏目录里检测到 {tier.upper()} 的资源包。\n\n"
                "如果这台机器确实下载的是这一档（例如只下了极致包），"
                "可以继续，启动器会按这个档位传 -krqlv。\n\n"
                f"仍要用 {tier.upper()} 启动吗？",
                parent=self,
            ):
                return

        self.app.config.resource_tier = tier
        self.app.config.resource_tier_user_set = True
        self.app.config.overtone_follow_game_tier = follow_game
        self.app.config.overtone_tier_fallback = auto_fallback
        self._set_busy(True, f"正在切换到 {target.upper()} 并启动 ...")
        self._run_async(
            lambda: self.app.dual_mode.switch(
                target,
                launch=True,
                on_status=self._thread_status,
            ),
            self._on_launch_done,
            self._handle_error,
        )

    def _on_launch_done(self, result: dict) -> None:
        self._set_busy(False)
        mode_key = str(result.get("to") or self.app.config.mode)
        target = TARGET_NAMES.get(mode_key, mode_key.upper())
        inner = result.get("result") or {}
        pid = inner.get("pid") if isinstance(inner, dict) else None
        self._set_banner(
            f"{target} 已启动，模式文件校验通过。", "#4ade80"
        )
        self.status_label.configure(
            text=f"{target} 已启动（PID {pid}）" if pid else f"{target} 已启动"
        )
        if mode_key == "overtone":
            self.after(150, self.app.enable_key_menu_if_overtone)
        else:
            self.app.disable_key_menu()
        self.refresh()

    def on_restore_baseline(self) -> None:
        from tkinter import messagebox

        if not messagebox.askyesno(
            "恢复 DX11 基线",
            "将结束游戏/XXMI，并把 Win64 与 XXMI 配置恢复到冻结的 DX11 基线。\n"
            "包括 dxgi.dll、d3d12.dll、Engine.ini、d3dx.ini、"
            "d3dx_user.ini 与 XXMI Launcher Config.json。\n\n是否继续？",
            parent=self,
        ):
            return
        self._set_busy(True, "正在恢复 DX11 基线 ...")
        self._run_async(
            lambda: self.app.dual_mode.restore_baseline(
                on_status=self._thread_status
            ),
            self._on_restore_done,
            self._handle_error,
        )

    def _on_restore_done(self, result: dict) -> None:
        self._set_busy(False)
        if "dx11" in self.mode_radios:
            self._select_mode("dx11")
        show_info(self, "已恢复 DX11 基线，可直接用 XXMI 正常启动。")
        self.refresh()

    def on_rollback(self) -> None:
        from tkinter import messagebox

        from ..core.rollback import snapshot_status

        status = snapshot_status(self.app.paths.base)
        if not status.get("captured"):
            show_info(
                self,
                "还没有首次打开启动器的快照。\n\n"
                "先用这一版启动器正常启动一次游戏，启动器会自动记录游戏、XXMI "
                "和 %APPDATA%\\Overtone\\settings.ini 的初始状态；之后就能一键回退。",
            )
            return
        text = (
            "把游戏和 XXMI 还原到第一次打开启动器之前的状态：\n\n"
            "· Win64 里的注入器 / ReShade / Overtone / WWMI-DX12 文件\n"
            "· Engine.ini / UserEngine.ini\n"
            "· XXMI 配置、d3dx.ini、运行时文件、ReShade/DLSS5 运行库\n"
            "· %APPDATA%\\Overtone\\settings.ini\n\n"
            "第一次打开时没有、之后新增的文件会被删除；当前状态会先备份到 "
            "data\\backups\\before-rollback-*。\n"
            "游戏、XXMI 和 Timbre 会自动结束。\n\n继续吗？"
        )
        if not messagebox.askyesno("一键回退", text, parent=self):
            return
        self._set_busy(True, "正在回退到首次打开启动器前的状态 ...")
        self._run_async(
            lambda: self.app.rollback_first_run(on_status=self._thread_status),
            self._on_rollback_done,
            self._handle_error,
        )

    def _on_rollback_done(self, result: dict) -> None:
        self._set_busy(False)
        backup = str(result.get("backup") or "")
        failed = list(result.get("failed") or [])
        if failed:
            show_warning(
                self,
                "回退完成，但有文件未能还原：\n"
                + "\n".join(str(item) for item in failed[:8])
                + (f"\n\n回退前状态备份：{backup}" if backup else ""),
            )
        else:
            show_info(
                self,
                "已回到第一次打开启动器前的状态。\n\n"
                f"回退前状态备份：{backup}\n\n"
                "如果之后还要用启动器启动，它会重新准备并写入注入文件。",
            )
        self.status_label.configure(
            text="已回退到首次打开启动器前的状态" + (f"（备份：{backup}）" if backup else "")
        )
        self.refresh()

    def on_dx11(self) -> None:
        xxmi = Path(self.app.config.xxmi_exe) if self.app.config.xxmi_exe else detect_xxmi_exe()
        try:
            self.app.launcher.launch_dx11_bridge(xxmi)
        except AppError as exc:
            show_error(self, exc)
            self.open_settings()
            return
        show_info(self, "已打开 XXMI Launcher。\n请在 WWMI 页面点击 Launch 以 DX11 启动。")

    def on_deploy(self, local_zip: Path | None = None) -> None:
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
        self._run_async(
            lambda: self.app.deployer.deploy(
                self.report.game,
                self.report.wwmi,
                progress=self._thread_progress,
                local_zip=local_zip,
            ),
            self._on_deploy_done,
            self._handle_error,
        )

    def on_deploy_local(self) -> None:
        path = filedialog.askopenfilename(
            parent=self,
            title="选择 wwmi-dx12 发布包 zip",
            filetypes=[("Zip", "*.zip"), ("所有文件", "*.*")],
        )
        if path:
            self.on_deploy(local_zip=Path(path))

    def _on_deploy_done(self, result: dict) -> None:
        self._set_busy(False)
        addon = result.get("addon")
        version = getattr(addon, "version", "") if addon is not None else ""
        show_info(self, f"部署完成。add-on 版本：{version or '未知'}")
        self.refresh()

    def on_mods(self) -> None:
        if self.report is None or self.report.wwmi.path is None:
            show_warning(self, "未检测到 WWMI 目录")
            return
        self.app.launcher.open_path(self.report.wwmi.path / "Mods")

    def on_mods_manager(self) -> None:
        from .mods_window import ModsWindow

        existing = getattr(self, "_mods_window", None)
        try:
            if existing is not None and existing.winfo_exists():
                existing._bring_to_front()
                return
        except Exception:
            pass
        self._mods_window = ModsWindow(self, self.app)

    def on_overtone_menu(self) -> None:
        """Point at Overtone's own in-engine overlay (Home)."""
        if not self.app.overtone_deployed():
            show_warning(self, "Overtone 菜单只在 DX12 Overtone 模式下可用")
            return
        show_info(
            self,
            "游戏内按 Home 打开 Overtone 原生覆盖层：\n\n"
            "Wardrobe（Ctrl+1）→ Q/E 切角色 → 选中 Mod → 按 → 展开 "
            "Show its controls。\n\n"
            "F7 是 Overtone 的近距虚化（Close-up fade）。",
        )

    def on_logs(self) -> None:
        self.app.launcher.open_path(self.app.paths.logs)

    def on_backup(self) -> None:
        BackupWindow(self, self.app).show()

    def open_settings(self) -> None:
        SettingsWindow(self, self.app)

    def on_resolve_conflict(self) -> None:
        if self.report is None or self.report.game is None:
            show_warning(self, "环境尚未检测完成")
            return
        files = find_conflict_files(self.report.game)
        if not files:
            show_info(self, "未发现 dxgi.dll / d3d12.dll 冲突文件")
            self.refresh()
            return

        from tkinter import messagebox

        listing = "\n".join(f"- {path}" for path in files)
        if not messagebox.askyesno(
            "处理 dxgi 冲突",
            "将备份并移走以下文件：\n\n"
            f"{listing}\n\n"
            f"备份目录：{self.app.paths.backups}\n\n"
            "之后请安装 ReShade 6.8.0+ Full Add-on Support 到 Win64，"
            "文件名保持 dxgi.dll。\n\n是否继续？",
            parent=self,
        ):
            return

        self._set_busy(True, "正在备份并移走冲突代理 ...")
        self._run_async(
            lambda: move_conflicts(self.report.game, self.app.backup),
            self._on_conflict_done,
            self._handle_error,
        )

    def _on_conflict_done(self, result) -> None:
        self._set_busy(False)
        show_info(
            self,
            f"已移走 {len(result.moved)} 个文件。\n"
            f"备份：{result.backup_dir}\n\n"
            "下一步：安装 ReShade 6.8.0+ Full Add-on Support 到 Win64，"
            "然后回到启动器点击“部署 / 修复”。",
        )
        webbrowser.open(RESHADE_DOWNLOAD)
        self.refresh()

    def on_replace_reshade(self) -> None:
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

        from tkinter import messagebox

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
        if not messagebox.askyesno(
            "更换 ReShade 代理",
            f"将用以下文件替换 Win64\\dxgi.dll：\n{path}\n\n"
            f"校验：{detail}\n"
            f"原 dxgi.dll 会备份到：{self.app.paths.backups}\n\n是否继续？",
            parent=self,
        ):
            return

        self._set_busy(True, "正在替换 ReShade 代理 ...")
        self._run_async(
            lambda: replace_reshade_proxy(self.report.game, Path(path), self.app.backup),
            self._on_replace_done,
            self._handle_error,
        )

    def _on_replace_done(self, target) -> None:
        self._set_busy(False)
        show_info(
            self,
            f"已替换：{target}\n\n"
            "请启动游戏一次，然后在 ReShade Home 的 wwmi-dx12 面板确认 Active mods。\n"
            "启动器会根据新的 ReShade.log 重新判断 add-on 是否加载。",
        )
        self.refresh()

    def open_reshade_page(self) -> None:
        webbrowser.open(RESHADE_DOWNLOAD)
        show_info(
            self,
            "请下载 ReShade 6.8.0+ 的 Full Add-on Support 版本，\n"
            "安装到游戏 Client\\Binaries\\Win64，选择 DirectX 10/11/12。\n"
            "安装完成后回到启动器点击“重新检测”。",
        )
        if self.report and self.report.game:
            try:
                self.app.launcher.open_path(self.report.game.win64)
            except Exception:
                pass

    def _open_win64(self) -> None:
        if self.report and self.report.game:
            try:
                self.app.launcher.open_path(self.report.game.win64)
            except Exception as exc:
                show_error(self, exc)


def _first_issue(report: "EnvironmentReport", code: str):
    for issue in report.issues:
        if issue.code == code:
            return issue
    return None
