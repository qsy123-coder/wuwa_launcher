"""F7 key menu for Overtone mode.

JASM's F7 menu is a 3DMigoto shader menu and cannot be drawn by Overtone.  The
converted mod still carries each switch as ``[option.<name>] key = ...``, so the
same interaction is offered as a small always-on-top window: F7 opens it, each
row sends the option's original key to the game, and Overtone applies it on its
next frame.
"""

from __future__ import annotations

import ctypes
import queue
import threading
from tkinter import messagebox
from typing import TYPE_CHECKING, Callable

import customtkinter as ctk
import psutil

from ..core.diagnostics import get_logger, log_error
from ..core.errors import AppError
from ..core.overtone_mods import OvertoneModLibrary
from ..core.overtone_options import (
    GlobalHotkey,
    active_mod_options,
    option_label,
    parse_key,
    send_key_chord,
)
from ..core.win32 import is_admin, relaunch_self_as_admin
from .widgets import show_error

if TYPE_CHECKING:
    from ..app import Application

VK_F7 = 0x76
_HOTKEY_ID = 1


def _top_hwnd(widget) -> int:
    """Tk's window handle for the real top-level (not the Tk child)."""
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.GetParent.argtypes = [ctypes.c_void_p]
        user32.GetParent.restype = ctypes.c_void_p
        hwnd = int(widget.winfo_id())
        parent = int(user32.GetParent(hwnd) or 0)
        while parent:
            hwnd = parent
            parent = int(user32.GetParent(hwnd) or 0)
        return hwnd
    except Exception:
        return 0


class KeyMenuWindow(ctk.CTkToplevel):
    def __init__(self, master, app: "Application") -> None:
        super().__init__(master)
        self.app = app
        self._log = get_logger()
        self._events: queue.Queue[str] = queue.Queue()
        self._hotkey: GlobalHotkey | None = None
        self._busy = False
        self._mods: list[dict[str, object]] = []
        self._drag: tuple[int, int] | None = None

        self.withdraw()
        self.overrideredirect(True)
        self.attributes("-topmost", True)
        self.configure(fg_color="#0b1118")
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(3, weight=1)
        self._build()
        self.bind("<Escape>", lambda _event: self.hide())

    # ------------------------------------------------------------------ ui
    def _build(self) -> None:
        header = ctk.CTkFrame(self, corner_radius=0, fg_color="#101a26")
        header.grid(row=0, column=0, sticky="ew")
        header.grid_columnconfigure(1, weight=1)
        header.bind("<ButtonPress-1>", self._start_drag)
        header.bind("<B1-Motion>", self._drag_move)

        ctk.CTkLabel(
            header,
            text="F7  按键菜单",
            font=ctk.CTkFont(size=15, weight="bold"),
            anchor="w",
        ).grid(row=0, column=0, padx=(14, 8), pady=10, sticky="w")
        self.subtitle = ctk.CTkLabel(
            header,
            text="Overtone · 点击一行发送原按键",
            font=ctk.CTkFont(size=11),
            text_color="#8aa0b4",
            anchor="w",
        )
        self.subtitle.grid(row=0, column=1, sticky="w")
        ctk.CTkButton(
            header,
            text="×",
            width=28,
            height=24,
            fg_color="transparent",
            hover_color="#243244",
            command=self.hide,
        ).grid(row=0, column=2, padx=(4, 8), pady=6)

        self.status = ctk.CTkLabel(
            self,
            text="按 F7 收起",
            font=ctk.CTkFont(size=11),
            text_color="#8aa0b4",
            anchor="w",
            wraplength=400,
        )
        self.status.grid(row=1, column=0, padx=14, pady=(4, 2), sticky="ew")

        self.native_button = ctk.CTkButton(
            self,
            text="打开 Overtone 原生覆盖层（Home → Wardrobe → Show its controls）",
            height=30,
            fg_color="#1f3b2f",
            hover_color="#2a5140",
            command=self._open_native_overlay,
        )
        self.native_button.grid(
            row=2, column=0, padx=12, pady=(2, 4), sticky="ew"
        )

        self.list_frame = ctk.CTkScrollableFrame(
            self, fg_color="#0e1620", corner_radius=8
        )
        self.list_frame.grid(row=3, column=0, padx=8, pady=(2, 4), sticky="nsew")
        self.list_frame.grid_columnconfigure(0, weight=1)

        footer = ctk.CTkFrame(self, fg_color="transparent")
        footer.grid(row=4, column=0, padx=10, pady=(0, 6), sticky="ew")
        footer.grid_columnconfigure(0, weight=1)
        self.hotkey_hint = ctk.CTkLabel(
            footer,
            text="",
            font=ctk.CTkFont(size=10),
            text_color="#6b7f92",
            anchor="w",
            justify="left",
            wraplength=420,
        )
        self.hotkey_hint.grid(row=0, column=0, sticky="ew", padx=2, pady=(0, 2))
        self.admin_button = ctk.CTkButton(
            footer,
            text="以管理员重启（才能发送按键）",
            height=28,
            fg_color="#7f1d1d",
            hover_color="#991b1b",
            command=self._restart_admin,
        )
        if not is_admin():
            self.admin_button.grid(row=1, column=0, sticky="ew", padx=2, pady=2)
        ctk.CTkLabel(
            footer,
            text="按键由 Overtone 自己处理。启动器会把 Overtone 的 Close-up fade 改到 Shift+F7；当前这一局若仍占着 F7，到 Overtone 覆盖层 Settings → Keys 改一下或重进游戏。",
            font=ctk.CTkFont(size=10),
            text_color="#6b7f92",
            anchor="w",
            justify="left",
            wraplength=420,
        ).grid(row=2, column=0, sticky="ew", padx=2, pady=(2, 0))

    # ------------------------------------------------------------------ hotkey
    def start_hotkey(self) -> None:
        if self._hotkey is not None:
            return
        hotkey = GlobalHotkey(
            VK_F7, lambda: self._events.put("toggle"), name="wuwa-f7-menu"
        )
        hotkey.start()
        self._hotkey = hotkey
        self.after(80, self._poll_events)
        self.after(300, self._update_hotkey_hint)

    def _update_hotkey_hint(self) -> None:
        hotkey = self._hotkey
        if hotkey is None:
            self.hotkey_hint.configure(text="")
            return
        if hotkey.error:
            self.hotkey_hint.configure(
                text=(
                    "F7 已被其它程序占用（JASM 浮窗或 Overtone），改用轮询；"
                    "关闭 JASM 浮窗（Ctrl+Alt+J）即可释放 F7。"
                ),
                text_color="#fbbf24",
            )
        else:
            self.hotkey_hint.configure(text="F7 已注册", text_color="#4ade80")

    def stop_hotkey(self) -> None:
        if self._hotkey is not None:
            try:
                self._hotkey.stop()
            except Exception:
                pass
            self._hotkey = None
        self.hide()

    def _poll_events(self) -> None:
        try:
            while True:
                self._events.get_nowait()
                if self._foreground_allows_toggle():
                    self.toggle()
        except queue.Empty:
            pass
        if self._hotkey is not None:
            self.after(80, self._poll_events)

    def _foreground_allows_toggle(self) -> bool:
        """Ignore F7 typed in other apps.

        Overtone may already own F7 (RegisterHotKey reports it), so the hotkey
        falls back to polling; polling is global and needs a foreground gate.
        """
        try:
            from ..core.overtone_options import find_game_windows

            user32 = ctypes.WinDLL("user32", use_last_error=True)
            user32.GetForegroundWindow.restype = ctypes.c_void_p
            foreground = int(user32.GetForegroundWindow() or 0)
            if not foreground:
                return True
            ours = {_top_hwnd(self)}
            if self.master is not None:
                ours.add(_top_hwnd(self.master))
            if foreground in ours:
                return True
            if foreground in set(find_game_windows()):
                return True
            pid = ctypes.c_ulong()
            user32.GetWindowThreadProcessId.argtypes = [
                ctypes.c_void_p,
                ctypes.POINTER(ctypes.c_ulong),
            ]
            user32.GetWindowThreadProcessId(
                ctypes.c_void_p(foreground), ctypes.byref(pid)
            )
            name = psutil.Process(pid.value).name().lower()
            # JASM's floating window owns F7 while shown; pressing it there
            # should still open this menu (and hiding JASM frees the hotkey).
            return name.startswith("jasm")
        except Exception:
            return True

    # ------------------------------------------------------------------ visibility
    def toggle(self) -> None:
        if self.winfo_viewable():
            self.hide()
        else:
            self.show()

    def show(self) -> None:
        height = min(620, max(360, self.winfo_screenheight() - 200))
        self.geometry(f"460x{height}+60+{max(50, (self.winfo_screenheight() - height) // 2 - 40)}")
        self.deiconify()
        self.lift()
        self.attributes("-topmost", True)
        try:
            self.focus_force()
        except Exception:
            pass
        self.refresh()

    def hide(self) -> None:
        try:
            self.withdraw()
        except Exception:
            pass

    # ------------------------------------------------------------------ drag
    def _start_drag(self, event) -> None:
        self._drag = (event.x_root - self.winfo_x(), event.y_root - self.winfo_y())

    def _drag_move(self, event) -> None:
        if self._drag is None:
            return
        x, y = self._drag
        self.geometry(f"+{event.x_root - x}+{event.y_root - y}")

    # ------------------------------------------------------------------ data
    def _thread(self, fn: Callable, done: Callable, error: Callable) -> None:
        def worker() -> None:
            try:
                result = fn()
            except BaseException as exc:
                log_error("F7 菜单后台任务失败", exc)
                self._post(lambda exc=exc: error(exc))
            else:
                self._post(lambda result=result: done(result))

        threading.Thread(target=worker, daemon=True).start()

    def _post(self, callback: Callable) -> None:
        try:
            self.after(0, callback)
        except Exception:
            pass

    def refresh(self) -> None:
        if self._busy:
            return
        self._busy = True
        self.status.configure(text="正在读取当前激活的 Mod ...")
        self._thread(self._load, self._render, self._failed)

    def _load(self):
        library = OvertoneModLibrary.discover(
            self.app.config, wwmi_dir=self.app.config.wwmi_dir or None
        )
        if library is None:
            return {"error": "未找到 Overtone 库。先用 Overtone 模式启动一次游戏。"}
        if not library.has_profile():
            return {"error": f"没有 overtone.profile.toml：{library.profile}"}
        mods = active_mod_options(library)
        return {
            "library": str(library.root),
            "mods": [item.to_dict() for item in mods],
        }

    def _render(self, payload) -> None:
        self._busy = False
        for child in self.list_frame.winfo_children():
            child.destroy()
        if not isinstance(payload, dict):
            self.status.configure(text="没有读到数据")
            return
        if payload.get("error"):
            ctk.CTkLabel(
                self.list_frame,
                text=str(payload["error"]),
                text_color="#fbbf24",
                justify="left",
                wraplength=400,
            ).grid(row=0, column=0, padx=8, pady=20, sticky="w")
            self.status.configure(text="先进入 Overtone 模式并加载 Mod")
            return

        self._mods = list(payload.get("mods") or [])
        if not self._mods:
            ctk.CTkLabel(
                self.list_frame,
                text="当前 profile 没有激活的 Mod。\n先用启动器或 JASM 启用一个 Mod。",
                text_color="#fbbf24",
                justify="left",
            ).grid(row=0, column=0, padx=8, pady=20, sticky="w")
            self.status.configure(text="没有激活的 Mod")
            return

        row = 0
        for mod in self._mods:
            title = str(mod.get("mod", {}).get("name") or mod.get("mod", {}).get("folder"))
            object_name = str(mod.get("mod", {}).get("object") or "")
            heading = title if not object_name else f"{title}   ·   {object_name}"
            ctk.CTkLabel(
                self.list_frame,
                text=heading,
                font=ctk.CTkFont(size=12, weight="bold"),
                anchor="w",
                text_color="#cfe3f5",
                wraplength=400,
                justify="left",
            ).grid(row=row, column=0, padx=8, pady=(10, 2), sticky="ew")
            row += 1

            options = mod.get("options") or []
            if not options:
                ctk.CTkLabel(
                    self.list_frame,
                    text="没有 [option] 开关",
                    font=ctk.CTkFont(size=11),
                    text_color="#6b7f92",
                    anchor="w",
                ).grid(row=row, column=0, padx=18, pady=2, sticky="w")
                row += 1
                continue

            for option in options:
                if option.get("has_key"):
                    label = str(option.get("label") or option.get("name"))
                    key = str(option.get("key") or "")
                    mode = str(option.get("mode") or "")
                    text = f"{label}     [{key}]     {mode}"
                    button = ctk.CTkButton(
                        self.list_frame,
                        text=text,
                        anchor="w",
                        height=30,
                        corner_radius=6,
                        fg_color="#152435",
                        hover_color="#1f3348",
                        font=ctk.CTkFont(size=12),
                        command=lambda option=option: self._send(option),
                    )
                    button.grid(row=row, column=0, padx=14, pady=2, sticky="ew")
                else:
                    label = str(option.get("label") or option.get("name"))
                    ctk.CTkLabel(
                        self.list_frame,
                        text=f"{label}     ·     无按键（Overtone 未绑定）",
                        anchor="w",
                        font=ctk.CTkFont(size=11),
                        text_color="#5b6c7d",
                    ).grid(row=row, column=0, padx=18, pady=2, sticky="w")
                row += 1

        total = sum(len(mod.get("options") or []) for mod in self._mods)
        active = sum(
            1
            for mod in self._mods
            for option in (mod.get("options") or [])
            if option.get("has_key")
        )
        self.status.configure(
            text=f"{len(self._mods)} 个激活 Mod · {active}/{total} 个选项可按键切换"
        )

    # ------------------------------------------------------------------ actions
    def _send(self, option: dict[str, object]) -> None:
        if self._busy:
            return
        if not is_admin():
            if messagebox.askyesno(
                "需要管理员权限",
                "F7 菜单发送按键需要管理员权限（游戏以管理员启动）。\n\n"
                "是否以管理员重启启动器？",
                parent=self,
            ):
                self._restart_admin()
            return
        chord = parse_key(str(option.get("key") or ""))
        if not chord.ok:
            self.status.configure(text=f"{option.get('label')}：{chord.error}")
            return
        overlay = _top_hwnd(self)
        self._busy = True
        self.status.configure(
            text=f"发送 {chord.text}（{option.get('label')}）..."
        )
        self._thread(
            lambda: send_key_chord(chord, overlay_hwnd=overlay),
            self._sent,
            self._failed,
        )

    def _sent(self, result) -> None:
        self._busy = False
        self.status.configure(
            text=f"已发送 {result.get('key')}；Overtone 下一帧应用。"
        )

    def _open_native_overlay(self) -> None:
        """Send Overtone's Home key so its in-engine overlay opens natively."""
        if not is_admin():
            if messagebox.askyesno(
                "需要管理员权限",
                "发送 Home 打开 Overtone 覆盖层需要管理员权限。\n\n"
                "是否以管理员重启启动器？",
                parent=self,
            ):
                self._restart_admin()
            return
        chord = parse_key("Home")
        self._busy = True
        self.status.configure(text="发送 Home，打开 Overtone 原生覆盖层 ...")
        self._thread(
            lambda: send_key_chord(chord),
            self._native_sent,
            self._failed,
        )

    def _native_sent(self, result) -> None:
        self._busy = False
        self.status.configure(
            text="已打开 Overtone 覆盖层：Wardrobe（Ctrl+1）选中 Mod，按 → 展开 Show its controls。"
        )
        # Get out of the way of the native overlay and its mouse input.
        self.after(400, self.hide)

    def _restart_admin(self) -> None:
        import json
        import time

        from ..core import startup_log

        # Release the single-instance mutex before the elevated child starts;
        # otherwise the child sees this window still alive and exits.
        mutex = getattr(self.app, "app_mutex", None)
        if mutex is not None:
            try:
                mutex.close()
            except Exception:
                pass
        marker = None
        try:
            directory = startup_log.log_dir()
            marker = directory / "last-run.json" if directory else None
        except Exception:
            marker = None
        result = relaunch_self_as_admin(["--gui"])
        if result <= 32:
            show_error(
                self,
                AppError(
                    "E023",
                    "以管理员重启失败",
                    hint="关闭启动器后右键“以管理员身份运行”，或对 start.bat 提权",
                    detail=f"ShellExecuteW={result}",
                ),
            )
            return

        # Do not destroy this window until the elevated child actually wrote a
        # startup marker; an ignored UAC prompt must not leave the user with no
        # launcher at all.
        started = False
        if marker is not None:
            deadline = time.time() + 10.0
            while time.time() < deadline:
                try:
                    data = json.loads(marker.read_text(encoding="utf-8"))
                    if data.get("session") != startup_log.SESSION:
                        started = True
                        break
                except (OSError, ValueError):
                    pass
                time.sleep(0.4)
        if not started:
            self.status.configure(
                text="UAC 未确认：提升权限的启动器没有启动；本窗口继续以标准权限运行。",
                text_color="#fbbf24",
            )
            # The mutex was released; reacquire it so a late child cannot start
            # a second instance beside this one.
            try:
                from ..core.win32 import SingleInstance

                self.app.app_mutex = SingleInstance("WuWaDX12Launcher.SingleInstance")
            except Exception:
                pass
            return
        try:
            self.stop_hotkey()
        except Exception:
            pass
        try:
            self.master.destroy()
        except Exception:
            pass

    def _failed(self, exc: Exception) -> None:
        self._busy = False
        self._log.error("F7 菜单操作失败: %s", exc)
        if isinstance(exc, AppError):
            self.status.configure(text=str(exc), text_color="#f87171")
            show_error(self, exc)
        else:
            self.status.configure(text=f"失败：{exc}", text_color="#f87171")
            show_error(
                self,
                AppError("E046", f"F7 菜单操作失败：{exc}", hint="查看日志后重试"),
            )
