"""Mod switch window: folder prefix and Overtone profile in one place."""

from __future__ import annotations

import threading
from pathlib import Path
from tkinter import messagebox
from typing import TYPE_CHECKING, Callable

import customtkinter as ctk

from ..core.diagnostics import get_logger, log_error
from ..core.errors import AppError
from ..core.overtone_mods import OvertoneModLibrary
from .widgets import show_error

if TYPE_CHECKING:
    from ..app import Application


class ModsWindow(ctk.CTkToplevel):
    """One switch per mod.  The folder prefix is authoritative.

    Toggling renames the folder (so 3DMigoto / JASM / XXMI see the state) and
    adds or removes the mod id in ``overtone.profile.toml`` (so Overtone sees
    the same state).  "从文件夹同步" is the one-way import used after JASM
    itself renames folders.
    """

    def __init__(self, master, app: "Application") -> None:
        super().__init__(master)
        self.app = app
        self._log = get_logger()
        self._library: OvertoneModLibrary | None = None
        self._mods: list[dict[str, object]] = []
        self._busy = False
        self._native_mode = bool(
            getattr(self.app.config, "overtone_native_backend", True)
            and hasattr(
                getattr(self.app, "dual_mode", None),
                "native_mod_service",
            )
        )
        self._native_mods: list[dict[str, object]] = []
        self._native_data: dict[str, object] | None = None
        self._native_root = ""

        self.title("Mod 开关 · Overtone / WWMI")
        self.geometry("780x640")
        self.minsize(660, 480)
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(3, weight=1)
        self._build()
        self.after(100, self.refresh)
        self._setup_drop()
        self.after(40, self._bring_to_front)

    # ------------------------------------------------------------------ ui
    def _build(self) -> None:
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=0, padx=20, pady=(16, 4), sticky="ew")
        header.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            header,
            text="Mod 开关",
            font=ctk.CTkFont(size=22, weight="bold"),
            anchor="w",
        ).grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(
            header,
            text=(
                "Mod 列表、启用/停用、导入全部走 Timbre 原生后端（set_mod_states / describe_library / rescan）。"
                if self._native_mode
                else "开关会同时改文件夹的 DISABLED_ 前缀和 Overtone 的 overtone.profile.toml。"
            ),
            font=ctk.CTkFont(size=12),
            text_color=("gray40", "gray65"),
            anchor="w",
        ).grid(row=1, column=0, sticky="w", pady=(2, 0))

        info = ctk.CTkFrame(self, corner_radius=10, fg_color=("gray92", "gray17"))
        info.grid(row=1, column=0, padx=20, pady=(8, 4), sticky="ew")
        info.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(
            info, text="库目录", width=56, anchor="w", text_color=("gray40", "gray60")
        ).grid(row=0, column=0, padx=(14, 6), pady=(9, 2), sticky="w")
        self.library_label = ctk.CTkLabel(
            info, text="-", anchor="w", font=ctk.CTkFont(size=11)
        )
        self.library_label.grid(row=0, column=1, padx=(0, 14), pady=(9, 2), sticky="ew")
        ctk.CTkLabel(
            info, text="Profile", width=56, anchor="w", text_color=("gray40", "gray60")
        ).grid(row=1, column=0, padx=(14, 6), pady=(2, 9), sticky="w")
        self.profile_label = ctk.CTkLabel(
            info, text="-", anchor="w", font=ctk.CTkFont(size=11)
        )
        self.profile_label.grid(row=1, column=1, padx=(0, 14), pady=(2, 9), sticky="ew")
        self.search_var = ctk.StringVar()
        self.search_entry = ctk.CTkEntry(
            info,
            textvariable=self.search_var,
            placeholder_text="搜索 Mod / 角色 / 作者 ...",
            height=30,
        )
        self.search_entry.grid(
            row=2, column=0, columnspan=2, padx=14, pady=(2, 10), sticky="ew"
        )
        self.search_var.trace_add("write", lambda *_: self._render_native_list())
        if not self._native_mode:
            self.search_entry.grid_remove()

        self.banner = ctk.CTkLabel(
            self,
            text="正在读取 Mod 列表 ...",
            anchor="w",
            justify="left",
            wraplength=720,
            font=ctk.CTkFont(size=12),
            text_color=("gray35", "gray70"),
        )
        self.banner.grid(row=2, column=0, padx=22, pady=(4, 4), sticky="ew")

        self.list_frame = ctk.CTkScrollableFrame(
            self, fg_color=("gray94", "gray13"), corner_radius=10
        )
        self.list_frame.grid(row=3, column=0, padx=18, pady=(2, 6), sticky="nsew")
        self.list_frame.grid_columnconfigure(0, weight=1)
        self.empty_label = ctk.CTkLabel(
            self.list_frame, text="", text_color=("gray40", "gray60")
        )
        self.empty_label.grid(row=0, column=0, pady=24)

        actions = ctk.CTkFrame(self, fg_color="transparent")
        actions.grid(row=4, column=0, padx=16, pady=(2, 4), sticky="ew")
        for index in range(6):
            actions.grid_columnconfigure(index, weight=1)
        self.buttons: list[ctk.CTkButton] = []
        specs = [
            ("刷新", self.refresh),
            ("Timbre 导入", self.on_import),
            ("从文件夹同步（JASM）", self.on_sync),
            ("全部启用", lambda: self.on_apply_all(True)),
            ("全部停用", lambda: self.on_apply_all(False)),
            ("打开库目录", self.on_open_library),
        ]
        for index, (text, command) in enumerate(specs):
            button = ctk.CTkButton(
                actions,
                text=text,
                height=32,
                fg_color="transparent",
                border_width=1,
                text_color=("gray20", "gray80"),
                hover_color=("gray85", "gray28"),
                command=command,
            )
            button.grid(row=0, column=index, padx=3, sticky="ew")
            self.buttons.append(button)
        self.import_button = self.buttons[1]

        self.sync_before_launch = ctk.BooleanVar(
            value=bool(getattr(self.app.config, "overtone_sync_mods", True))
        )
        self.sync_checkbox = ctk.CTkCheckBox(
            self,
            text="启动前与运行期间自动按文件夹前缀同步 profile（JASM 浮窗勾选即生效）",
            variable=self.sync_before_launch,
            onvalue=True,
            offvalue=False,
            command=self._on_sync_before_launch,
        )
        self.sync_checkbox.grid(row=5, column=0, padx=22, pady=(2, 2), sticky="w")

        self.help_label = ctk.CTkLabel(
            self,
            text=(
                "Mod 的启用/停用、导入、重扫全部由内置 Timbre 原生后端处理；"
                "游戏运行中也可直接导入/切换，原生热更新会同步到游戏。"
                "可把 zip / exe / 文件夹拖进本窗口直接安装 Mod。"
                if self._native_mode
                else (
                    "文件夹前缀是唯一状态：启动器打开时会自动监视改名并同步（约 1–2 秒），"
                    "JASM 浮窗勾选后不用再点按钮；没生效时点“从文件夹同步”。"
                    "Overtone 会热重载 profile；DX11 需要重进游戏。"
                    "也可把 zip / exe / 文件夹拖进本窗口直接安装 Mod。"
                )
            ),
            anchor="w",
            justify="left",
            wraplength=730,
            font=ctk.CTkFont(size=11),
            text_color=("gray45", "gray60"),
        )
        self.help_label.grid(row=6, column=0, padx=22, pady=(0, 12), sticky="ew")
        if self._native_mode:
            self.sync_checkbox.grid_remove()

    def _bring_to_front(self) -> None:
        if not self._alive():
            return
        try:
            self.deiconify()
            self.lift()
            self.attributes("-topmost", True)
            self.focus_force()
        except Exception:
            pass
        self.after(250, self._release_topmost)

    def _release_topmost(self) -> None:
        try:
            self.attributes("-topmost", False)
        except Exception:
            pass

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
            self.banner.configure(text="当前有任务进行中，稍后再拖入 Mod。")
            return
        names = "、".join(Path(item).name for item in paths[:3])
        if len(paths) > 3:
            names += " …"
        self._set_busy(True, f"正在安装拖入的 Mod：{names}")
        self._thread(
            lambda: self.app.install_dropped_mods(
                paths, on_status=self._post_banner
            ),
            self._drop_done,
            self._action_failed,
        )

    def _post_banner(self, text: str) -> None:
        if not self._alive():
            return
        self._post(lambda: self.banner.configure(text=text))

    def _drop_done(self, report) -> None:
        self._set_busy(False)
        text = report.summary() if hasattr(report, "summary") else str(report)
        errors = getattr(report, "errors", None) or []
        self.banner.configure(
            text=text
            + ("\n" + "\n".join(str(item) for item in errors[:3]) if errors else ""),
            text_color="#f87171" if errors else "#4ade80",
        )
        self.refresh()

    # ------------------------------------------------------------------ async
    def _thread(self, fn: Callable, done: Callable, error: Callable) -> None:
        def worker() -> None:
            try:
                result = fn()
            except BaseException as exc:
                log_error("Mod 窗口后台任务失败", exc)
                self._post(lambda exc=exc: error(exc))
            else:
                self._post(lambda result=result: done(result))

        threading.Thread(target=worker, daemon=True).start()

    def _alive(self) -> bool:
        """True while the Toplevel still exists (closing destroys it)."""
        try:
            return bool(self.winfo_exists())
        except Exception:
            return False

    def _post(self, callback: Callable) -> None:
        def guarded() -> None:
            if not self._alive():
                return
            try:
                callback()
            except Exception:
                if self._alive():
                    raise

        if not self._alive():
            return
        try:
            self.after(0, guarded)
        except Exception:
            pass

    def _set_busy(self, busy: bool, message: str | None = None) -> None:
        if not self._alive():
            return
        self._busy = busy
        state = "disabled" if busy else "normal"
        for button in self.buttons:
            try:
                button.configure(state=state)
            except Exception:
                return
        if message is not None:
            try:
                self.banner.configure(text=message, text_color=("gray35", "gray70"))
            except Exception:
                pass

    # ------------------------------------------------------------------ data
    def _load(self):
        library = OvertoneModLibrary.discover(
            self.app.config,
            wwmi_dir=self.app.config.wwmi_dir or None,
        )
        if library is None:
            return None
        return library, library.status()

    def refresh(self) -> None:
        if not self._alive() or self._busy:
            return
        if self._native_mode:
            self._refresh_native()
            return
        self._set_busy(True, "正在读取 Mod 列表 ...")
        self._thread(self._load, self._render, self._failed)

    # ------------------------------------------------------------------ native
    def _get_native_service(self):
        getter = getattr(self.app.dual_mode, "native_mod_service", None)
        if getter is None:
            return None
        return getter()

    def _refresh_native(self) -> None:
        self._set_busy(True, "正在读取 Mod 列表（Timbre 原生）...")
        self._thread(self._load_native, self._render_native, self._failed)

    def _load_native(self) -> dict[str, object]:
        service = self._get_native_service()
        if service is None:
            raise AppError(
                "E046",
                "Overtone 原生后端未就绪",
                hint="确认便携包包含 payload\\timbre\\timbre.exe",
            )
        scan = service.rescan()
        mods = service.mod_index()
        library = service.library()
        loadout = service.loadout()
        presets = service.presets()
        config = service.game_config()
        return {
            "scan": scan,
            "mods": mods,
            "library": library,
            "loadout": loadout,
            "presets": presets,
            "config": config,
        }

    def _render_native(self, data) -> None:
        self._set_busy(False)
        for child in self.list_frame.winfo_children():
            child.destroy()
        self._native_data = data if isinstance(data, dict) else {}
        data = self._native_data
        self._native_mods = list(data.get("mods") or [])
        config = data.get("config") or {}
        self._native_root = str(config.get("mods_root") or "")
        self.library_label.configure(text=self._native_root or "未配置")
        self.profile_label.configure(
            text=f"Timbre 原生后端 · {len(self._native_mods)} 个 Mod"
        )
        self.buttons[0].configure(text="刷新")
        self.buttons[1].configure(text="Timbre 导入")
        self.buttons[2].configure(text="重扫 Mod 库")
        scan = data.get("scan") or {}
        enabled = sum(1 for mod in self._native_mods if mod.get("enabled"))
        library = data.get("library") or []
        presets = data.get("presets") or []
        loadout = data.get("loadout") or {}
        summary = (
            f"共 {len(self._native_mods)} 个 Mod · 已启用 {enabled} 个 · "
            f"角色/武器库 {len(library)} 项 · 预设 {len(presets)} 个 · "
            f"当前搭配 {loadout.get('total', 0)} 项"
        )
        if isinstance(scan, dict) and scan.get("found") is not None:
            summary += f" · 本次扫描 {scan.get('found')} 个"
        self.banner.configure(text=summary, text_color=("gray35", "gray70"))
        self._render_native_list()

    def _render_native_list(self) -> None:
        if not self._alive() or not self._native_mode or self._native_data is None:
            return
        for child in self.list_frame.winfo_children():
            child.destroy()
        query = self.search_var.get().strip().lower()
        mods = self._native_mods
        if query:
            def matches(mod: dict[str, object]) -> bool:
                hay = " ".join(
                    str(mod.get(key) or "")
                    for key in (
                        "name",
                        "short_name",
                        "author",
                        "folder_name",
                        "object_name",
                        "object_slug",
                    )
                ).lower()
                return query in hay

            mods = [mod for mod in mods if matches(mod)]
        if not mods:
            ctk.CTkLabel(
                self.list_frame,
                text=(
                    "库里还没有 Mod。把 Mod 放进 Mods 目录后点「重扫 Mod 库」。"
                    if not self._native_mods
                    else "没有匹配搜索条件的 Mod。"
                ),
                text_color=("gray40", "gray60"),
            ).grid(row=0, column=0, pady=24)
            return
        for index, mod in enumerate(mods):
            self._add_native_row(index, mod)

    def _add_native_row(self, index: int, mod: dict[str, object]) -> None:
        row = ctk.CTkFrame(
            self.list_frame, corner_radius=8, fg_color=("gray90", "gray20")
        )
        row.grid(row=index, column=0, sticky="ew", padx=6, pady=3)
        row.grid_columnconfigure(1, weight=1)

        variable = ctk.BooleanVar(value=bool(mod.get("enabled")))
        switch = ctk.CTkSwitch(
            row,
            text="",
            width=44,
            variable=variable,
            command=lambda mod=mod, variable=variable: self._native_toggle(
                mod, variable
            ),
        )
        switch.grid(row=0, column=0, rowspan=2, padx=(12, 8), pady=8)

        ctk.CTkLabel(
            row,
            text=str(mod.get("name") or mod.get("folder_name")),
            anchor="w",
            font=ctk.CTkFont(size=13, weight="bold"),
        ).grid(row=0, column=1, sticky="ew", pady=(8, 0))
        enabled = bool(mod.get("enabled"))
        ctk.CTkLabel(
            row,
            text="已启用" if enabled else "未启用",
            anchor="e",
            font=ctk.CTkFont(size=11),
            text_color="#4ade80" if enabled else ("gray45", "gray60"),
        ).grid(row=0, column=2, padx=(8, 12), pady=(8, 0), sticky="e")

        detail_parts = []
        if mod.get("object_name") or mod.get("object_slug"):
            detail_parts.append(str(mod.get("object_name") or mod.get("object_slug")))
        if mod.get("folder_name"):
            detail_parts.append(str(mod.get("folder_name")))
        if mod.get("author"):
            detail_parts.append(str(mod.get("author")))
        ctk.CTkLabel(
            row,
            text="  ·  ".join(detail_parts),
            anchor="w",
            font=ctk.CTkFont(size=10),
            text_color=("gray45", "gray60"),
        ).grid(row=1, column=1, columnspan=2, sticky="ew", pady=(0, 8), padx=(0, 12))

    def _native_toggle(self, mod: dict[str, object], variable) -> None:
        if self._busy:
            return
        desired = bool(variable.get())
        if desired == bool(mod.get("enabled")):
            return
        name = str(mod.get("name") or mod.get("folder_name") or "")
        mod_id = int(mod.get("id") or 0)
        if mod_id <= 0:
            return
        self._set_busy(True, f"正在{'启用' if desired else '停用'} {name} ...")
        self._thread(
            lambda: self._get_native_service().set_mod_states([mod_id], desired),
            self._native_toggle_done,
            self._action_failed,
        )

    def _native_toggle_done(self, result) -> None:
        self._set_busy(False)
        steps = []
        if isinstance(result, dict):
            steps = ((result.get("plan") or {}).get("steps")) or []
        self.banner.configure(
            text=f"已更新 {len(steps)} 个 Mod（Timbre 原生）",
            text_color="#4ade80",
        )
        self.refresh()

    def _native_sync(self) -> None:
        if self._busy:
            return
        self._set_busy(True, "正在重扫 Mod 库（Timbre 原生 rescan）...")
        self._thread(
            lambda: self._get_native_service().rescan(),
            self._native_sync_done,
            self._action_failed,
        )

    def _native_sync_done(self, scan) -> None:
        self._set_busy(False)
        if isinstance(scan, dict):
            text = (
                f"Timbre 重扫完成：发现 {scan.get('found', 0)} 个，新增 {scan.get('added', 0)}，"
                f"索引 {scan.get('indexed', 0)} 个"
            )
        else:
            text = "Timbre 重扫完成"
        self.banner.configure(text=text, text_color="#4ade80")
        self.refresh()

    def _native_import(self) -> None:
        if self._busy:
            return
        self._set_busy(True, "正在通过 Timbre 原生导入/重描述 ...")

        def work():
            service = self._get_native_service()
            described = service.describe_library()
            scan = service.rescan()
            return {"describe": described, "scan": scan}

        self._thread(work, self._native_import_done, self._action_failed)

    def _native_import_done(self, data) -> None:
        self._set_busy(False)
        described = (data or {}).get("describe") or {}
        written = described.get("written", 0)
        already = described.get("already", 0)
        refused = described.get("refused") or []
        text = f"Timbre 导入完成：新描述 {written} 个，已是最新 {already} 个"
        if refused:
            text += f"，拒绝 {len(refused)} 个"
        self.banner.configure(
            text=text, text_color="#fbbf24" if refused else "#4ade80"
        )
        self.refresh()

    def _native_apply_all(self, enabled: bool) -> None:
        if self._busy:
            return
        verb = "启用" if enabled else "停用"
        pending = [
            mod
            for mod in self._native_mods
            if bool(mod.get("enabled")) != enabled and mod.get("id") is not None
        ]
        if not pending:
            self.banner.configure(text=f"所有 Mod 都已经是{verb}状态。")
            return
        if not messagebox.askyesno(
            f"全部{verb}",
            f"将{verb} {len(pending)} 个 Mod（Timbre 原生 set_mod_states）。\n\n继续吗？",
            parent=self,
        ):
            return
        ids = [int(mod["id"]) for mod in pending]
        self._set_busy(True, f"正在全部{verb} ...")
        self._thread(
            lambda: self._get_native_service().set_mod_states(ids, enabled),
            self._native_toggle_done,
            self._action_failed,
        )

    def _render(self, payload) -> None:
        if not self._alive():
            return
        self._set_busy(False)
        for child in self.list_frame.winfo_children():
            child.destroy()
        self._mods = []
        if payload is None:
            self._library = None
            self.library_label.configure(text="未找到 Overtone Mod 库")
            self.profile_label.configure(text="-")
            self.empty_label = ctk.CTkLabel(
                self.list_frame,
                text=(
                    "没有找到 Overtone 的 Mod 库。\n"
                    "先用 Overtone 模式启动一次游戏，让 Overtone 生成 "
                    "overtone.profile.toml。"
                ),
                justify="left",
                text_color="#fbbf24",
            )
            self.empty_label.grid(row=0, column=0, pady=24, padx=12)
            self.banner.configure(
                text="未找到 Overtone 库：先启动一次 Overtone 模式。",
                text_color="#fbbf24",
            )
            for button in self.buttons:
                button.configure(state="normal")
            return

        library, status = payload
        self._library = library
        self.library_label.configure(text=str(library.root))
        self.profile_label.configure(
            text=str(library.profile)
            + ("" if status.get("profile_exists") else "（不存在）")
        )
        if status.get("error"):
            self.banner.configure(text=str(status["error"]), text_color="#f87171")
            return
        self._mods = list(status.get("mods") or [])
        undescribed = [mod for mod in self._mods if not mod.get("converted")]
        self.import_button.configure(
            text=(
                f"Timbre 导入（{len(undescribed)}）"
                if undescribed
                else "Timbre 导入"
            )
        )
        if not self._mods:
            ctk.CTkLabel(
                self.list_frame,
                text="库里还没有 Mod。把 Mod 放进 WWMI\\Mods 后点“刷新”。",
                text_color=("gray40", "gray60"),
            ).grid(row=0, column=0, pady=24)
            self.banner.configure(text=status_text(status), text_color=("gray35", "gray70"))
            return
        for index, mod in enumerate(self._mods):
            self._add_row(index, mod)
        self.banner.configure(
            text=status_text(status), text_color=("gray35", "gray70")
        )

    def _add_row(self, index: int, mod: dict[str, object]) -> None:
        row = ctk.CTkFrame(
            self.list_frame, corner_radius=8, fg_color=("gray90", "gray20")
        )
        row.grid(row=index, column=0, sticky="ew", padx=6, pady=3)
        row.grid_columnconfigure(1, weight=1)

        variable = ctk.BooleanVar(value=bool(mod.get("enabled")))
        switch = ctk.CTkSwitch(
            row,
            text="",
            width=44,
            variable=variable,
            command=lambda mod=mod, variable=variable: self._on_switch(
                mod, variable
            ),
        )
        switch.grid(row=0, column=0, rowspan=2, padx=(12, 8), pady=8)

        ctk.CTkLabel(
            row,
            text=str(mod.get("name") or mod.get("folder")),
            anchor="w",
            font=ctk.CTkFont(size=13, weight="bold"),
        ).grid(row=0, column=1, sticky="ew", pady=(8, 0))

        state_text, state_color = mod_state(mod)
        ctk.CTkLabel(
            row,
            text=state_text,
            anchor="e",
            font=ctk.CTkFont(size=11),
            text_color=state_color,
        ).grid(row=0, column=2, padx=(8, 12), pady=(8, 0), sticky="e")

        detail = str(mod.get("relative") or "")
        if mod.get("author"):
            detail += f"  ·  {mod['author']}"
        ctk.CTkLabel(
            row,
            text=detail,
            anchor="w",
            font=ctk.CTkFont(size=10),
            text_color=("gray45", "gray60"),
        ).grid(row=1, column=1, columnspan=2, sticky="ew", pady=(0, 8), padx=(0, 12))

    # ------------------------------------------------------------------ actions
    def _on_switch(self, mod: dict[str, object], variable) -> None:
        if self._busy or self._library is None:
            return
        desired = bool(variable.get())
        if desired == bool(mod.get("enabled")):
            return
        name = str(mod.get("name") or mod.get("folder"))
        verb = "启用" if desired else "停用"
        relative = str(mod.get("relative") or "")
        self._set_busy(True, f"正在{verb} {name} ...")

        def work():
            return self._library.set_enabled(relative, desired)

        self._thread(work, self._toggle_done, self._action_failed)

    def _toggle_done(self, report) -> None:
        self._set_busy(False)
        self.banner.configure(text=report.summary(), text_color="#4ade80")
        self.refresh()

    def on_sync(self) -> None:
        if self._native_mode:
            self._native_sync()
            return
        if self._busy or self._library is None:
            return
        self._set_busy(True, "正在按文件夹前缀同步 Overtone profile ...")
        self._thread(
            self._library.sync_from_prefix,
            self._sync_done,
            self._action_failed,
        )

    def _sync_done(self, report) -> None:
        self._set_busy(False)
        color = "#4ade80" if not report.errors else "#f87171"
        self.banner.configure(text=report.summary(), text_color=color)
        self.refresh()

    def on_apply_all(self, enabled: bool) -> None:
        if self._native_mode:
            self._native_apply_all(enabled)
            return
        if self._busy or self._library is None:
            return
        verb = "启用" if enabled else "停用"
        pending = [
            mod for mod in self._mods if bool(mod.get("enabled")) != enabled
        ]
        if not pending:
            self.banner.configure(text=f"所有 Mod 都已经是{verb}状态。")
            return
        if not messagebox.askyesno(
            f"全部{verb}",
            f"将{verb} {len(pending)} 个 Mod（同时改文件夹前缀与 Overtone profile）。\n\n继续吗？",
            parent=self,
        ):
            return
        relatives = {str(mod.get("relative") or "") for mod in pending}
        self._set_busy(True, f"正在全部{verb} ...")

        def work():
            mods = self._library.scan()
            selected = [
                (mod, enabled)
                for mod in mods
                if mod.relative in relatives
            ]
            return self._library.apply(selected)

        self._thread(work, self._apply_done, self._action_failed)

    def _apply_done(self, report) -> None:
        self._set_busy(False)
        failed = any(change.error for change in report.changes)
        self.banner.configure(
            text=report.summary(),
            text_color="#f87171" if failed else "#4ade80",
        )
        self.refresh()

    def _on_sync_before_launch(self) -> None:
        self.app.config.overtone_sync_mods = bool(self.sync_before_launch.get())
        try:
            self.app.save_config()
        except Exception as exc:
            self._log.warning("保存 Mod 同步设置失败: %s", exc)

    def on_import(self) -> None:
        if self._native_mode:
            self._native_import()
            return
        if self._busy or self._library is None:
            return
        from ..core.overtone_import import run_intake, timbre_running

        running = timbre_running()
        if running and not messagebox.askyesno(
            "重启 Timbre 导入",
            "Timbre 正在运行，但它只在启动时做 intake。\n\n"
            "现在关闭并重启 Timbre，把新装的 Mod 导入 Overtone 库吗？",
            parent=self,
        ):
            return
        self._set_busy(True, "正在启动 Timbre 导入（可能需要 10–60 秒）...")
        self._thread(
            lambda: run_intake(
                self.app.config,
                restart=running,
                bundled=self.app.timbre_bundle,
                state_path=self.app.paths.base / "overtone-intake.json",
                close_after=True,
            ),
            self._import_done,
            self._action_failed,
        )

    def _import_done(self, report) -> None:
        self._set_busy(False)
        text = report.summary()
        if not report.error:
            text += "。到 Overtone Home 点 Read the library again，或重进游戏。"
        self.banner.configure(
            text=text,
            text_color="#f87171" if report.error else "#4ade80",
        )
        self.refresh()

    def on_open_library(self) -> None:
        root = (
            Path(self._native_root)
            if self._native_mode and self._native_root
            else (self._library.root if self._library is not None else None)
        )
        if root is None:
            return
        try:
            self.app.launcher.open_path(root)
        except Exception as exc:
            show_error(self, exc)

    def _failed(self, exc: Exception) -> None:
        if not self._alive():
            self._log.error("Mod 操作失败（窗口已关闭）: %s", exc)
            return
        self._set_busy(False)
        self._log.error("Mod 操作失败: %s", exc)
        try:
            self.banner.configure(text=str(exc), text_color="#f87171")
        except Exception:
            return
        if isinstance(exc, AppError):
            show_error(self, exc)
        else:
            show_error(
                self,
                AppError(
                    "E046",
                    f"Mod 操作失败：{exc}",
                    hint="查看日志；必要时关闭游戏后重试",
                ),
            )

    def _action_failed(self, exc: Exception) -> None:
        # A switch already moved visually before the rename failed; reload so
        # the row shows the state on disk again.
        self._failed(exc)
        try:
            self.after(300, self.refresh)
        except Exception:
            pass


def mod_state(mod: dict[str, object]) -> tuple[str, object]:
    enabled = bool(mod.get("enabled"))
    converted = bool(mod.get("converted"))
    readable = mod.get("readable")
    in_profile = bool(mod.get("in_profile"))
    if converted and readable is False:
        # an old format (43/63/66/82) or a newer than 97: the deployed host refuses it, so
        # it cannot be drawn even though a description file exists.
        return ("描述格式不兼容（需 Timbre 重描述）", "#f87171")
    if not converted:
        return ("未入库（需 Timbre 导入）", "#fbbf24")
    if enabled and in_profile:
        return ("Overtone 已激活", "#4ade80")
    if enabled and not in_profile:
        return ("待同步（点“从文件夹同步”）", "#fbbf24")
    if not enabled and in_profile:
        # Selected in Overtone's Home while the folder stays DISABLED_.
        # That is a real selection (Overtone draws by the profile), not an
        # error; the launcher keeps it until the folder is renamed.
        return ("Overtone 已启用（文件夹停用）", "#fbbf24")
    return ("Overtone 未激活", ("gray45", "gray60"))


def status_text(status: dict[str, object]) -> str:
    active = status.get("active", 0)
    total = status.get("total", 0)
    inconsistent = status.get("inconsistent") or []
    text = (
        f"共 {total} 个 Mod · 文件夹启用 {status.get('enabled', 0)} 个 · "
        f"Overtone 激活 {active} 个"
    )
    if inconsistent:
        text += f" · {len(inconsistent)} 个前缀与 Overtone 状态不同（每行有说明）"
    return text
