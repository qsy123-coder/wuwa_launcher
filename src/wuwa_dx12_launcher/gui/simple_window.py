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
from ..core.mods import count_mod_roots
from ..core.paths import detect_tiers, normalize_game_path
from ..core.process_guard import ProcessGuard
from .settings_window import SettingsWindow
from .widgets import show_error, show_info

if TYPE_CHECKING:
    from ..app import Application

GAME_DOWNLOAD = "https://mc.kurogames.com/"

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


class SimpleWindow(ctk.CTk):
    """One-button shell used by the portable build."""

    _START_LABELS = {
        "dx11": "DX11",
        "dx12": "DX12 WWMI",
        "overtone": "DX12 Overtone",
    }

    def __init__(self, app: "Application") -> None:
        super().__init__()
        self.app = app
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
            getattr(app, "portable", None)
            and app.portable.overtone_only
        )
        self._update_checked = False
        self._update_info: object | None = None
        self._updating = False
        self.mode_radios: dict[str, ctk.CTkRadioButton] = {}
        self.mode_frames: dict[str, ctk.CTkFrame] = {}
        initial = "overtone" if self._overtone_only else (
            app.config.mode if app.config.mode in {"dx11", "dx12", "overtone"} else "dx11"
        )
        self.mode_var = ctk.StringVar(value=initial)

        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")
        self.title(f"{APP_NAME}  v{__version__}")
        self.geometry("620x540")
        self.minsize(600, 500)
        self.grid_columnconfigure(0, weight=1)
        self._build()
        self._mods_window = None
        self._setup_drop()
        self.protocol("WM_DELETE_WINDOW", self._close)
        if app.startup_error:
            self.after(400, lambda: show_error(self, app.startup_error))
        self.after(200, self._prepare)

    # ------------------------------------------------------------------ ui
    def _build(self) -> None:
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=0, padx=26, pady=(16, 4), sticky="ew")
        header.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            header,
            text="鸣潮 Mod 一键启动",
            font=ctk.CTkFont(size=23, weight="bold"),
            anchor="w",
        ).grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(
            header,
            text="不用管文件、不用开 XXMI，点一下就行。支持把 Mod（zip / exe / 文件夹）拖进窗口安装。",
            font=ctk.CTkFont(size=12),
            text_color=("gray40", "gray65"),
            anchor="w",
        ).grid(row=1, column=0, sticky="w", pady=(2, 0))
        # 上游 Timbre 有新版本时才出现：只检查，不自动安装，点按钮走 Timbre
        # 自己的更新包。
        self.update_button = ctk.CTkButton(
            header,
            text="更新",
            width=110,
            height=30,
            command=self._on_update_click,
        )
        self.update_button.grid(
            row=0, column=1, rowspan=2, padx=(8, 0), sticky="e"
        )
        self.update_button.grid_remove()

        card = ctk.CTkFrame(self, corner_radius=14, fg_color=("gray92", "gray17"))
        card.grid(row=1, column=0, padx=24, pady=(6, 8), sticky="ew")
        card.grid_columnconfigure(1, weight=1)
        self.game_value = self._row(card, 0, "游戏")
        self.mods_value = self._row(card, 1, "Mod")
        self.mode_value = self._row(card, 2, "模式")
        self.mode_value.configure(text="DX11（推荐）")

        options = [item for item in MODE_OPTIONS if not self._overtone_only or item[0] == "overtone"]
        for index, (key, title, desc) in enumerate(options):
            self._mode_card(2 + index, index, key, title, desc)
        base_row = 2 + len(options)

        # 画质档位：简易界面以前完全没有这一项，只装某一档的机器只能靠
        # 命令行传 --tier，用户没法自己选。
        tier_frame = ctk.CTkFrame(self, fg_color="transparent")
        tier_frame.grid(row=base_row, column=0, padx=24, pady=(8, 0), sticky="ew")
        ctk.CTkLabel(
            tier_frame, text="画质", width=44, anchor="w"
        ).grid(row=0, column=0, padx=(6, 6), sticky="w")
        self.tier_var = ctk.StringVar(
            value=(self.app.config.resource_tier or "hd").upper()
        )
        self.tier_segment = ctk.CTkSegmentedButton(
            tier_frame,
            values=["UHD", "HD", "SD"],
            variable=self.tier_var,
            command=self._on_tier,
        )
        self.tier_segment.grid(row=0, column=1, sticky="w")
        self.tier_hint = ctk.CTkLabel(
            tier_frame,
            text="",
            anchor="w",
            font=ctk.CTkFont(size=10),
            text_color=("gray40", "gray65"),
        )
        self.tier_hint.grid(row=0, column=2, padx=(8, 6), sticky="w")
        base_row += 1

        self.primary = ctk.CTkButton(
            self,
            text="正在准备 ...",
            height=46,
            font=ctk.CTkFont(size=16, weight="bold"),
            command=self._on_start,
            state="disabled",
        )
        self.primary.grid(row=base_row, column=0, padx=24, pady=(8, 4), sticky="ew")

        self.download = ctk.CTkButton(
            self,
            text="打开鸣潮官网下载",
            height=32,
            fg_color="transparent",
            border_width=1,
            text_color=("gray20", "gray80"),
            hover_color=("gray85", "gray28"),
            command=lambda: webbrowser.open(GAME_DOWNLOAD),
        )
        self.download.grid(row=base_row + 1, column=0, padx=24, pady=(0, 6), sticky="ew")
        self.download.grid_remove()

        self.status = ctk.CTkLabel(
            self,
            text="",
            anchor="w",
            justify="left",
            wraplength=540,
            font=ctk.CTkFont(size=12),
            text_color=("gray35", "gray70"),
        )
        self.status.grid(row=base_row + 2, column=0, padx=28, pady=(2, 4), sticky="ew")

        footer = ctk.CTkFrame(self, fg_color="transparent")
        footer.grid(row=base_row + 3, column=0, padx=24, pady=(2, 12), sticky="ew")
        for index in range(5):
            footer.grid_columnconfigure(index, weight=1)
        for index, (text, command) in enumerate(
            [
                ("Mod 管理", self.open_mods_manager),
                ("一键修复", self.repair),
                ("一键回退", self.rollback),
                ("高级设置", self.open_settings),
                ("导出诊断", self.export_diagnostics),
            ]
        ):
            ctk.CTkButton(
                footer,
                text=text,
                height=28,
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
        ).grid(row=row, column=0, padx=(18, 8), pady=5, sticky="w")
        value = ctk.CTkLabel(parent, text="检测中 ...", anchor="w")
        value.grid(row=row, column=1, padx=(0, 18), pady=5, sticky="ew")
        return value

    def _fit_natural(self) -> None:
        """Shrink/grow to the content's requested size.

        A fixed height either clipped the footer or left a large blank band;
        asking Tk for the natural size after the rows are populated keeps the
        window tight at any DPI.  minsize() still enforces a usable floor.
        """
        try:
            self.update_idletasks()
            self.tk.call("wm", "geometry", self._w, "")
        except Exception:
            pass

    # ------------------------------------------------------------------ modes
    def _mode_card(self, row: int, index: int, key: str, title: str, desc: str) -> None:
        frame = ctk.CTkFrame(
            self,
            corner_radius=10,
            fg_color=("gray90", "gray22"),
            border_width=1,
            border_color=("gray78", "gray32"),
        )
        frame.grid(row=row, column=0, padx=24, pady=(0, 4), sticky="ew")
        frame.grid_columnconfigure(1, weight=1)
        radio = ctk.CTkRadioButton(
            frame,
            text="",
            width=20,
            variable=self.mode_var,
            value=key,
            command=lambda k=key: self._on_mode(k),
        )
        radio.grid(row=0, column=0, rowspan=2, padx=(12, 6), pady=6, sticky="n")
        title_label = ctk.CTkLabel(
            frame,
            text=title,
            anchor="w",
            font=ctk.CTkFont(size=13, weight="bold"),
        )
        title_label.grid(row=0, column=1, sticky="w", pady=(4, 0))
        desc_label = ctk.CTkLabel(
            frame,
            text=desc,
            anchor="w",
            justify="left",
            wraplength=430,
            font=ctk.CTkFont(size=10),
            text_color=("gray40", "gray65"),
        )
        desc_label.grid(row=1, column=1, sticky="w", pady=(0, 4), padx=(0, 10))
        for widget in (frame, title_label, desc_label):
            widget.bind("<Button-1>", lambda _e, k=key: self._select_mode(k))
        self.mode_radios[key] = radio
        self.mode_frames[key] = frame
        if self.mode_var.get() == key:
            self._highlight_mode(key)

    def _highlight_mode(self, key: str) -> None:
        # Only paint the border: every radio shares mode_var, so setting it is
        # what checks one of them.  Calling deselect() on the others made
        # CustomTkinter clear the shared variable back to "".
        for name, frame in self.mode_frames.items():
            frame.configure(
                border_color=("#3b82f6", "#60a5fa") if name == key else ("gray78", "gray32")
            )

    def _start_text(self, key: str) -> str:
        label = self._START_LABELS.get(key, key.upper())
        return f"用 {label} 开始游戏"

    def _select_mode(self, key: str) -> None:
        if self._overtone_only and key != "overtone":
            return
        self.mode_var.set(key)
        self.app.config.mode = key
        self.app.save_config()
        self._highlight_mode(key)
        self._refresh_values()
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

    def _on_start(self) -> None:
        if not self._ready:
            self._prepare()
            return
        self.start(self.mode_var.get())

    # ------------------------------------------------------------------ drop
    def _setup_drop(self) -> None:
        try:
            from ..core.drop_target import enable_drop

            enable_drop(self, self._on_drop_paths)
        except Exception as exc:
            get_logger().warning("启用拖放安装失败: %s", exc)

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
            messagebox.showwarning(
                "Mod 安装",
                text + "\n\n" + "\n".join(str(item) for item in errors[:6]),
                parent=self,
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
        self.update_button.configure(text=label[:18])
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
        if not messagebox.askyesno("更新 Timbre", prompt, parent=self):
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

    def _set_busy(self, busy: bool, text: str | None = None) -> None:
        self._busy = busy
        state = "disabled" if busy else "normal"
        self.primary.configure(state=state)
        for radio in self.mode_radios.values():
            radio.configure(state=state)
        if hasattr(self, "tier_segment"):
            self.tier_segment.configure(state=state)
        if text is not None:
            self.status.configure(text=text)

    # ------------------------------------------------------------------ prepare
    def _prepare(self) -> None:
        self._start_ready = False
        self.download.grid_remove()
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
        if self.download.winfo_ismapped():
            self.download.configure(
                text="打开鸣潮官网下载",
                command=lambda: webbrowser.open(GAME_DOWNLOAD),
            )
            self.download.grid_remove()
        self._prepared_wwmi = self.app.config.wwmi_dir
        self._refresh_values()
        self._set_busy(False, "准备好了。选择启动方式，点“开始游戏”。")
        hint = str(result.get("hint") or "") if isinstance(result, dict) else ""
        if hint:
            self.status.configure(text=hint)
            if not self._wwmi_hint_shown:
                self._wwmi_hint_shown = True
                self.after(200, lambda: self._ask_wwmi(hint))
        saved = "overtone" if self._overtone_only else self.app.config.mode
        if saved not in self.mode_radios:
            saved = "dx11" if "dx11" in self.mode_radios else next(iter(self.mode_radios), "overtone")
        self.mode_var.set(saved)
        self._highlight_mode(saved)
        self._start_ready = True
        self.primary.configure(
            text=self._start_text(saved), state="normal", command=self._on_start
        )
        self._refresh_values()
        self.after(250, self._fit_natural)
        self.after(900, self._fit_natural)
        if self._overtone_only:
            self.status.configure(text="Overtone 便携包已就绪：点“开始游戏”进入衣柜。")
        self.after(400, self._check_updates_async)

    def _ask_wwmi(self, hint: str) -> None:
        if messagebox.askyesno(
            "WWMI 文件夹",
            hint + "\n\n现在打开高级设置选择 WWMI 目录吗？",
            parent=self,
        ):
            self.open_settings()

    def _prepare_failed(self, exc: Exception) -> None:
        self._start_ready = False
        self._set_busy(False)
        if isinstance(exc, AppError):
            self._error = exc
            if exc.code == ErrorCode.GAME_NOT_FOUND:
                self.game_value.configure(text="未找到，请选择目录")
                self.primary.configure(text="选择游戏目录", state="normal")
                self.primary.configure(command=self.choose_game)
                self.download.grid()
                self.status.configure(text="第一次使用：先告诉我鸣潮装在哪里。")
                return
            if exc.code == ErrorCode.ASSET_PREPARE_FAILED:
                self._offer_payload_skip()
        self.status.configure(text=f"准备失败：{exc}")
        self.primary.configure(text="一键修复", state="normal")
        self.primary.configure(command=self.repair)

    def _offer_payload_skip(self) -> None:
        """E039: the payload has files the launcher cannot read or hash.

        The whole list is in data\\logs\\payload-verify.txt and in the
        diagnostics bundle.  A file stuck in an OneDrive placeholder or held
        by an antivirus is not a broken install, so offer the escape hatch
        instead of leaving the user in a repair loop.
        """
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
        config = self.app.config
        self.game_value.configure(
            text=config.game_root or "未检测到",
            text_color=("gray20", "gray80") if config.game_root else "#f87171",
        )
        wwmi = Path(config.wwmi_dir) if config.wwmi_dir else None
        mods = count_mod_roots(wwmi / "Mods") if wwmi else None
        if mods and mods.count:
            self.mods_value.configure(
                text=f"已检测到 {mods.count} 个", text_color="#4ade80"
            )
        else:
            self.mods_value.configure(
                text="未检测到 Mod（仍可启动）", text_color="#fbbf24"
            )
        titles = {key: title for key, title, _desc in MODE_OPTIONS}
        self.mode_value.configure(text=titles.get(self.mode_var.get(), "DX11 XXMI（推荐）"))
        if hasattr(self, "tier_segment"):
            self.tier_var.set((config.resource_tier or "hd").upper())
            installed: list[str] = []
            if config.game_root:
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
        self._start_ready = True
        self.primary.configure(
            text=f"重新启动 {mode}",
            state="normal",
            command=lambda: self.start(target),
        )
        self.primary.configure(command=self._on_start)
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
        self._start_ready = False
        self._set_busy(False)
        self.status.configure(text=f"这次没启动成功：{exc}")
        self.primary.configure(text="一键修复", state="normal", command=self.repair)

    def _dx_fallback_done(self, exc: Exception, label: str) -> None:
        self._set_busy(False)
        self.status.configure(text=f"{label} 没起来，已回到 DX11。原因：{exc}")
        if "dx11" in self.mode_radios:
            self._select_mode("dx11")
        self._start_ready = True
        self.primary.configure(
            text=self._start_text("dx11"), state="normal", command=self._on_start
        )

    def _dx_fallback_failed(self, exc: Exception, restore_exc: Exception, label: str) -> None:
        self._start_ready = False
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
        existing = getattr(self, "_mods_window", None)
        try:
            if existing is not None and existing.winfo_exists():
                existing._bring_to_front()
                return
        except Exception:
            pass
        self._mods_window = ModsWindow(self, self.app)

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
            show_info(
                self,
                "还没有首次打开启动器的快照。\n\n"
                "先用这一版启动器正常启动一次游戏，快照会自动建立；之后就能一键回退。",
            )
            return
        if not messagebox.askyesno(
            "一键回退",
            "把游戏和 XXMI 还原到第一次打开启动器之前的状态？\n\n"
            "第一次打开时没有、之后新增的注入器 / ReShade / Overtone / "
            "WWMI-DX12 文件会被删除；当前状态会先备份到 data\\backups\\"
            "before-rollback-*。游戏、XXMI 和 Timbre 会自动结束。\n\n"
            "如果之后还要用启动器启动，它会重新准备并写入注入文件。",
            parent=self,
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
            self.status.configure(
                text=(
                    f"回退完成，但有 {len(failed)} 项失败："
                    + "、".join(str(item) for item in failed[:3])
                    + f"；回退前状态备份：{backup}"
                )
            )
        else:
            self.status.configure(
                text=f"已回到第一次打开启动器前的状态；回退前状态备份：{backup}"
            )
        show_info(
            self,
            ("回退完成，但有文件未能还原，详见 data\\logs。\n\n" if failed else
             "已回到第一次打开启动器前的状态。\n\n")
            + f"回退前状态备份：{backup}",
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
