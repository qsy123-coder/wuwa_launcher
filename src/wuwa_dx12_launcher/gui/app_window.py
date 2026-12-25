"""Single-window SPA shell: flat Swiss black/white sidebar + page stack."""

from __future__ import annotations

import ctypes
import sys
import tkinter as tk
from typing import TYPE_CHECKING, Callable

import customtkinter as ctk

from .. import APP_NAME, __version__
from ..core.diagnostics import get_logger
from . import theme as T
from .widgets import FlatButton, InlineBanner, show_error



if TYPE_CHECKING:
    from ..app import Application

class _WINDOWPOS(ctypes.Structure):
    _fields_ = [
        ("hwnd", ctypes.c_void_p),
        ("hwndInsertAfter", ctypes.c_void_p),
        ("x", ctypes.c_int),
        ("y", ctypes.c_int),
        ("cx", ctypes.c_int),
        ("cy", ctypes.c_int),
        ("flags", ctypes.c_uint),
    ]


_WNDPROC = ctypes.WINFUNCTYPE(
    ctypes.c_ssize_t, ctypes.c_void_p, ctypes.c_uint,
    ctypes.c_size_t, ctypes.c_ssize_t,
)
def _window_insert_after(hwnd: int) -> int:
    """Keep topmost windows topmost when raising them above siblings."""
    try:
        u = ctypes.windll.user32
        u.GetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int]
        u.GetWindowLongPtrW.restype = ctypes.c_ssize_t
        ex = int(u.GetWindowLongPtrW(ctypes.c_void_p(hwnd), -20))
        return -1 if ex & 8 else 0
    except Exception:
        return 0


_WM_WINDOWPOSCHANGING = 0x0046
_WM_WINDOWPOSCHANGED = 0x0047
_WM_ENTERSIZEMOVE = 0x0231
_WM_EXITSIZEMOVE = 0x0232
_SWP_HIDEWINDOW = 0x0080
_SWP_NOSIZE = 0x0001
_SWP_NOMOVE = 0x0002
_SWP_NOZORDER = 0x0004
_SWP_NOACTIVATE = 0x0010


NAV_ITEMS = (
    ("launch", "启动", "▶"),
    ("mods", "Mod 管理", "▦"),
    ("settings", "设置", "⚙"),
    ("backup", "备份与回退", "▣"),
)


class Sidebar(ctk.CTkFrame):
    def __init__(
        self,
        master,
        items: tuple[tuple[str, str, str], ...],
        on_select: Callable[[str], None],
    ) -> None:
        super().__init__(
            master,
            width=T.SIDEBAR_W,
            corner_radius=0,
            fg_color=T.BLACK,
            border_width=0,
        )
        self.grid_propagate(False)
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(3, weight=1)
        self._buttons: dict[str, FlatButton] = {}

        brand = ctk.CTkFrame(self, fg_color="transparent")
        brand.grid(row=0, column=0, sticky="ew", padx=16, pady=(24, 28))
        mark = ctk.CTkLabel(
            brand,
            text="≈",
            width=40,
            height=40,
            font=ctk.CTkFont(size=22, weight="bold"),
            fg_color=T.WHITE,
            text_color=T.BLACK,
            corner_radius=0,
        )
        mark.grid(row=0, column=0, rowspan=2, padx=(0, 12))
        ctk.CTkLabel(
            brand,
            text="WUTHERING",
            anchor="w",
            font=T.Fonts.label,
            text_color=T.WHITE,
        ).grid(row=0, column=1, sticky="w")
        ctk.CTkLabel(
            brand,
            text=f"启动器 · v{__version__}",
            anchor="w",
            font=T.Fonts.small,
            text_color=T.WHITE,
        ).grid(row=1, column=1, sticky="w")

        ctk.CTkLabel(
            self,
            text="导航",
            anchor="w",
            font=T.Fonts.label,
            text_color=T.WHITE,
        ).grid(row=1, column=0, sticky="new", padx=24, pady=(0, 4))

        nav = ctk.CTkFrame(self, fg_color="transparent")
        nav.grid(row=2, column=0, sticky="new", padx=16, pady=(0, 0))
        nav.grid_columnconfigure(0, weight=1)
        for row, (key, label, glyph) in enumerate(items):
            button = FlatButton(
                nav,
                text=f"{glyph}   {label}",
                variant="nav",
                anchor="w",
                height=42,
                font=T.Fonts.button,
                command=lambda k=key: on_select(k),
            )
            button.grid(row=row, column=0, sticky="ew", pady=(0, 4))
            self._buttons[key] = button

        foot = ctk.CTkFrame(self, fg_color="transparent")
        foot.grid(row=4, column=0, sticky="sew", padx=16, pady=(16, 20))
        foot.grid_columnconfigure(1, weight=1)
        ctk.CTkFrame(foot, height=2, fg_color=T.WHITE).grid(
            row=0, column=0, columnspan=2, sticky="ew", pady=(0, 16)
        )
        self._status_dot = ctk.CTkLabel(
            foot, text="■", width=14, font=T.Fonts.small, text_color=T.MINT
        )
        self._status_dot.grid(row=1, column=0, sticky="w", padx=(8, 6))
        self._status_text = ctk.CTkLabel(
            foot,
            text="环境检测中",
            anchor="w",
            font=T.Fonts.label,
            text_color=T.WHITE,
        )
        self._status_text.grid(row=1, column=1, sticky="w")
        ctk.CTkLabel(
            foot,
            text="拖入 zip / exe / 文件夹\n即可安装 Mod",
            anchor="w",
            justify="left",
            font=T.Fonts.small,
            text_color=T.WHITE,
        ).grid(row=2, column=0, columnspan=2, sticky="w", padx=8, pady=(8, 0))

    def set_active(self, key: str) -> None:
        for name, button in self._buttons.items():
            button.set_selected(name == key)

    def set_status(self, text: str, tone: str = "info") -> None:
        color = {"success": T.MINT, "warning": T.OCHRE, "error": T.PINK}.get(tone, T.WHITE)
        try:
            self._status_dot.configure(text_color=color)
            self._status_text.configure(text=text)
        except Exception:
            pass


PAGE_TITLES = {
    "launch": "启动",
    "mods": "Mod 管理",
    "settings": "设置",
    "backup": "备份与回退",
}


class PageSurface:
    """One complete app surface (sidebar + topbar + page) in an owned top-level."""

    def __init__(self, window: "AppWindow", key: str, factory) -> None:
        self.window = window
        self.key = key
        self.top = tk.Toplevel(window, bg=T.WHITE)
        self.top.withdraw()
        self.top.title("")
        self.top.overrideredirect(True)
        self.top.configure(bg=T.WHITE)
        if not getattr(window, "_revealed", False):
            try:
                self.top.attributes("-alpha", 0.0)
            except Exception:
                pass
        try:
            window._adopt_top(self.top)
            window._register_satellite(self.top, 3)
        except Exception:
            pass

        root = ctk.CTkFrame(self.top, fg_color=T.WHITE)
        root.pack(fill="both", expand=True)
        root.grid_columnconfigure(0, weight=0)
        root.grid_columnconfigure(1, weight=1)
        root.grid_rowconfigure(3, weight=1)

        self.sidebar = Sidebar(root, NAV_ITEMS, on_select=window.navigate)
        self.sidebar.grid(row=0, column=0, rowspan=4, sticky="nsw")
        self.sidebar.set_active(key)
        state = getattr(window, "_env_state", ("环境检测中", "info"))
        self.sidebar.set_status(state[0], state[1])

        topbar = ctk.CTkFrame(root, height=T.TOPBAR_H, fg_color=T.WHITE)
        topbar.grid(row=0, column=1, sticky="ew", padx=T.PAD_PAGE, pady=(0, 0))
        topbar.grid_columnconfigure(0, weight=1)
        topbar.grid_propagate(False)
        ctk.CTkLabel(
            topbar,
            text=f"鸣潮启动器  /  {PAGE_TITLES.get(key, key)}",
            anchor="w",
            font=T.Fonts.body,
            text_color=T.BLACK,
        ).grid(row=0, column=0, sticky="w")

        self.env_chip = ctk.CTkLabel(
            topbar,
            text=state[0],
            font=T.Fonts.label,
            fg_color=T.BLACK if state[1] == "info" else (
                T.MINT if state[1] == "success" else (
                    T.OCHRE if state[1] == "warning" else T.PINK
                )
            ),
            text_color=T.WHITE,
            corner_radius=0,
            height=30,
            width=88,
        )
        self.env_chip.grid(row=0, column=1, padx=(8, 0))

        self.update_button = FlatButton(
            topbar,
            text="更新",
            width=104,
            height=34,
            variant="primary",
            command=lambda: None,
        )
        self.update_button.grid(row=0, column=2, padx=(8, 0))
        self.update_button.grid_remove()
        FlatButton(
            topbar,
            text="↻",
            width=40,
            height=34,
            variant="secondary",
            command=window.refresh,
        ).grid(row=0, column=3, padx=(8, 0))

        ctk.CTkFrame(root, height=T.BORDER_W, fg_color=T.BLACK).grid(
            row=1, column=1, sticky="ew"
        )

        self.content = ctk.CTkFrame(root, fg_color=T.WHITE)
        self.content.grid(
            row=3, column=1, sticky="nsew", padx=T.PAD_PAGE, pady=(16, 16)
        )
        self.content.grid_rowconfigure(0, weight=1)
        self.content.grid_columnconfigure(0, weight=1)
        self.page = factory(self.content)
        self.page.grid(row=0, column=0, sticky="nsew")


class PageStack:
    """Manages one owned full-window surface per page."""

    def __init__(self, window: "AppWindow") -> None:
        self._window = window
        self._pages: dict[str, ctk.CTkFrame] = {}
        self._surfaces: dict[str, PageSurface] = {}
        self._shown_key = ""
        self._activated = False
        self._sync_job = None

    @staticmethod
    def _hwnd(widget) -> int:
        if sys.platform != "win32":
            return 0
        try:
            u = ctypes.windll.user32
            u.GetAncestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
            u.GetAncestor.restype = ctypes.c_void_p
            root = int(u.GetAncestor(int(widget.winfo_id()), 2) or 0)
            if root:
                return root
        except Exception:
            pass
        try:
            value = widget.tk.call("wm", "frame", widget._w)
            return int(value, 0) if isinstance(value, str) else int(value)
        except Exception:
            try:
                return int(widget.winfo_id())
            except Exception:
                return 0

    def _sync_geometry(self) -> None:
        self._sync_job = None
        try:
            w = self._window.winfo_width()
            h = self._window.winfo_height()
            if w <= 50 or h <= 50:
                return
            x = self._window.winfo_rootx()
            y = self._window.winfo_rooty()
            if sys.platform == "win32":
                u = ctypes.windll.user32
                u.SetWindowPos.argtypes = [
                    ctypes.c_void_p, ctypes.c_void_p,
                    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                    ctypes.c_uint,
                ]
                flags = 0x0004 | 0x0010  # SWP_NOZORDER | SWP_NOACTIVATE
                for surface in self._surfaces.values():
                    hwnd = self._hwnd(surface.top)
                    if hwnd:
                        u.SetWindowPos(hwnd, 0, x, y, w, h, flags)
            else:
                for surface in self._surfaces.values():
                    surface.top.geometry(f"{w}x{h}+{x}+{y}")
            self._window._refresh_satellites()
        except Exception:
            pass

    def _schedule_sync(self) -> None:
        try:
            if self._sync_job:
                self._window.after_cancel(self._sync_job)
        except Exception:
            pass
        try:
            self._sync_job = self._window.after(10, self._sync_geometry)
        except Exception:
            self._sync_geometry()

    def _raise_top(self, key: str) -> None:
        surface = self._surfaces.get(key)
        if surface is None:
            return
        if sys.platform == "win32":
            try:
                hwnd = self._hwnd(surface.top)
                if hwnd:
                    u = ctypes.windll.user32
                    u.SetWindowPos.argtypes = [
                        ctypes.c_void_p, ctypes.c_void_p,
                        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                        ctypes.c_uint,
                    ]
                    u.SetWindowPos(
                        hwnd, _window_insert_after(hwnd), 0, 0, 0, 0,
                        0x0001 | 0x0002 | 0x0010,  # NOSIZE|NOMOVE|NOACTIVATE
                    )
            except Exception:
                pass
        else:
            try:
                surface.top.lift()
            except Exception:
                pass

    def get(self, key: str):
        return self._pages.get(key)

    def current_surface(self):
        return self._surfaces.get(self._shown_key)

    def warm(self, key: str, under: bool = False):
        if key in self._pages:
            return self._pages[key]
        surface = PageSurface(
            self._window, key, lambda master, k=key: self._create_page(k, master)
        )
        self._pages[key] = surface.page
        self._surfaces[key] = surface
        try:
            from ..core.drop_target import enable_drop

            enable_drop(surface.top, self._window._on_drop_paths)
        except Exception:
            pass
        return surface.page

    def _create_page(self, key: str, master):
        if key == "launch":
            from .launch_page import LaunchPage

            return LaunchPage(master, self._window)
        if key == "mods":
            from .mods_window import ModsPage

            return ModsPage(master, self._window)
        if key == "settings":
            from .settings_page import SettingsPage

            return SettingsPage(master, self._window)
        if key == "backup":
            from .backup_page import BackupPage

            return BackupPage(master, self._window)
        raise KeyError(key)

    def activate(self, initial_key: str = "launch") -> None:
        if self._activated:
            self._raise_top(initial_key)
            return
        try:
            w = self._window.winfo_width()
            h = self._window.winfo_height()
            if w <= 50 or h <= 50:
                self._window.after(20, lambda: self.activate(initial_key))
                return
            x = self._window.winfo_rootx()
            y = self._window.winfo_rooty()
            for key in ("launch", "mods", "settings", "backup"):
                surface = self._surfaces.get(key)
                if surface is None:
                    continue
                surface.top.geometry(f"{w}x{h}+{x}+{y}")
                surface.top.deiconify()
                try:
                    self._window._adopt_top(surface.top)
                except Exception:
                    pass
            try:
                self._window.update_idletasks()
            except Exception:
                pass
            for page in self._pages.values():
                hook = getattr(page, "activate_surfaces", None)
                if callable(hook):
                    try:
                        hook()
                    except Exception:
                        pass
            try:
                self._window.update_idletasks()
                self._window._refresh_satellites()
            except Exception:
                pass
            self._activated = True
            self._raise_top(initial_key)
            page = self._pages.get(initial_key)
            hook = getattr(page, "raise_active_tab", None)
            if callable(hook):
                try:
                    hook()
                except Exception:
                    pass
            self._shown_key = initial_key
        except Exception:
            self._activated = True

    def show(self, key: str):
        if key not in self._pages:
            self.warm(key)
        if not self._activated:
            self.activate(key)
            self._shown_key = key
            return self._pages[key]
        self._raise_top(key)
        page = self._pages[key]
        hook = getattr(page, "raise_active_tab", None)
        if callable(hook):
            try:
                hook()
            except Exception:
                pass
        self._shown_key = key
        return page


class AppWindow(ctk.CTk):
    """The one and only launcher window."""

    _START_LABELS = {
        "dx11": "DX11",
        "dx12": "DX12 WWMI",
        "overtone": "DX12 Overtone",
    }

    def __init__(self, app: "Application") -> None:
        super().__init__()
        self._revealed = False
        self._ui_ready = False
        self._sat_hwnds: dict[int, int] = {}
        self._sat_widgets: list[tuple[object, int]] = []
        self._main_hwnd = 0
        self._wndproc_old = 0
        self._wndproc_cb = None
        self._in_sizemove = False
        self._syncing_satellites = False
        self._sync_pending = False
        self._refresh_pending = False
        self._click_overlay = None
        self._atomic_job = None
        self._env_state = ("环境检测中", "info")
        self._update_label = None
        self._update_command = None
        try:
            self.attributes("-alpha", 0.0)
        except Exception:
            pass
        self.app = app
        self._log = get_logger()
        ctk.set_appearance_mode("light")
        ctk.set_default_color_theme("blue")
        T.Fonts.init()

        self.title(f"{APP_NAME}  v{__version__}")
        self.configure(fg_color=T.WHITE)
        self._initial_width = self._apply_initial_geometry()
        self.minsize(900, 600)
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(0, weight=1)

        self._banner_top = tk.Toplevel(self)
        self._banner_top.withdraw()
        self._banner_top.title("")
        self._banner_top.overrideredirect(True)
        self._banner_top.configure(bg=T.WHITE)
        try:
            self._banner_top.attributes("-alpha", 0.0)
        except Exception:
            pass
        self._adopt_top(self._banner_top)
        self._register_satellite(self._banner_top, 1)
        self.banner = InlineBanner(self._banner_top)
        self.banner.managed_externally = True
        self.banner.on_hide = self._hide_banner_top
        self.banner.pack(fill="x")

        self.stack = PageStack(self)

        self._setup_drop()
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.bind("<Configure>", self._on_window_configure)
        self._current = "launch"
        for key in ("launch", "mods", "settings", "backup"):
            self.stack.warm(key)
        settings_page = self.stack.get("settings")
        if settings_page is not None:
            for tab in ("滤镜", "网络与高级", "维护"):
                settings_page.warm_tab(tab)
        backup_page = self.stack.get("backup")
        if backup_page is not None:
            backup_page.prefetch()
        mods_page = self.stack.get("mods")
        if mods_page is not None and hasattr(mods_page, "prefetch"):
            mods_page.prefetch()
        self._install_window_hook()
        self._install_click_overlay()
        self.navigate("launch")
        self._ui_ready = True
        self.after(1, self._activate_pages)
        self.after(4000, self.reveal)

    def _register_satellite(self, widget, resize_flags: int = 3) -> None:
        """Remember an owned top-level; its HWND is resolved once mapped."""
        if sys.platform != "win32":
            return
        for existing, _flags in self._sat_widgets:
            if existing is widget:
                return
        self._sat_widgets.append((widget, resize_flags))

    def _refresh_satellites(self) -> None:
        """Resolve mapped owned surfaces and record their layout relative to
        the main window's client rectangle."""
        if sys.platform != "win32":
            return
        if self._syncing_satellites:
            self._refresh_pending = True
            return
        if self._in_sizemove:
            # Tk may process layout callbacks re-entrantly while Windows runs
            # its modal move/resize loop; never sample mid-drag positions.
            self._refresh_pending = True
            return
        try:
            from ctypes import wintypes

            u = ctypes.windll.user32
            u.GetAncestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
            u.GetAncestor.restype = ctypes.c_void_p
            u.GetWindowRect.argtypes = [
                wintypes.HWND, ctypes.POINTER(wintypes.RECT),
            ]
            u.GetClientRect.argtypes = [
                wintypes.HWND, ctypes.POINTER(wintypes.RECT),
            ]
            u.ClientToScreen.argtypes = [
                wintypes.HWND, ctypes.POINTER(wintypes.POINT),
            ]
            main = self._main_hwnd or self._frame_hwnd(self)
            if not main:
                return
            self._main_hwnd = main
            cr = wintypes.RECT()
            pt = wintypes.POINT(0, 0)
            if not u.GetClientRect(main, ctypes.byref(cr)):
                return
            if not u.ClientToScreen(main, ctypes.byref(pt)):
                return
            left, top = pt.x, pt.y
            width, height = cr.right, cr.bottom
            resolved: dict[int, tuple[int, int, int, int, int, int, int]] = {}
            for widget, flags in self._sat_widgets:
                try:
                    if not widget.winfo_exists() or not widget.winfo_ismapped():
                        continue
                    hwnd = self._frame_hwnd(widget)
                    if not hwnd or hwnd == main:
                        continue
                    if int(u.GetAncestor(hwnd, 2) or 0) != hwnd:
                        continue
                    rect = wintypes.RECT()
                    if not u.GetWindowRect(hwnd, ctypes.byref(rect)):
                        continue
                    sw = rect.right - rect.left
                    sh = rect.bottom - rect.top
                    ox = rect.left - left
                    oy = rect.top - top
                    resolved[hwnd] = (
                        flags, ox, oy,
                        width - (ox + sw), height - (oy + sh),
                        sw, sh,
                    )
                except Exception:
                    continue
            self._sat_hwnds = resolved
        except Exception:
            pass

    def _install_window_hook(self) -> None:
        if sys.platform != "win32":
            return
        try:
            from ctypes import wintypes

            u = ctypes.windll.user32
            hwnd = self._frame_hwnd(self)
            if not hwnd:
                return
            u.GetWindowLongPtrW.restype = ctypes.c_ssize_t
            u.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
            u.SetWindowLongPtrW.restype = ctypes.c_ssize_t
            u.SetWindowLongPtrW.argtypes = [
                wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t,
            ]
            u.CallWindowProcW.restype = ctypes.c_ssize_t
            u.CallWindowProcW.argtypes = [
                ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT,
                wintypes.WPARAM, wintypes.LPARAM,
            ]
            u.GetWindowRect.argtypes = [
                wintypes.HWND, ctypes.POINTER(wintypes.RECT),
            ]
            u.SetWindowPos.argtypes = [
                ctypes.c_void_p, ctypes.c_void_p,
                ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                ctypes.c_uint,
            ]
            prev = int(u.GetWindowLongPtrW(hwnd, -4))
            if not prev:
                return
            self._main_hwnd = hwnd
            self._wndproc_old = prev
            self._wndproc_cb = _WNDPROC(self._window_hook_proc)
            new_proc = int(
                ctypes.cast(self._wndproc_cb, ctypes.c_void_p).value or 0
            )
            u.SetWindowLongPtrW(hwnd, -4, new_proc)
        except Exception as exc:
            try:
                self._log.warning("窗口移动同步钩子安装失败: %s", exc)
            except Exception:
                pass

    def _uninstall_window_hook(self) -> None:
        if sys.platform != "win32":
            return
        try:
            if self._main_hwnd and self._wndproc_old:
                from ctypes import wintypes

                u = ctypes.windll.user32
                u.SetWindowLongPtrW.restype = ctypes.c_ssize_t
                u.SetWindowLongPtrW.argtypes = [
                    wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t,
                ]
                u.SetWindowLongPtrW(self._main_hwnd, -4, self._wndproc_old)
        except Exception:
            pass
        self._wndproc_old = 0

    def _apply_satellites_once(self):
        """Move every satellite to the main client rect; return that rect."""
        from ctypes import wintypes

        u = ctypes.windll.user32
        if not self._main_hwnd or u.IsIconic(self._main_hwnd):
            return None
        cr = wintypes.RECT()
        pt = wintypes.POINT(0, 0)
        if not u.GetClientRect(self._main_hwnd, ctypes.byref(cr)):
            return None
        if not u.ClientToScreen(self._main_hwnd, ctypes.byref(pt)):
            return None
        width, height = cr.right, cr.bottom
        if width <= 0 or height <= 0:
            return None
        target = (pt.x, pt.y, width, height)
        flags = _SWP_NOZORDER | _SWP_NOACTIVATE
        for hwnd, desc in list(self._sat_hwnds.items()):
            try:
                rflags, ox, oy, slack_w, slack_h, own_w, own_h = desc
                w = width - ox - slack_w if rflags & 1 else own_w
                h = height - oy - slack_h if rflags & 2 else own_h
                if w < 1:
                    w = own_w
                if h < 1:
                    h = own_h
                u.SetWindowPos(
                    hwnd, 0, pt.x + ox, pt.y + oy,
                    max(1, w), max(1, h), flags,
                )
            except Exception:
                continue
        return target

    def _sync_satellites(self) -> None:
        """Place all owned surfaces at the main client rect, tolerating
        re-entrant move messages processed while SetWindowPos runs."""
        if self._syncing_satellites:
            self._sync_pending = True
            return
        self._syncing_satellites = True
        try:
            for _ in range(8):
                self._sync_pending = False
                target = self._apply_satellites_once()
                if target is None:
                    break
                if self._sync_pending:
                    continue
                # If the main window moved again during the loop, redo once.
                from ctypes import wintypes

                u = ctypes.windll.user32
                cr = wintypes.RECT()
                pt = wintypes.POINT(0, 0)
                if not u.GetClientRect(self._main_hwnd, ctypes.byref(cr)):
                    break
                if not u.ClientToScreen(self._main_hwnd, ctypes.byref(pt)):
                    break
                if (pt.x, pt.y, cr.right, cr.bottom) != target:
                    continue
                break
        finally:
            self._syncing_satellites = False
        if self._refresh_pending and not self._in_sizemove:
            self._refresh_pending = False
            self._refresh_satellites()

    def _window_hook_proc(self, hwnd, msg, wparam, lparam):
        if msg == _WM_ENTERSIZEMOVE:
            self._in_sizemove = True
        elif msg == _WM_EXITSIZEMOVE:
            self._in_sizemove = False
            self._refresh_pending = True
            try:
                self._sync_satellites()
            except Exception:
                pass
        elif msg == _WM_WINDOWPOSCHANGED:
            try:
                self._sync_satellites()
            except Exception:
                pass
        try:
            return ctypes.windll.user32.CallWindowProcW(
                self._wndproc_old, hwnd, msg, wparam, lparam
            )
        except Exception:
            return 0

    def _install_click_overlay(self) -> None:
        if sys.platform != "win32":
            return
        try:
            from .click_overlay import ClickAtomicOverlay

            self._click_overlay = ClickAtomicOverlay()
            self.bind_class(
                "WuWaAtomic", "<ButtonPress-1>", self._atomic_press, add="+"
            )
            self._apply_atomic_tags()
        except Exception:
            self._click_overlay = None

    def _apply_atomic_tags(self, root=None) -> None:
        try:
            roots = [root] if root is not None else []
            if root is None:
                roots = [
                    surface.top for surface in self.stack._surfaces.values()
                ]
                settings = self.stack.get("settings")
                if settings is not None:
                    roots.extend(getattr(settings, "_tab_tops", {}).values())

            def walk_paths(tk, path):
                yield path
                try:
                    children = tk.splitlist(tk.call("winfo", "children", path))
                except Exception:
                    children = ()
                for child in children:
                    yield from walk_paths(tk, child)

            tk = self.tk
            for top in roots:
                try:
                    base = str(top)
                except Exception:
                    continue
                for path in walk_paths(tk, base):
                    try:
                        tags = tuple(tk.splitlist(tk.call("bindtags", path)))
                        if "WuWaAtomic" not in tags:
                            tk.call(
                                "bindtags", path,
                                ("WuWaAtomic",) + tags,
                            )
                    except Exception:
                        continue
        except Exception:
            pass

    def _atomic_press(self, event) -> None:
        try:
            overlay = self._click_overlay
            if overlay is None:
                return
            widget = event.widget
            if widget is None:
                return
            top = widget.winfo_toplevel()
            cls_name = widget.winfo_class()
            if cls_name in {
                "Entry", "TEntry", "Spinbox", "TSpinbox", "Text",
                "Scrollbar", "TScrollbar",
            }:
                return
            settings = self.stack.get("settings")
            tab_tops = set(
                getattr(settings, "_tab_tops", {}).values()
            ) if settings is not None else set()
            tab_bars = set(
                getattr(settings, "_tab_bars", {}).values()
            ) if settings is not None else set()
            cur = widget
            while cur is not None:
                if cur in tab_bars:
                    return
                if isinstance(cur, FlatButton) and getattr(
                    cur, "_flat_variant", None
                ) == "nav":
                    return
                if cur is top:
                    break
                cur = getattr(cur, "master", None)
            surfaces = {s.top for s in self.stack._surfaces.values()}
            if top not in surfaces and top not in tab_tops:
                return
            if overlay.capture_and_show(top):
                if self._atomic_job:
                    try:
                        self.after_cancel(self._atomic_job)
                    except Exception:
                        pass
                self._atomic_job = self.after(15, self._settle_atomic)
        except Exception:
            pass

    def _settle_atomic(self) -> None:
        self._atomic_job = None
        try:
            overlay = self._click_overlay
            if overlay is not None and overlay.visible:
                self.update_idletasks()
                self.after(1, self._hide_atomic)
        except Exception:
            pass

    def _hide_atomic(self) -> None:
        try:
            overlay = self._click_overlay
            if overlay is not None and overlay.visible:
                self.update_idletasks()
                overlay.hide()
        except Exception:
            pass

    def _activate_pages(self) -> None:
        try:
            if not self.winfo_exists():
                return
            self.update_idletasks()
            self.stack.activate("launch")
        except Exception:
            pass

    def reveal(self) -> None:
        """Show the fully rendered main window and page surfaces in one step."""
        if getattr(self, "_revealed", False):
            return
        self._revealed = True
        try:
            self.update_idletasks()
        except Exception:
            pass
        targets = [self, self._banner_top]
        try:
            targets.extend(surface.top for surface in self.stack._surfaces.values())
        except Exception:
            pass
        settings = self.stack.get("settings")
        if settings is not None:
            try:
                targets.extend(settings._tab_tops.values())
            except Exception:
                pass
        for widget in targets:
            try:
                widget.attributes("-alpha", 1.0)
            except Exception:
                pass
        try:
            self._refresh_satellites()
        except Exception:
            pass
        try:
            current = getattr(self.stack, "_shown_key", "launch") or "launch"
            self.stack._raise_top(current)
            page = self.stack.get(current)
            hook = getattr(page, "raise_active_tab", None)
            if callable(hook):
                hook()
        except Exception:
            pass
        if getattr(self.app, "startup_error", None):
            self.after(80, lambda: show_error(self, self.app.startup_error))

    @property
    def sidebar(self):
        surface = self.stack.current_surface()
        if surface is not None:
            return surface.sidebar
        for s in getattr(self.stack, "_surfaces", {}).values():
            return s.sidebar
        return None

    @property
    def update_button(self):
        surface = self.stack.current_surface()
        if surface is not None:
            return surface.update_button
        for s in getattr(self.stack, "_surfaces", {}).values():
            return s.update_button
        return None

    def set_env_state(self, text: str, tone: str = "info") -> None:
        self._env_state = (text, tone)
        colors = {
            "success": (T.MINT, T.WHITE),
            "warning": (T.OCHRE, T.WHITE),
            "error": (T.PINK, T.WHITE),
        }
        bg, fg = colors.get(tone, (T.BLACK, T.WHITE))
        try:
            for surface in getattr(self.stack, "_surfaces", {}).values():
                try:
                    surface.env_chip.configure(text=text, fg_color=bg, text_color=fg)
                    surface.sidebar.set_status(text, tone)
                except Exception:
                    pass
        except Exception:
            pass

    def _frame_hwnd(self, widget) -> int:
        return PageStack._hwnd(widget)

    def _adopt_top(self, top: tk.Toplevel) -> None:
        if sys.platform != "win32":
            return
        try:
            from ctypes import wintypes

            u = ctypes.windll.user32
            owner = self._frame_hwnd(self)
            hwnd = self._frame_hwnd(top)
            if not owner or not hwnd or hwnd == owner:
                return
            u.SetWindowLongPtrW.restype = ctypes.c_ssize_t
            u.SetWindowLongPtrW.argtypes = [
                wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t,
            ]
            u.SetWindowLongPtrW(hwnd, -8, owner)  # GWLP_HWNDPARENT
            self._sat_hwnds = {}
            self._refresh_pending = True
        except Exception:
            pass

    def _raise_top_level_window(self, top: tk.Toplevel) -> None:
        if sys.platform != "win32":
            try:
                top.lift()
            except Exception:
                pass
            return
        try:
            u = ctypes.windll.user32
            u.SetWindowPos.argtypes = [
                ctypes.c_void_p, ctypes.c_void_p,
                ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                ctypes.c_uint,
            ]
            hwnd = self._frame_hwnd(top)
            if hwnd:
                u.SetWindowPos(
                    hwnd, _window_insert_after(hwnd), 0, 0, 0, 0,
                    0x0001 | 0x0002 | 0x0010,
                )
        except Exception:
            pass

    def _hide_banner_top(self) -> None:
        try:
            self._banner_top.withdraw()
        except Exception:
            pass

    def _on_window_configure(self, event) -> None:
        if event.widget is not self:
            return
        try:
            self.stack._schedule_sync()
        except Exception:
            pass
        self._reposition_banner()

    def _apply_initial_geometry(self) -> int:
        try:
            scale = ctk.ScalingTracker.get_widget_scaling(self) or 1.0
            screen_w = self.winfo_screenwidth()
            screen_h = self.winfo_screenheight()
            max_w = max(600, int((screen_w - 60) / scale))
            max_h = max(500, int((screen_h - 100) / scale))
            logical_w = min(1120, max_w)
            logical_h = min(760, max_h)
            self.geometry(f"{logical_w}x{logical_h}+20+20")
            return int(logical_w * scale)
        except Exception:
            return 1120

    def _start_text(self, key: str) -> str:
        return f"用 {self._START_LABELS.get(key, key.upper())} 开始游戏"

    def navigate(self, key: str) -> None:
        if self.banner.winfo_manager():
            self.banner.hide()
        page = self.stack.show(key)
        self._current = key
        if getattr(self, "_ui_ready", False):
            try:
                self.after_idle(self._apply_atomic_tags)
            except Exception:
                pass
        on_show = getattr(page, "on_show", None)
        if callable(on_show) and getattr(self, "_ui_ready", False):
            self.after(15, on_show)
        elif callable(on_show):
            on_show()

    @property
    def launch_page(self):
        return self.stack.get("launch")

    def refresh(self) -> None:
        launch = self.stack.get("launch")
        if launch is not None:
            launch.refresh()

    def _set_status(self, text: str) -> None:
        launch = self.stack.get("launch")
        if launch is not None:
            launch._set_status(text)

    def set_pending_intake(self, names: tuple[str, ...]) -> None:
        launch = self.stack.get("launch")
        if launch is not None:
            launch.set_pending_intake(names)

    # ------------------------------------------------------------- dialogs
    def _banner_rect(self) -> tuple[int, int, int, int]:
        surface = self.stack.current_surface()
        if surface is not None:
            try:
                c = surface.content
                w = c.winfo_width()
                h = c.winfo_height()
                if w > 50 and h > 50:
                    return c.winfo_rootx(), c.winfo_rooty() + 8, w, h
            except Exception:
                pass
        w = self.winfo_width() - T.SIDEBAR_W - 2 * T.PAD_PAGE
        x = self.winfo_rootx() + T.SIDEBAR_W + T.PAD_PAGE
        y = self.winfo_rooty() + T.TOPBAR_H + T.BORDER_W + 24
        if w <= 50:
            w = 600
        return x, y, w, max(100, self.winfo_height() - T.TOPBAR_H)

    def _reposition_banner(self) -> None:
        try:
            if not self._banner_top.winfo_ismapped():
                return
        except Exception:
            return
        try:
            x, y, w, _h = self._banner_rect()
            cur_h = max(54, self._banner_top.winfo_height())
            self._banner_top.geometry(f"{w}x{cur_h}+{x}+{y}")
            self._raise_top_level_window(self._banner_top)
        except Exception:
            pass

    def notify(
        self,
        text: str,
        tone: str = "info",
        auto_hide_ms: int | None = None,
    ) -> None:
        try:
            x, y, w, _h = self._banner_rect()
            self._banner_top.geometry(f"{w}x90+{x}+{y}")
            self._banner_top.deiconify()
            self.banner.show(text, tone, auto_hide_ms=auto_hide_ms)
            self._banner_top.update_idletasks()
            need = max(54, self.banner.winfo_reqheight() + 4)
            self._banner_top.geometry(f"{w}x{need}+{x}+{y}")
            self._refresh_satellites()
            self._raise_top_level_window(self._banner_top)
        except Exception:
            pass

    def confirm_dialog(
        self,
        message: str,
        *,
        title: str = "",
        confirm_text: str = "确认",
        cancel_text: str = "取消",
        danger: bool = False,
    ) -> bool:
        """In-window modal confirmation hosted in a borderless owned window."""
        top = tk.Toplevel(self)
        top.withdraw()
        top.title("")
        top.overrideredirect(True)
        top.configure(bg=T.BLACK)
        self._adopt_top(top)
        try:
            x, y = self.winfo_rootx(), self.winfo_rooty()
            w, h = self.winfo_width(), self.winfo_height()
        except Exception:
            x = y = 0
            w, h = 800, 600
        top.geometry(f"{w}x{h}+{x}+{y}")

        card = ctk.CTkFrame(
            top,
            width=520,
            fg_color=T.WHITE,
            border_width=T.BORDER_W,
            border_color=T.WHITE,
            corner_radius=0,
        )
        card.place(relx=0.5, rely=0.5, anchor="center")
        card.grid_columnconfigure(0, weight=1)

        row = 0
        if title:
            ctk.CTkLabel(
                card,
                text=title,
                anchor="w",
                font=T.Fonts.section,
                text_color=T.BLACK,
            ).grid(row=row, column=0, padx=24, pady=(22, 8), sticky="ew")
            row += 1
        ctk.CTkLabel(
            card,
            text=message,
            anchor="w",
            justify="left",
            wraplength=460,
            font=T.Fonts.body,
            text_color=T.BLACK,
        ).grid(row=row, column=0, padx=24, pady=(0, 20), sticky="ew")
        row += 1

        buttons = ctk.CTkFrame(card, fg_color="transparent")
        buttons.grid(row=row, column=0, padx=24, pady=(0, 22), sticky="e")
        result = tk.BooleanVar(master=top, value=False)
        decided = tk.IntVar(master=top, value=0)

        def finish(ok: bool) -> None:
            result.set(ok)
            decided.set(1)

        FlatButton(
            buttons,
            text=cancel_text,
            width=96,
            height=38,
            variant="secondary",
            command=lambda: finish(False),
        ).grid(row=0, column=0, padx=(0, 8))
        FlatButton(
            buttons,
            text=confirm_text,
            width=110,
            height=38,
            variant="primary",
            command=lambda: finish(True),
        ).grid(row=0, column=1)

        top.deiconify()
        self._raise_top_level_window(top)
        try:
            top.wait_variable(decided)
            return bool(result.get())
        finally:
            try:
                top.destroy()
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
        page = self.stack.get(self._current_key())
        handler = getattr(page, "on_drop_paths", None)
        if callable(handler):
            handler(paths)
            return
        launch = self.stack.get("launch")
        if launch is not None:
            launch.on_drop_paths(paths)

    def _current_key(self) -> str:
        return getattr(self, "_current", "launch")

    # ------------------------------------------------------------------ update
    def show_update_button(self, label: str, command: Callable[[], None]) -> None:
        self._update_label = label
        self._update_command = command
        for surface in getattr(self.stack, "_surfaces", {}).values():
            try:
                surface.update_button.configure(
                    text=label, command=command, state="normal"
                )
                surface.update_button.grid()
            except Exception:
                pass

    def hide_update_button(self) -> None:
        self._update_label = None
        self._update_command = None
        for surface in getattr(self.stack, "_surfaces", {}).values():
            try:
                surface.update_button.grid_remove()
            except Exception:
                pass

    def set_update_button_state(self, state: str, text: str) -> None:
        for surface in getattr(self.stack, "_surfaces", {}).values():
            try:
                surface.update_button.configure(state=state, text=text)
            except Exception:
                pass

    def _close(self) -> None:
        try:
            if self._atomic_job:
                try:
                    self.after_cancel(self._atomic_job)
                except Exception:
                    pass
            if self._click_overlay is not None:
                self._click_overlay.hide()
            self._uninstall_window_hook()
            # Hide every top-level surface first so tearing them down one by
            # one never flashes an underlying page.
            targets = [self, self._banner_top]
            surfaces = list(getattr(self.stack, "_surfaces", {}).values())
            targets.extend(surface.top for surface in surfaces)
            settings = self.stack.get("settings")
            if settings is not None:
                targets.extend(getattr(settings, "_tab_tops", {}).values())
            for widget in targets:
                try:
                    widget.attributes("-alpha", 0.0)
                except Exception:
                    pass
            for surface in surfaces:
                try:
                    surface.top.destroy()
                except Exception:
                    pass
            try:
                self._banner_top.destroy()
            except Exception:
                pass
            self.app.save_config()
        except Exception:
            pass
        self.destroy()
