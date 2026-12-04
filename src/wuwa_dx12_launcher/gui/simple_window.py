from __future__ import annotations

import threading
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox
from typing import TYPE_CHECKING, Callable

import customtkinter as ctk

from .. import APP_NAME, __version__
from ..core.diagnostics import get_logger, log_error
from ..core.errors import AppError, ErrorCode
from ..core.mods import count_mods
from ..core.paths import normalize_game_path
from ..core.process_guard import ProcessGuard
from .settings_window import SettingsWindow
from .widgets import show_error, show_info

if TYPE_CHECKING:
    from ..app import Application

GAME_DOWNLOAD = "https://mc.kurogames.com/"


class SimpleWindow(ctk.CTk):
    """One-button shell used by the portable build."""

    def __init__(self, app: "Application") -> None:
        super().__init__()
        self.app = app
        self._busy = False
        self._ready = False
        self._error: AppError | None = None
        self._result: dict | None = None
        self._prepared_wwmi = ""
        self._overtone_only = bool(
            getattr(app, "portable", None)
            and app.portable.overtone_only
        )

        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")
        self.title(f"{APP_NAME}  v{__version__}")
        self.geometry("620x540")
        self.minsize(560, 500)
        self.grid_columnconfigure(0, weight=1)
        self._build()
        self.protocol("WM_DELETE_WINDOW", self._close)
        if app.startup_error:
            self.after(400, lambda: show_error(self, app.startup_error))
        self.after(200, self._prepare)

    # ------------------------------------------------------------------ ui
    def _build(self) -> None:
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=0, padx=28, pady=(24, 8), sticky="ew")
        header.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            header,
            text="鸣潮 Mod 一键启动",
            font=ctk.CTkFont(size=26, weight="bold"),
            anchor="w",
        ).grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(
            header,
            text="不用管文件、不用开 XXMI，点一下就行。",
            font=ctk.CTkFont(size=12),
            text_color=("gray40", "gray65"),
            anchor="w",
        ).grid(row=1, column=0, sticky="w", pady=(4, 0))

        card = ctk.CTkFrame(self, corner_radius=14, fg_color=("gray92", "gray17"))
        card.grid(row=1, column=0, padx=24, pady=12, sticky="ew")
        card.grid_columnconfigure(1, weight=1)
        self.game_value = self._row(card, 0, "游戏")
        self.mods_value = self._row(card, 1, "Mod")
        self.mode_value = self._row(card, 2, "模式")
        self.mode_value.configure(text="DX11（推荐）")

        self.primary = ctk.CTkButton(
            self,
            text="正在准备 ...",
            height=54,
            font=ctk.CTkFont(size=17, weight="bold"),
            command=lambda: self.start("dx11"),
            state="disabled",
        )
        self.primary.grid(row=2, column=0, padx=24, pady=(14, 8), sticky="ew")

        self.secondary = ctk.CTkButton(
            self,
            text="尝试 DX12（实验，失败自动回 DX11）",
            height=36,
            fg_color="transparent",
            border_width=1,
            text_color=("gray20", "gray80"),
            hover_color=("gray85", "gray28"),
            command=lambda: self.start("dx12"),
            state="disabled",
        )
        self.secondary.grid(row=3, column=0, padx=24, pady=(0, 8), sticky="ew")

        self.tertiary = ctk.CTkButton(
            self,
            text="尝试 DX12 Overtone（实验，失败自动回 DX11）",
            height=36,
            fg_color="transparent",
            border_width=1,
            text_color=("gray20", "gray80"),
            hover_color=("gray85", "gray28"),
            command=lambda: self.start("overtone"),
            state="disabled",
        )
        self.tertiary.grid(row=4, column=0, padx=24, pady=(0, 8), sticky="ew")

        self.status = ctk.CTkLabel(
            self,
            text="",
            anchor="w",
            justify="left",
            wraplength=540,
            font=ctk.CTkFont(size=12),
            text_color=("gray35", "gray70"),
        )
        self.status.grid(row=5, column=0, padx=28, pady=(4, 6), sticky="ew")

        footer = ctk.CTkFrame(self, fg_color="transparent")
        footer.grid(row=6, column=0, padx=24, pady=(4, 18), sticky="ew")
        for index in range(4):
            footer.grid_columnconfigure(index, weight=1)
        for index, (text, command) in enumerate(
            [
                ("Mod 管理", self.open_mods_manager),
                ("一键修复", self.repair),
                ("高级设置", self.open_settings),
                ("导出诊断", self.export_diagnostics),
            ]
        ):
            ctk.CTkButton(
                footer,
                text=text,
                height=30,
                fg_color="transparent",
                border_width=1,
                text_color=("gray20", "gray80"),
                hover_color=("gray85", "gray28"),
                command=command,
            ).grid(row=0, column=index, padx=3, sticky="ew")

    @staticmethod
    def _row(parent, row: int, label: str) -> ctk.CTkLabel:
        ctk.CTkLabel(
            parent,
            text=label,
            width=64,
            anchor="w",
            text_color=("gray40", "gray60"),
        ).grid(row=row, column=0, padx=(18, 8), pady=8, sticky="w")
        value = ctk.CTkLabel(parent, text="检测中 ...", anchor="w")
        value.grid(row=row, column=1, padx=(0, 18), pady=8, sticky="ew")
        return value

    # ------------------------------------------------------------------ async
    def _thread(self, fn: Callable, done: Callable, error: Callable) -> None:
        def worker() -> None:
            try:
                result = fn()
            except BaseException as exc:
                log_error("后台任务失败", exc)
                try:
                    self.after(0, lambda exc=exc: error(exc))
                except Exception:
                    get_logger().exception("无法把后台错误投递到界面")
            else:
                try:
                    self.after(0, lambda result=result: done(result))
                except Exception:
                    get_logger().exception("无法把后台结果投递到界面")

        threading.Thread(target=worker, daemon=True).start()

    def _set_status(self, text: str) -> None:
        self.status.configure(text=text)

    def _thread_status(self, text: str) -> None:
        self.after(0, lambda: self._set_status(text))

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

    def _set_busy(self, busy: bool, text: str | None = None) -> None:
        self._busy = busy
        state = "disabled" if busy else "normal"
        self.primary.configure(state=state)
        self.secondary.configure(state=state)
        self.tertiary.configure(state=state)
        if text is not None:
            self.status.configure(text=text)

    # ------------------------------------------------------------------ prepare
    def _prepare(self) -> None:
        self._set_busy(True, "正在准备运行环境 ...")
        self.primary.configure(text="正在准备 ...")
        self._thread(
            lambda: self.app.ensure_ready(self._thread_status),
            self._prepared,
            self._prepare_failed,
        )

    def _prepared(self, result) -> None:
        self._result = result if isinstance(result, dict) else self._result
        self._ready = True
        self._prepared_wwmi = self.app.config.wwmi_dir
        self._refresh_values()
        self._set_busy(False, "准备好了。点下面的按钮开始游戏。")
        if self._overtone_only:
            self.primary.configure(
                text="启动 DX12 Overtone",
                state="normal",
                command=lambda: self.start("overtone"),
            )
            self.secondary.grid_remove()
            self.tertiary.grid_remove()
            self.status.configure(text="Overtone 便携包已就绪：点上面按钮进入衣柜。")
            return
        self.primary.configure(
            text="开始游戏（推荐）",
            state="normal",
            command=lambda: self.start("dx11"),
        )
        self.secondary.configure(
            text="尝试 DX12（实验，失败自动回 DX11）",
            command=lambda: self.start("dx12"),
            state="normal",
        )
        self.tertiary.configure(
            text="尝试 DX12 Overtone（实验，失败自动回 DX11）",
            command=lambda: self.start("overtone"),
            state="normal",
        )

    def _prepare_failed(self, exc: Exception) -> None:
        self._set_busy(False)
        if isinstance(exc, AppError):
            self._error = exc
            if exc.code == ErrorCode.GAME_NOT_FOUND:
                self.game_value.configure(text="未找到，请选择目录")
                self.primary.configure(text="选择游戏目录", state="normal")
                self.primary.configure(command=self.choose_game)
                self.secondary.configure(
                    text="打开鸣潮官网下载",
                    command=lambda: webbrowser.open(GAME_DOWNLOAD),
                    state="normal",
                )
                self.status.configure(text="第一次使用：先告诉我鸣潮装在哪里。")
                return
        self.status.configure(text=f"准备失败：{exc}")
        self.primary.configure(text="一键修复", state="normal")
        self.primary.configure(command=self.repair)

    def _refresh_values(self) -> None:
        config = self.app.config
        self.game_value.configure(
            text=config.game_root or "未检测到",
            text_color=("gray20", "gray80") if config.game_root else "#f87171",
        )
        wwmi = Path(config.wwmi_dir) if config.wwmi_dir else None
        mods = count_mods(wwmi / "Mods") if wwmi else None
        if mods and mods.count:
            self.mods_value.configure(
                text=f"已检测到 {mods.count} 个", text_color="#4ade80"
            )
        else:
            self.mods_value.configure(
                text="未检测到 Mod（仍可启动）", text_color="#fbbf24"
            )
        if self._overtone_only:
            self.mode_value.configure(text="DX12 Overtone（仅此版本）")
        elif wwmi and (wwmi / "reshade").is_dir() and any(
            (wwmi / "reshade").glob("renodx*.addon64")
        ):
            self.mode_value.configure(text="DX11（推荐，RenoDX 已安装）")
        else:
            self.mode_value.configure(text="DX11（推荐）")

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
        self.primary.configure(
            command=lambda: self.start("overtone" if self._overtone_only else "dx11")
        )
        self._prepare()

    def start(self, target: str) -> None:
        if self._overtone_only:
            target = "overtone"
        if self._busy:
            return
        if not self._ready:
            self._prepare()
            return
        # After a successful launch the game is still running; clicking the
        # other mode silently killed it and started the whole chain again.
        running = ProcessGuard().running()
        if running and not messagebox.askyesno(
            "游戏正在运行",
            f"检测到 {len(running)} 个游戏/XXMI 进程。\n"
            "切换模式或重新启动会先关闭它们，继续吗？",
            parent=self,
        ):
            return
        get_logger().info("界面：开始 %s", target.upper())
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
        get_logger().info("界面：%s 已启动", mode)
        self.status.configure(
            text=f"{mode} 已启动，Mod 会随游戏加载。窗口可能还要 30–60 秒出现，请勿重复点击。"
        )
        # The primary button must repeat the mode that just worked.  It used to
        # keep start("dx11") after a successful DX12 launch, so the next click
        # killed the running DX12 game and switched modes underneath the user.
        self.primary.configure(
            text=f"重新启动 {mode}",
            state="normal",
            command=lambda: self.start(target),
        )
        others = [item for item in ("dx11", "dx12", "overtone") if item != target]
        for button, other in zip((self.secondary, self.tertiary), others):
            button.configure(
                text=f"用 {labels[other]} 启动（会关闭当前游戏）",
                state="normal",
                command=lambda other=other: self.start(other),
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
        if target == "dx11" and exc.code in {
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
        self._set_busy(False)
        self.status.configure(text=f"这次没启动成功：{exc}")
        self.primary.configure(text="一键修复", state="normal", command=self.repair)
        self.secondary.configure(state="normal")

    def _dx_fallback_done(self, exc: Exception, label: str) -> None:
        self._set_busy(False)
        self.status.configure(text=f"{label} 没起来，已回到 DX11。原因：{exc}")
        self.primary.configure(text="用 DX11 开始游戏", state="normal")
        self.primary.configure(command=lambda: self.start("dx11"))
        self.secondary.configure(
            text=f"再试一次 {label}（会关闭当前游戏）",
            state="normal",
            command=lambda: self.start("overtone" if label == "DX12 Overtone" else "dx12"),
        )
        self.tertiary.configure(state="normal")

    def _dx_fallback_failed(self, exc: Exception, restore_exc: Exception, label: str) -> None:
        self._set_busy(False)
        self.status.configure(
            text=(
                f"{label} 没起来，自动回滚也失败了：{restore_exc}\n"
                "请先关闭游戏和 XXMI，再点“一键修复”。\n"
                f"{label} 失败原因：{exc}"
            )
        )
        self.primary.configure(text="一键修复", state="normal")
        self.primary.configure(command=self.repair)
        self.secondary.configure(state="normal")

    def open_mods(self) -> None:
        wwmi = Path(self.app.config.wwmi_dir) if self.app.config.wwmi_dir else None
        if wwmi is None:
            show_info(self, "还没有准备好 WWMI 目录，先点“开始游戏”。")
            return
        mods = wwmi / "Mods"
        mods.mkdir(parents=True, exist_ok=True)
        try:
            self.app.launcher.open_path(mods)
        except Exception as exc:
            show_error(self, exc)

    def open_mods_manager(self) -> None:
        from .mods_window import ModsWindow

        if not self.app.config.wwmi_dir:
            show_info(self, "还没有准备好 WWMI 目录，先点“开始游戏”。")
            return
        ModsWindow(self, self.app)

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

    def open_settings(self) -> None:
        SettingsWindow(self, self.app)

    def refresh(self) -> None:
        self._refresh_values()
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
            self.status.configure(text="诊断包生成失败，请查看日志。")
            return
        get_logger().info("诊断包已生成: %s", archive)
        self.status.configure(text=f"诊断包已生成：{archive}")
        # Open the containing folder with the zip selected; os.startfile on the
        # zip itself launches the archive handler instead.
        try:
            self.app.launcher.open_folder(archive)
        except Exception as exc:
            log_error("打开诊断包所在文件夹失败", exc)

    def _diagnostics_failed(self, exc) -> None:
        self._set_busy(False, f"导出诊断失败：{exc}")
        log_error("导出诊断失败", exc)
        show_error(self, exc)

    def _close(self) -> None:
        try:
            self.app.save_config()
        except Exception:
            pass
        self.destroy()
