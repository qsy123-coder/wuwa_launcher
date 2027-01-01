"""Mod management page: folder prefix and Overtone profile in one place."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Callable

import customtkinter as ctk

from ..core.diagnostics import get_logger, log_error
from ..core.errors import AppError
from ..core.mod_watch import ModsFolderWatcher
from ..core.mod_thumbs import (
    attach_cover_metadata,
    cover_cache_key,
    load_thumbnail,
    resolve_mod_cover,
)
from ..core import startup_log
from ..core.overtone_mods import (
    OvertoneModLibrary,
    upgrade_legacy_descriptions,
)
from . import theme as T
from .widgets import (
    FlatButton,
    FlatCheckBox,
    FlatEntry,
    FlatFrame,
    FlatLabel,
    FlatScrollFrame,
    FlatSwitch,
    FlatThumbnail,
    ask_confirm,
    make_threadsafe_post,
    show_error,
)

if TYPE_CHECKING:
    from ..app import Application
    from .app_window import AppWindow


class ModsPage(FlatFrame):
    """One switch per mod.  The folder prefix is authoritative.

    Toggling renames the folder (so 3DMigoto / JASM / XXMI see the state) and
    adds or removes the mod id in ``overtone.profile.toml`` (so Overtone sees
    the same state).  "从文件夹同步" is the one-way import used after JASM
    itself renames folders.
    """

    title = "Mod 管理"
    _THUMB_WIDTH = 96
    _THUMB_HEIGHT = 60

    def __init__(self, master, window: "AppWindow") -> None:
        super().__init__(master, fg_color=T.WHITE)
        self.window = window
        self.app: "Application" = window.app
        self._log = get_logger()
        self._library: OvertoneModLibrary | None = None
        self._mods: list[dict[str, object]] = []
        self._busy = False
        self._loaded = False
        self._needs_refresh = True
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
        self._thumb_widgets: dict[str, FlatThumbnail] = {}
        self._photo_cache: dict[str, object] = {}
        self._thumb_failed: set[str] = set()
        self._thumb_generation = 0
        self._native_rows: dict[str, dict[str, object]] = {}
        self._native_summary_data: dict[str, object] = {}
        self._watch_ignore_until = 0.0
        self._post = make_threadsafe_post(self)
        self._mods_watcher = ModsFolderWatcher(
            self._watch_root, self._external_mods_changed
        )

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(3, weight=1)
        self._build()
        self.bind("<Destroy>", self._on_destroy, add="+")

    def prefetch(self) -> None:
        """Start the first load in the background before the page is opened."""
        if self._busy or self._loaded:
            return
        self._needs_refresh = False
        self.refresh()

    def on_show(self) -> None:
        # A hidden prefetch can finish before bootstrap has selected the library.
        if self._busy:
            self._needs_refresh = True
            return
        self.refresh()

    def _is_active_page(self) -> bool:
        window = getattr(self, "window", None)
        if window is None:
            return True
        return getattr(window, "_current", "") == "mods"

    # ------------------------------------------------------------------ ui
    def _build(self) -> None:
        head = FlatFrame(self, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", pady=(0, 20))
        head.grid_columnconfigure(0, weight=1)
        FlatLabel(
            head,
            text="Mod 管理",
            anchor="w",
            font=T.Fonts.display,
            text_color=T.BLACK,
        ).grid(row=0, column=0, sticky="w")
        FlatLabel(
            head,
            text=(
                "Mod 列表、启用/停用、导入全部由内置 Timbre 原生后端处理。"
                if self._native_mode
                else "开关会同时改文件夹的 DISABLED_ 前缀和 Overtone 的 overtone.profile.toml。"
            ),
            anchor="w",
            justify="left",
            wraplength=680,
            font=T.Fonts.body,
            text_color=T.BLACK,
        ).grid(row=1, column=0, sticky="w", pady=(6, 0))
        self.add_button = FlatButton(
            head,
            text="添加模组",
            width=132,
            height=42,
            variant="primary",
            atomic=False,
            command=self.on_add_mods,
        )
        self.add_button.grid(
            row=0, column=1, rowspan=2, padx=(16, 0), sticky="e"
        )

        info = FlatFrame(
            self,
            corner_radius=0,
            fg_color=T.WHITE,
            border_width=T.BORDER_W,
            border_color=T.BLACK,
        )
        info.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        info.grid_columnconfigure(1, weight=1)
        info.grid_columnconfigure(3, weight=1)
        FlatLabel(
            info, text="库目录", anchor="w",
            font=T.Fonts.small, text_color=T.BLACK,
        ).grid(row=0, column=0, padx=(14, 8), pady=(10, 4), sticky="w")
        self.library_label = FlatLabel(
            info, text="-", anchor="w", font=T.Fonts.small, text_color=T.BLACK
        )
        self.library_label.grid(row=0, column=1, padx=(0, 8), pady=(10, 4), sticky="ew")
        self.change_library_button = FlatButton(
            info,
            text="更改文件夹",
            width=96,
            height=30,
            variant="secondary",
            atomic=False,
            command=self.on_change_library,
        )
        self.change_library_button.grid(
            row=0, column=4, padx=(0, 14), pady=(10, 4), sticky="e"
        )
        FlatLabel(
            info, text="Profile", anchor="w",
            font=T.Fonts.small, text_color=T.BLACK,
        ).grid(row=0, column=2, padx=(8, 8), pady=(10, 4), sticky="w")
        self.profile_label = FlatLabel(
            info, text="-", anchor="w", font=T.Fonts.small, text_color=T.BLACK
        )
        self.profile_label.grid(row=0, column=3, padx=(0, 8), pady=(10, 4), sticky="ew")
        self._search_hint = "搜索 Mod / 角色 / 作者 ..."
        self.search_var = ctk.StringVar(value=self._search_hint)
        self.search_entry = FlatEntry(
            info,
            textvariable=self.search_var,
            height=38,
            border_width=T.BORDER_W,
            fg_color=T.WHITE,
            border_color=T.BLACK,
            text_color=T.BLACK,
            font=T.Fonts.body,
        )
        self.search_entry.bind("<FocusIn>", self._on_search_focus_in)
        self.search_entry.bind("<FocusOut>", self._on_search_focus_out)
        self.search_entry.grid(
            row=1, column=0, columnspan=5, padx=14, pady=(4, 10), sticky="ew"
        )
        self.search_var.trace_add("write", lambda *_: self._render_native_list())
        if not self._native_mode:
            self.search_entry.grid_remove()

        self.banner = FlatLabel(
            self,
            text="正在读取 Mod 列表 ...",
            anchor="w",
            justify="left",
            wraplength=540,
            font=T.Fonts.small,
            text_color=T.BLACK,
        )
        self.banner.grid(row=2, column=0, sticky="ew", pady=(4, 8))

        self._list_scroll = FlatScrollFrame(
            self,
            fg_color=T.WHITE,
            border_width=T.BORDER_W,
            border_color=T.BLACK,
        )
        self._list_scroll.grid(row=3, column=0, sticky="nsew", pady=(0, 8))
        self.list_frame = self._list_scroll.inner
        self.list_frame.grid_columnconfigure(0, weight=1)
        self.empty_label = FlatLabel(
            self.list_frame, text="", text_color=T.TEXT_MUTED
        )
        self.empty_label.grid(row=0, column=0, pady=24)

        actions = FlatFrame(self, fg_color="transparent")
        actions.grid(row=4, column=0, sticky="ew", pady=(0, 4))
        for index in range(6):
            actions.grid_columnconfigure(index, weight=1)
        self.buttons: list[FlatButton] = []
        specs = [
            ("刷新", self.refresh),
            ("Timbre 导入", self.on_import),
            ("文件夹同步", self.on_sync),
            ("全部启用", lambda: self.on_apply_all(True)),
            ("全部停用", lambda: self.on_apply_all(False)),
            ("打开库目录", self.on_open_library),
        ]
        for index, (text, command) in enumerate(specs):
            button = FlatButton(
                actions,
                text=text,
                height=40,
                variant="secondary",
                atomic=False,
                command=command,
            )
            button.grid(row=0, column=index, padx=(0 if index == 0 else 8, 0), sticky="ew")
            self.buttons.append(button)
        self.import_button = self.buttons[1]

        self.sync_before_launch = ctk.BooleanVar(
            value=bool(getattr(self.app.config, "overtone_sync_mods", True))
        )
        self.sync_checkbox = FlatCheckBox(
            self,
            text="启动前与运行期间自动按文件夹前缀同步 profile（JASM 浮窗勾选即生效）",
            variable=self.sync_before_launch,
            onvalue=True,
            offvalue=False,
            command=self._on_sync_before_launch,
            font=T.Fonts.small,
            text_color=T.BLACK,
            fg_color=T.BLACK,
            hover_color=T.PINK,
            border_color=T.BLACK,
            border_width=T.BORDER_W,
            checkmark_color=T.WHITE,
            checkbox_width=18,
            checkbox_height=18,
        )
        self.sync_checkbox.grid(row=5, column=0, sticky="w", pady=(4, 2))

        self.help_label = FlatLabel(
            self,
            text=(
                "点「添加模组」选择文件夹 / zip / rar / 7z / exe，或直接拖进窗口安装；启用、停用与热更新走 Timbre 原生后端。"
                if self._native_mode
                else "点「添加模组」选择文件夹 / zip / rar / 7z / exe，或直接拖进窗口安装；文件夹前缀是唯一状态，必要时点“文件夹同步”。"
            ),
            anchor="w",
            justify="left",
            wraplength=680,
            font=T.Fonts.small,
            text_color=T.BLACK,
        )
        self.help_label.grid(row=6, column=0, sticky="ew", pady=(6, 0))
        if self._native_mode:
            self.sync_checkbox.grid_remove()

    def _on_search_focus_in(self, _event=None) -> None:
        if self.search_var.get() == self._search_hint:
            self.search_var.set("")

    def _on_search_focus_out(self, _event=None) -> None:
        if not self.search_var.get().strip():
            self.search_var.set(self._search_hint)

    # ------------------------------------------------------------------ drop
    def _install_paths(
        self, paths: list[str], *, label: str, busy_text: str
    ) -> None:
        if not paths:
            return
        if self._busy:
            self.banner.configure(text=busy_text)
            return
        names = "、".join(Path(item).name for item in paths[:3])
        if len(paths) > 3:
            names += " …"
        self._set_busy(True, f"正在安装{label}的 Mod：{names}")
        self._thread(
            lambda: self.app.install_dropped_mods(
                paths, on_status=self._post_banner
            ),
            self._drop_done,
            self._action_failed,
        )

    def on_drop_paths(self, paths: list[str]) -> None:
        self._install_paths(
            list(paths or []),
            label="拖入",
            busy_text="当前有任务进行中，稍后再拖入 Mod。",
        )

    _on_drop_paths = on_drop_paths

    def on_add_mods(self) -> None:
        if self._busy:
            self.banner.configure(text="当前有任务进行中，稍后再添加 Mod。")
            return
        chooser = getattr(self.window, "choose_add_source", None)
        choice = None
        if callable(chooser):
            try:
                choice = chooser()
            except Exception as exc:
                self._log.warning("打开添加模组选择框失败: %s", exc)
                return
        if choice not in ("files", "folder"):
            return
        # Let Tk deliver Expose and paint the widgets uncovered by ModalCanvas
        # before Windows starts the blocking native file picker.
        self.after(45, lambda: self._pick_mod_source(choice))

    def _pick_mod_source(self, choice: str) -> None:
        if self._busy or not self._alive():
            return
        from tkinter import filedialog

        suspender = getattr(self.window, "suspend_click_overlay", None)
        resumer = getattr(self.window, "resume_click_overlay", None)
        if callable(suspender):
            try:
                suspender()
            except Exception:
                pass
        try:
            if choice == "files":
                picked = filedialog.askopenfilenames(
                    parent=self.window,
                    title="选择 Mod 压缩包或 exe",
                    filetypes=[
                        ("Mod 压缩包 / 自解压 exe", "*.zip *.rar *.7z *.exe"),
                        ("所有文件", "*.*"),
                    ],
                )
                paths = [str(item) for item in (picked or ()) if str(item)]
            else:
                picked = filedialog.askdirectory(
                    parent=self.window,
                    title="选择 Mod 文件夹",
                    mustexist=True,
                )
                paths = [str(picked)] if picked else []
        except Exception as exc:
            self._log.warning("选择 Mod 路径失败: %s", exc)
            if callable(resumer):
                resumer()
            return
        if callable(resumer):
            resumer()
        self._install_paths(
            paths,
            label="所选",
            busy_text="当前有任务进行中，稍后再添加 Mod。",
        )

    @staticmethod
    def _resolve_library_choice(path: Path) -> Path:
        """If the user picked a WWMI tree, use its ``Mods`` subfolder."""
        try:
            if (path / "d3dx.ini").is_file() and (path / "Mods").is_dir():
                return path / "Mods"
        except OSError:
            pass
        return path

    def on_change_library(self) -> None:
        if self._busy:
            self.banner.configure(text="当前有任务进行中，稍后再更改库目录。")
            return
        from tkinter import filedialog

        if self._native_mode:
            current = str(getattr(self, "_native_root", "") or "")
        else:
            current = (
                str(self._library.root) if self._library is not None else ""
            )
        if not current:
            wwmi = str(getattr(self.app.config, "wwmi_dir", "") or "")
            current = str(Path(wwmi) / "Mods") if wwmi else ""
        initial = current if current and Path(current).is_dir() else None
        suspender = getattr(self.window, "suspend_click_overlay", None)
        resumer = getattr(self.window, "resume_click_overlay", None)
        if callable(suspender):
            try:
                suspender()
            except Exception:
                pass
        dialog_options = {
            "parent": self.window,
            "title": "选择 Mod 库目录（需与设置中的 WWMI\\Mods 一致）",
            "mustexist": True,
        }
        if initial:
            dialog_options["initialdir"] = initial
        try:
            picked = filedialog.askdirectory(**dialog_options)
        except Exception as exc:
            self._log.warning("选择 Mod 库目录失败: %s", exc)
            if callable(resumer):
                resumer()
            return
        if callable(resumer):
            resumer()
        if not picked:
            return
        target = self._resolve_library_choice(Path(picked))
        try:
            same = bool(current) and (
                Path(current).resolve() == target.resolve()
            )
        except OSError:
            same = False
        if same:
            self.banner.configure(
                text=f"Mod 库目录未变化：{target}",
                text_color=T.TEXT_MUTED,
            )
            return
        if self._busy:
            return
        self._set_busy(True, f"正在切换 Mod 库目录到 {target} ...")

        def work():
            from ..core.overtone_mode import set_overtone_library

            service = self._get_native_service() if self._native_mode else None
            install = getattr(self.app.config, "game_root", "") or None
            result = set_overtone_library(
                target, install_dir=install, service=service
            )
            try:
                self.app.config.overtone_library = str(
                    result.get("library") or target
                )
                self.app.save_config()
            except Exception as exc:  # noqa: BLE001
                startup_log.log(
                    f"mods: 保存库目录配置失败: {exc}", "WARNING"
                )
            return result

        self._thread(work, self._library_changed, self._action_failed)

    def _library_changed(self, result) -> None:
        self._set_busy(False)
        library = str((result or {}).get("library") or "")
        if self._native_mode and library:
            self._native_root = library
        self._watch_ignore_until = time.monotonic() + 1.5
        self.banner.configure(
            text=f"Mod 库目录已切换：{library or '-'}",
            text_color=T.SUCCESS,
        )
        self.refresh()

    def _post_banner(self, text: str) -> None:
        if not self._alive():
            return
        self._post(lambda: self.banner.configure(text=text))

    def _drop_done(self, report) -> None:
        self._set_busy(False)
        self._watch_ignore_until = time.monotonic() + 1.5
        text = report.summary() if hasattr(report, "summary") else str(report)
        errors = getattr(report, "errors", None) or []
        self.banner.configure(
            text=text
            + ("\n" + "\n".join(str(item) for item in errors[:3]) if errors else ""),
            text_color=T.DANGER if errors else T.SUCCESS,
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
        """True while the page widget still exists."""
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
        if not busy and getattr(self, "_needs_refresh", False) and self._is_active_page():
            self._needs_refresh = False
            self.after_idle(self.refresh)
        state = "disabled" if busy else "normal"
        controls = list(self.buttons)
        add_button = getattr(self, "add_button", None)
        if add_button is not None:
            controls.append(add_button)
        change_library = getattr(self, "change_library_button", None)
        if change_library is not None:
            controls.append(change_library)
        for button in controls:
            try:
                button.configure(state=state)
            except Exception:
                return
        if message is not None:
            try:
                self.banner.configure(text=message, text_color=T.TEXT_MUTED)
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
        try:
            upgrade_legacy_descriptions(library.root)
        except Exception as exc:  # noqa: BLE001
            startup_log.log(f"mods: 升级旧格式描述失败: {exc}", "WARNING")
        return library, library.status()

    def refresh(self) -> None:
        if not self._alive():
            return
        if self._busy:
            self._needs_refresh = True
            return
        self._needs_refresh = False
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
        try:
            config = service.game_config() or {}
        except Exception:
            config = {}
        root_hint = str(config.get("mods_root") or "")
        upgraded: list[str] = []
        if root_hint:
            try:
                upgraded = [
                    f"{path.name}({old}->98)"
                    for path, old in upgrade_legacy_descriptions(root_hint)
                ]
            except Exception as exc:  # noqa: BLE001
                startup_log.log(
                    f"mods: 升级旧格式描述失败: {exc}", "WARNING"
                )
        scan = service.rescan()
        mods = service.mod_index()
        if isinstance(mods, list):
            attach_cover_metadata(mods, root_hint or None)
        library = service.library()
        loadout = service.loadout()
        presets = service.presets()
        return {
            "scan": scan,
            "mods": mods,
            "library": library,
            "loadout": loadout,
            "presets": presets,
            "config": config,
            "legacy_upgraded": upgraded,
        }

    def _tag_atomic(self) -> None:
        try:
            self.window._apply_atomic_tags(self.list_frame)
        except Exception:
            pass

    def _render_native(self, data) -> None:
        self._set_busy(False)
        self._native_data = data if isinstance(data, dict) else {}
        data = self._native_data
        self._native_mods = list(data.get("mods") or [])
        config = data.get("config") or {}
        self._native_root = str(config.get("mods_root") or "")
        self.library_label.configure(text=self._native_root or "未配置")
        self.profile_label.configure(
            text=f"Timbre 原生后端 · {len(self._native_mods)} 个 Mod"
        )
        self._start_mods_watcher()
        self.buttons[0].configure(text="刷新")
        self.buttons[1].configure(text="Timbre 导入")
        self.buttons[2].configure(text="重扫 Mod 库")
        scan = data.get("scan") or {}
        enabled = sum(1 for mod in self._native_mods if mod.get("enabled"))
        library = data.get("library") or []
        presets = data.get("presets") or []
        loadout = data.get("loadout") or {}
        self._native_summary_data = {
            "scan": scan,
            "library": len(library),
            "presets": len(presets),
            "loadout": loadout.get("total", 0) if isinstance(loadout, dict) else 0,
        }
        summary = (
            f"共 {len(self._native_mods)} 个 Mod · 已启用 {enabled} 个 · "
            f"角色/武器库 {len(library)} 项 · 预设 {len(presets)} 个 · "
            f"当前搭配 {self._native_summary_data['loadout']} 项"
        )
        if isinstance(scan, dict) and scan.get("found") is not None:
            summary += f" · 本次扫描 {scan.get('found')} 个"
        upgraded = data.get("legacy_upgraded") or []
        if upgraded:
            summary += f" · 已升级旧格式描述 {len(upgraded)} 个"
        self.banner.configure(
            text=summary,
            text_color=T.MINT if upgraded else T.TEXT_MUTED,
        )
        self._loaded = True
        self._render_native_list()

    @staticmethod
    def _native_row_key(mod: dict[str, object]) -> str:
        raw_id = mod.get("id")
        if raw_id not in (None, ""):
            return f"id:{raw_id}"
        for field in ("path", "relative", "folder_name"):
            value = mod.get(field)
            if value not in (None, ""):
                return f"{field}:{value}"
        return f"object:{id(mod)}"

    @staticmethod
    def _native_detail_text(mod: dict[str, object]) -> str:
        parts = []
        if mod.get("object_name") or mod.get("object_slug"):
            parts.append(str(mod.get("object_name") or mod.get("object_slug")))
        if mod.get("folder_name"):
            parts.append(str(mod.get("folder_name")))
        if mod.get("author"):
            parts.append(str(mod.get("author")))
        return "  ·  ".join(parts)

    def _apply_native_row(self, rowdata: dict[str, object], mod: dict[str, object]) -> None:
        rowdata["mod"] = mod
        name = str(mod.get("name") or mod.get("folder_name") or "")
        detail = ModsPage._native_detail_text(mod)
        enabled = bool(mod.get("enabled"))
        try:
            rowdata["name_label"].configure(text=name)
            rowdata["detail_label"].configure(text=detail)
            rowdata["state_label"].configure(
                text="已启用" if enabled else "已停用",
                fg_color=T.MINT if enabled else T.BLACK,
                text_color=T.WHITE,
            )
        except Exception:
            pass
        variable = rowdata.get("variable")
        if variable is not None:
            try:
                if bool(variable.get()) != enabled:
                    variable.set(enabled)
            except Exception:
                pass

    def _create_native_row(self, mod: dict[str, object]) -> dict[str, object]:
        key = self._native_row_key(mod)
        row = FlatFrame(
            self.list_frame, corner_radius=0, fg_color=T.WHITE,
            border_width=T.BORDER_W, border_color=T.BLACK,
        )
        row.grid_columnconfigure(2, weight=1)
        thumb = self._make_thumbnail(row, mod)
        thumb.grid(row=0, column=0, rowspan=2, padx=(12, 12), pady=10)
        variable = ctk.BooleanVar(value=bool(mod.get("enabled")))
        switch = FlatSwitch(
            row,
            variable=variable,
            command=lambda key=key, variable=variable: self._native_toggle_key(
                key, variable
            ),
        )
        switch.grid(row=0, column=3, rowspan=2, padx=(12, 8), sticky="e")
        delete_button = FlatButton(
            row,
            text="删除",
            width=68,
            height=32,
            variant="secondary",
            atomic=False,
            command=lambda key=key: self._native_delete_key(key),
        )
        delete_button.grid(row=0, column=4, rowspan=2, padx=(0, 14))
        name_label = FlatLabel(
            row,
            text=str(mod.get("name") or mod.get("folder_name")),
            anchor="w",
            font=T.Fonts.button,
            text_color=T.TEXT,
        )
        name_label.grid(row=0, column=1, sticky="ew", pady=(10, 0))
        state_label = FlatLabel(
            row,
            text="已启用" if bool(mod.get("enabled")) else "已停用",
            width=72,
            height=32,
            font=T.Fonts.small,
            fg_color=T.MINT if bool(mod.get("enabled")) else T.BLACK,
            text_color=T.WHITE,
            corner_radius=0,
        )
        state_label.grid(
            row=0, column=2, rowspan=2, padx=(8, 12), pady=0, sticky="e"
        )
        detail_label = FlatLabel(
            row,
            text=self._native_detail_text(mod),
            anchor="w",
            font=T.Fonts.small,
            text_color=T.BLACK,
        )
        detail_label.grid(
            row=1, column=1, columnspan=1, sticky="ew",
            pady=(0, 10), padx=(0, 12),
        )
        rowdata: dict[str, object] = {
            "key": key,
            "row": row,
            "thumb": thumb,
            "switch": switch,
            "variable": variable,
            "delete_button": delete_button,
            "name_label": name_label,
            "state_label": state_label,
            "detail_label": detail_label,
            "mod": mod,
        }
        self._native_rows[key] = rowdata
        return rowdata

    def _render_native_list(self) -> None:
        if not self._alive() or not self._native_mode or self._native_data is None:
            return
        query = self.search_var.get().strip().lower()
        if query == self._search_hint.lower():
            query = ""
        desired: dict[str, dict[str, object]] = {}
        for mod in self._native_mods:
            desired[self._native_row_key(mod)] = mod
        for key in list(self._native_rows):
            rowdata = self._native_rows[key]
            if key in desired:
                continue
            try:
                rowdata["row"].destroy()
            except Exception:
                pass
            try:
                old_mod = rowdata.get("mod")
                if isinstance(old_mod, dict):
                    self._thumb_widgets.pop(
                        self._thumb_widget_key(old_mod), None
                    )
            except Exception:
                pass
            self._native_rows.pop(key, None)
        for mod in self._native_mods:
            key = self._native_row_key(mod)
            rowdata = self._native_rows.get(key)
            if rowdata is None or not rowdata.get("row").winfo_exists():
                rowdata = self._create_native_row(mod)
            else:
                self._apply_native_row(rowdata, mod)
            rowdata["mod"] = mod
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

            visible_mods = [mod for mod in self._native_mods if matches(mod)]
        else:
            visible_mods = list(self._native_mods)
        visible_keys = set()
        for index, mod in enumerate(visible_mods):
            key = self._native_row_key(mod)
            rowdata = self._native_rows.get(key)
            if rowdata is None:
                continue
            try:
                row = rowdata["row"]
                row.grid(row=index, column=0, sticky="ew", padx=8, pady=5)
            except Exception:
                pass
            visible_keys.add(key)
        for key, rowdata in self._native_rows.items():
            if key in visible_keys:
                continue
            try:
                rowdata["row"].grid_remove()
            except Exception:
                pass
        if hasattr(self, "empty_label"):
            try:
                if not self.empty_label.winfo_exists():
                    self.empty_label = FlatLabel(
                        self.list_frame, text="", text_color=T.TEXT_MUTED,
                        font=T.Fonts.body,
                    )
            except Exception:
                pass
        if not visible_mods:
            try:
                self.empty_label.configure(
                    text=(
                        "库里还没有 Mod。把 Mod 放进 Mods 目录后点「重扫 Mod 库」。"
                        if not self._native_mods
                        else "没有匹配搜索条件的 Mod。"
                    )
                )
                self.empty_label.grid(row=0, column=0, pady=24)
            except Exception:
                pass
        else:
            try:
                self.empty_label.grid_remove()
            except Exception:
                pass
        self._thumb_generation += 1
        self._start_thumb_loader(self._visible_thumb_items(visible_mods))

    def _thumb_widget_key(self, mod: dict[str, object]) -> str:
        for field in ("path", "id", "relative", "folder_name"):
            value = mod.get(field)
            if value not in (None, ""):
                return f"{field}:{value}"
        return f"object:{id(mod)}"

    def _make_thumbnail(self, parent, mod: dict[str, object]) -> FlatThumbnail:
        widget = FlatThumbnail(
            parent,
            width=self._THUMB_WIDTH,
            height=self._THUMB_HEIGHT,
            placeholder="✦",
        )
        key = str(mod.get("_thumb_key") or "")
        if key:
            photo = self._photo_cache.get(key)
            if photo is not None:
                widget.set_photo(photo)
        self._thumb_widgets[self._thumb_widget_key(mod)] = widget
        return widget

    def _visible_thumb_items(
        self, mods: list[dict[str, object]]
    ) -> list[tuple[str, str, str]]:
        items: list[tuple[str, str, str]] = []
        for mod in mods:
            widget_key = self._thumb_widget_key(mod)
            if widget_key not in self._thumb_widgets:
                continue
            key = str(mod.get("_thumb_key") or "")
            path = str(mod.get("_thumb_path") or "")
            if not key or not path:
                continue
            if key in self._photo_cache or key in self._thumb_failed:
                continue
            items.append((widget_key, path, key))
        return items

    def _start_thumb_loader(self, items: list[tuple[str, str, str]]) -> None:
        if not items:
            return
        generation = self._thumb_generation

        def worker() -> None:
            for widget_key, path, key in items:
                if generation != self._thumb_generation:
                    return
                try:
                    image = load_thumbnail(
                        path, self._THUMB_WIDTH, self._THUMB_HEIGHT
                    )
                except Exception:
                    self._post(
                        lambda key=key: self._mark_thumb_failed(key)
                    )
                    continue
                self._post(
                    lambda widget_key=widget_key, key=key, image=image: (
                        self._apply_thumbnail(
                            generation, widget_key, key, image
                        )
                    )
                )

        threading.Thread(target=worker, daemon=True).start()

    def _mark_thumb_failed(self, key: str) -> None:
        if not self._alive():
            return
        self._thumb_failed.add(key)

    def _apply_thumbnail(
        self, generation: int, widget_key: str, key: str, image
    ) -> None:
        if not self._alive() or generation != self._thumb_generation:
            return
        try:
            from PIL import ImageTk

            photo = ImageTk.PhotoImage(image)
        except Exception:
            self._thumb_failed.add(key)
            return
        if len(self._photo_cache) > 256:
            self._photo_cache.clear()
        self._photo_cache[key] = photo
        widget = self._thumb_widgets.get(widget_key)
        if widget is not None:
            try:
                widget.set_photo(photo)
            except Exception:
                pass

    def _native_toggle_key(self, key: str, variable) -> None:
        rowdata = self._native_rows.get(key)
        mod = rowdata.get("mod") if isinstance(rowdata, dict) else None
        if isinstance(mod, dict):
            self._native_toggle(mod, variable, key=key)

    def _native_toggle(
        self, mod: dict[str, object], variable, key: str | None = None
    ) -> None:
        if self._busy:
            try:
                variable.set(bool(mod.get("enabled")))
            except Exception:
                pass
            return
        desired = bool(variable.get())
        if desired == bool(mod.get("enabled")):
            return
        name = str(mod.get("name") or mod.get("folder_name") or "")
        mod_id = int(mod.get("id") or 0)
        if mod_id <= 0:
            try:
                variable.set(bool(mod.get("enabled")))
            except Exception:
                pass
            return
        self._pending_toggle = {
            "key": key or self._native_row_key(mod),
            "mod_id": mod_id,
            "desired": desired,
            "name": name,
            "previous": bool(mod.get("enabled")),
        }
        self._set_busy(True, f"正在{'启用' if desired else '停用'} {name} ...")
        self._thread(
            lambda: self._get_native_service().set_mod_states([mod_id], desired),
            self._native_toggle_done,
            self._action_failed,
        )

    def _native_toggle_done(self, result) -> None:
        pending = getattr(self, "_pending_toggle", None)
        self._pending_toggle = None
        self._set_busy(False)
        steps = []
        if isinstance(result, dict):
            steps = ((result.get("plan") or {}).get("steps")) or []
            if not steps:
                steps = (
                    ((result.get("changed") or {}).get("rows")) or []
                )
        if isinstance(pending, dict):
            rowdata = self._native_rows.get(str(pending.get("key") or ""))
            if isinstance(rowdata, dict):
                mod = rowdata.get("mod")
                if isinstance(mod, dict):
                    mod["enabled"] = bool(pending.get("desired"))
                    self._apply_native_row(rowdata, mod)
        try:
            self.banner.configure(
                text=f"已更新 {len(steps)} 个 Mod（Timbre 原生）",
                text_color=T.SUCCESS,
            )
        except Exception:
            pass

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
        self.banner.configure(text=text, text_color=T.SUCCESS)
        self.refresh()

    def _native_import(self) -> None:
        if self._busy:
            return
        self._set_busy(True, "正在通过 Timbre 原生导入/重描述 ...")

        def work():
            from ..core.overtone_hot import hot_sync_after_install

            service = self._get_native_service()
            before_ids: set[int] | None = set()
            try:
                for entry in service.mod_index() or []:
                    if isinstance(entry, dict):
                        try:
                            before_ids.add(int(entry.get("id") or 0))
                        except (TypeError, ValueError):
                            continue
            except Exception:
                # Without a trustworthy "before" snapshot we must not treat
                # every existing Mod as newly added and auto-enable it.
                before_ids = None
            legacy_upgraded: list[str] = []
            try:
                cfg = service.game_config() or {}
                legacy_root = str(cfg.get("mods_root") or "") or self._native_root
                if legacy_root:
                    legacy_upgraded = [
                        f"{path.name}({old}->98)"
                        for path, old in upgrade_legacy_descriptions(legacy_root)
                    ]
            except Exception as exc:  # noqa: BLE001
                startup_log.log(
                    f"mods: 升级旧格式描述失败: {exc}", "WARNING"
                )
            described = service.describe_library()
            scan = service.rescan()
            hot = None
            try:
                after = service.mod_index() or []
                new_targets: list[Path] = []
                for entry in after:
                    if before_ids is None:
                        break
                    if not isinstance(entry, dict) or not entry.get("path"):
                        continue
                    try:
                        mod_id = int(entry.get("id") or 0)
                    except (TypeError, ValueError):
                        continue
                    if mod_id in before_ids:
                        continue
                    new_targets.append(Path(str(entry["path"])))
                library_root = (
                    Path(self._native_root) if self._native_root else None
                )
                if library_root is None:
                    try:
                        cfg = service.game_config() or {}
                        root = str(cfg.get("mods_root") or "")
                        if root:
                            library_root = Path(root)
                    except Exception:
                        library_root = None
                if new_targets and library_root is not None:
                    hot = hot_sync_after_install(
                        service, library_root, new_targets
                    )
            except Exception as exc:
                hot = None
                return {
                    "describe": described,
                    "scan": scan,
                    "hot": {},
                    "hot_error": str(exc),
                    "legacy_upgraded": legacy_upgraded,
                }
            return {
                "describe": described,
                "scan": scan,
                "hot": hot.to_dict() if hot is not None else {},
                "hot_summary": hot.summary() if hot is not None else "",
                "legacy_upgraded": legacy_upgraded,
            }

        self._thread(work, self._native_import_done, self._action_failed)

    def _native_import_done(self, data) -> None:
        self._set_busy(False)
        described = (data or {}).get("describe") or {}
        written = described.get("written", 0)
        already = described.get("already", 0)
        refused = described.get("refused") or []
        text = f"Timbre 导入完成：新描述 {written} 个，已是最新 {already} 个"
        legacy_upgraded = (data or {}).get("legacy_upgraded") or []
        if legacy_upgraded:
            text += f"，旧格式描述已升级 {len(legacy_upgraded)} 个"
        if refused:
            text += f"，拒绝 {len(refused)} 个"
        hot_summary = str((data or {}).get("hot_summary") or "")
        hot_dict = (data or {}).get("hot") or {}
        if hot_summary:
            text += f"；{hot_summary}"
        if (data or {}).get("hot_error"):
            text += f"；Overtone 热同步失败：{(data or {}).get('hot_error')}"
        hot_failed = bool((data or {}).get("hot_error")) or bool(
            hot_dict.get("error") if isinstance(hot_dict, dict) else False
        )
        self.banner.configure(
            text=text,
            text_color=(
                T.WARNING if refused or hot_failed else T.SUCCESS
            ),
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
        if not ask_confirm(
            self,
            f"全部{verb}",
            f"将{verb} {len(pending)} 个 Mod（Timbre 原生 set_mod_states）。\n\n继续吗？",
            confirm_text=f"全部{verb}",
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
            self.empty_label = FlatLabel(
                self.list_frame,
                text=(
                    "没有找到 Overtone 的 Mod 库。\n"
                    "先用 Overtone 模式启动一次游戏，让 Overtone 生成 "
                    "overtone.profile.toml。"
                ),
                justify="left",
                text_color=T.WARNING,
                font=T.Fonts.body,
            )
            self.empty_label.grid(row=0, column=0, pady=24, padx=12)
            self.banner.configure(
                text="未找到 Overtone 库：先启动一次 Overtone 模式。",
                text_color=T.WARNING,
            )
            for button in self.buttons:
                button.configure(state="normal")
            return

        library, status = payload
        self._library = library
        self._start_mods_watcher()
        self.library_label.configure(text=str(library.root))
        self.profile_label.configure(
            text=str(library.profile)
            + ("" if status.get("profile_exists") else "（不存在）")
        )
        if status.get("error"):
            self.banner.configure(text=str(status["error"]), text_color=T.DANGER)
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
            FlatLabel(
                self.list_frame,
                text="库里还没有 Mod。把 Mod 放进 WWMI\\Mods 后点“刷新”。",
                text_color=T.TEXT_MUTED,
                font=T.Fonts.body,
            ).grid(row=0, column=0, pady=24)
            self.banner.configure(text=status_text(status), text_color=T.TEXT_MUTED)
            self._loaded = True
            return
        attach_cover_metadata(
            self._mods, getattr(self._library, "root", None)
        )
        self._thumb_generation += 1
        self._thumb_widgets.clear()
        for index, mod in enumerate(self._mods):
            self._add_row(index, mod)
        self._schedule_legacy_thumbs()
        self.banner.configure(
            text=status_text(status), text_color=T.TEXT_MUTED
        )
        self._loaded = True
        self._tag_atomic()

    def _add_row(self, index: int, mod: dict[str, object]) -> None:
        row = FlatFrame(
            self.list_frame, corner_radius=0, fg_color=T.WHITE,
            border_width=T.BORDER_W, border_color=T.BLACK,
        )
        row.grid(row=index, column=0, sticky="ew", padx=8, pady=5)
        row.grid_columnconfigure(2, weight=1)

        thumb = self._make_thumbnail(row, mod)
        thumb.grid(row=0, column=0, rowspan=2, padx=(12, 12), pady=10)

        variable = ctk.BooleanVar(value=bool(mod.get("enabled")))
        switch = FlatSwitch(
            row,
            variable=variable,
            command=lambda mod=mod, variable=variable: self._on_switch(
                mod, variable
            ),
        )
        switch.grid(row=0, column=3, rowspan=2, padx=(12, 8))
        FlatButton(
            row,
            text="删除",
            width=68,
            height=32,
            variant="secondary",
            atomic=False,
            command=lambda mod=mod: self._legacy_delete_mod(mod),
        ).grid(row=0, column=4, rowspan=2, padx=(0, 14))

        FlatLabel(
            row,
            text=str(mod.get("name") or mod.get("folder")),
            anchor="w",
            font=T.Fonts.button,
            text_color=T.TEXT,
        ).grid(row=0, column=1, sticky="ew", pady=(10, 0))

        state_text, state_color = mod_state(mod)
        FlatLabel(
            row,
            text=state_text,
            width=72,
            height=32,
            anchor="center",
            font=T.Fonts.small,
            text_color=state_color if state_color not in (T.TEXT_MUTED, T.BLACK) else T.BLACK,
        ).grid(
            row=0, column=2, rowspan=2, padx=(8, 12), pady=0, sticky="e"
        )

        detail = str(mod.get("relative") or "")
        if mod.get("author"):
            detail += f"  ·  {mod['author']}"
        FlatLabel(
            row,
            text=detail,
            anchor="w",
            font=T.Fonts.small,
            text_color=T.BLACK,
        ).grid(row=1, column=1, columnspan=1, sticky="ew", pady=(0, 10), padx=(0, 12))

    def _schedule_legacy_thumbs(self) -> None:
        mods = list(getattr(self, "_mods", []) or [])
        if not mods:
            return
        attach_cover_metadata(
            mods, getattr(self._library, "root", None)
        )
        self._start_thumb_loader(self._visible_thumb_items(mods))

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
        self.banner.configure(text=report.summary(), text_color=T.SUCCESS)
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
        color = T.SUCCESS if not report.errors else T.DANGER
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
        if not ask_confirm(
            self,
            f"全部{verb}",
            f"将{verb} {len(pending)} 个 Mod（同时改文件夹前缀与 Overtone profile）。\n\n继续吗？",
            confirm_text=f"全部{verb}",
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
            text_color=T.DANGER if failed else T.SUCCESS,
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
        if running and not ask_confirm(
            self,
            "重启 Timbre 导入",
            "Timbre 正在运行，但它只在启动时做 intake。\n\n"
            "现在关闭并重启 Timbre，把新装的 Mod 导入 Overtone 库吗？",
            confirm_text="重启并导入",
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
            text_color=T.DANGER if report.error else T.SUCCESS,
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

    # ---------------------------------------------------------- folder watch
    def _watch_root(self) -> Path | None:
        if self._native_mode:
            raw = str(getattr(self, "_native_root", "") or "")
            if not raw and not self._busy:
                hint = getattr(
                    getattr(self.app, "dual_mode", None),
                    "native_mods_root",
                    None,
                )
                if callable(hint):
                    try:
                        found = hint()
                    except Exception:
                        found = None
                    if found:
                        raw = str(found)
            if raw and Path(raw).is_dir():
                return Path(raw)
            return None
        library = self._library
        if library is not None and Path(library.root).is_dir():
            return Path(library.root)
        return None

    def _start_mods_watcher(self) -> None:
        try:
            self._mods_watcher.start()
        except Exception as exc:
            self._log.warning("启动 Mod 文件夹监视失败: %s", exc)

    def _external_mods_changed(self) -> None:
        # Watcher thread: never touch Tk here; queue a main-thread refresh.
        self._post(self._handle_external_mods_change)

    def _handle_external_mods_change(self) -> None:
        if not self._alive():
            return
        if time.monotonic() < getattr(self, "_watch_ignore_until", 0.0):
            return
        if self._busy:
            try:
                self.after(400, self._handle_external_mods_change)
            except Exception:
                pass
            return
        try:
            self.banner.configure(
                text="检测到 Mod 文件夹变化，正在同步列表 ...",
                text_color=T.TEXT_MUTED,
            )
        except Exception:
            pass
        self.refresh()

    def _on_destroy(self, event=None) -> None:
        if event is not None and getattr(event, "widget", None) is not self:
            return
        try:
            self._mods_watcher.stop()
        except Exception:
            pass

    # --------------------------------------------------------------- delete
    @staticmethod
    def _inside_root(path: Path, root: Path) -> bool:
        try:
            path.resolve().relative_to(root.resolve())
            return True
        except (OSError, ValueError):
            return False

    def _native_delete_key(self, key: str) -> None:
        rowdata = self._native_rows.get(key)
        mod = rowdata.get("mod") if isinstance(rowdata, dict) else None
        if isinstance(mod, dict):
            self._native_delete_mod(mod, key=key)

    def _native_delete_mod(
        self, mod: dict[str, object], key: str | None = None
    ) -> None:
        if self._busy:
            return
        raw_id = mod.get("id")
        if raw_id is None:
            self.banner.configure(
                text="这个 Mod 还没有 Timbre 索引 id，无法删除。",
                text_color=T.DANGER,
            )
            return
        try:
            mod_id = int(raw_id)
        except (TypeError, ValueError):
            self.banner.configure(text="Mod id 无效，无法删除。", text_color=T.DANGER)
            return
        name = str(
            mod.get("name") or mod.get("folder_name") or mod_id
        )
        if not ask_confirm(
            self,
            "删除 Mod",
            (
                f"将把「{name}」移到回收站，并从 Overtone / Timbre 库中移除。\n\n"
                "误删可以从 Windows 回收站恢复。继续吗？"
            ),
            confirm_text="移到回收站",
            cancel_text="取消",
            danger=True,
        ):
            return
        self._set_busy(True, f"正在把「{name}」移到回收站 ...")

        def work():
            from ..core import startup_log

            service = self._get_native_service()
            if service is None:
                raise AppError(
                    "E046",
                    "Overtone 原生后端未就绪",
                    hint="确认便携包包含 payload\\timbre\\timbre.exe",
                )
            removed = service.delete_mods([mod_id])
            startup_log.log(
                f"mod-delete: 已移到回收站 id={mod_id} name={name} removed={removed}"
            )
            return {
                "name": name,
                "removed": removed,
                "mod_id": mod_id,
                "key": key or self._native_row_key(mod),
            }

        self._thread(work, self._native_delete_done, self._action_failed)

    def _native_delete_done(self, data) -> None:
        self._set_busy(False)
        self._watch_ignore_until = time.monotonic() + 1.5
        name = ""
        key = ""
        if isinstance(data, dict):
            name = str(data.get("name") or "")
            key = str(data.get("key") or "")
        try:
            self.banner.configure(
                text=f"已将「{name}」移到回收站。" if name else "已移到回收站。",
                text_color=T.SUCCESS,
            )
        except Exception:
            pass
        if key:
            self._native_mods = [
                mod
                for mod in self._native_mods
                if self._native_row_key(mod) != key
            ]
            rowdata = self._native_rows.pop(key, None)
            if isinstance(rowdata, dict):
                try:
                    rowdata["row"].destroy()
                except Exception:
                    pass
                try:
                    old_mod = rowdata.get("mod")
                    if isinstance(old_mod, dict):
                        self._thumb_widgets.pop(
                            self._thumb_widget_key(old_mod), None
                        )
                except Exception:
                    pass
            if isinstance(self._native_data, dict):
                self._native_data["mods"] = list(self._native_mods)
            try:
                self.profile_label.configure(
                    text=f"Timbre 原生后端 · {len(self._native_mods)} 个 Mod"
                )
            except Exception:
                pass
            self._render_native_list()
        else:
            self.refresh()

    def _legacy_delete_mod(self, mod: dict[str, object]) -> None:
        if self._busy or self._library is None:
            return
        relative = str(mod.get("relative") or "")
        if not relative:
            return
        root = Path(self._library.root)
        target = root / relative
        if not self._inside_root(target, root):
            self.banner.configure(
                text="Mod 路径不在 Mod 库内，已取消删除。", text_color=T.DANGER
            )
            return
        name = str(mod.get("name") or mod.get("folder") or target.name)
        if not ask_confirm(
            self,
            "删除 Mod",
            f"将把「{name}」移到回收站，并从 Overtone 库中移除。\n\n继续吗？",
            confirm_text="移到回收站",
            cancel_text="取消",
            danger=True,
        ):
            return
        self._set_busy(True, f"正在把「{name}」移到回收站 ...")

        def work():
            from ..core.recycle import send_to_recycle_bin

            if not send_to_recycle_bin(target):
                raise AppError(
                    "E046",
                    f"移到回收站失败：{name}",
                    hint="确认文件夹没有被其他程序占用后重试",
                )
            try:
                self._library.sync_from_prefix()
            except Exception:
                pass
            return name

        self._thread(work, self._legacy_delete_done, self._action_failed)

    def _legacy_delete_done(self, name) -> None:
        self._set_busy(False)
        self._watch_ignore_until = time.monotonic() + 1.5
        try:
            self.banner.configure(
                text=f"已将「{name}」移到回收站。", text_color=T.SUCCESS
            )
        except Exception:
            pass
        self.refresh()

    def _failed(self, exc: Exception) -> None:
        if not self._alive():
            self._log.error("Mod 操作失败（窗口已关闭）: %s", exc)
            return
        self._set_busy(False)
        self._log.error("Mod 操作失败: %s", exc)
        try:
            self.banner.configure(text=str(exc), text_color=T.DANGER)
        except Exception:
            return
        try:
            for child in self.list_frame.winfo_children():
                child.destroy()
            self._native_rows.clear()
            self._thumb_widgets.clear()
            self.empty_label = FlatLabel(
                self.list_frame,
                text=f"无法读取 Mod 列表：{exc}",
                font=T.Fonts.body,
                text_color=T.PINK,
            )
            self.empty_label.grid(row=0, column=0, padx=16, pady=24, sticky="w")
        except Exception:
            pass
        checker = getattr(self, "_is_active_page", None)
        if callable(checker) and not checker():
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


# Backwards-compatible name: the page used to be a Toplevel window.
ModsWindow = ModsPage


def mod_state(mod: dict[str, object]) -> tuple[str, object]:
    enabled = bool(mod.get("enabled"))
    converted = bool(mod.get("converted"))
    readable = mod.get("readable")
    in_profile = bool(mod.get("in_profile"))
    if converted and readable is False:
        # an old format (43/63/66/82) or a newer than 97: the deployed host refuses it, so
        # it cannot be drawn even though a description file exists.
        return ("描述格式不兼容（需 Timbre 重描述）", T.DANGER)
    if not converted:
        return ("未入库（需 Timbre 导入）", T.WARNING)
    if enabled and in_profile:
        return ("Overtone 已激活", T.SUCCESS)
    if enabled and not in_profile:
        return ("待同步（点“从文件夹同步”）", T.WARNING)
    if not enabled and in_profile:
        # Selected in Overtone's Home while the folder stays DISABLED_.
        # That is a real selection (Overtone draws by the profile), not an
        # error; the launcher keeps it until the folder is renamed.
        return ("Overtone 已启用（文件夹停用）", T.WARNING)
    return ("Overtone 未激活", T.TEXT_MUTED)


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
