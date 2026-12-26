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
from .widgets import (
    FlatButton,
    FlatFrame,
    FlatLabel,
    FlatLogo,
    InlineBanner,
    show_error,
)

if TYPE_CHECKING:
    from ..app import Application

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

        brand = FlatFrame(self, fg_color="transparent")
        brand.grid(row=0, column=0, sticky="ew", padx=16, pady=(24, 28))
        mark = FlatLogo(brand, size=40)
        mark.grid(row=0, column=0, rowspan=2, padx=(0, 12))
        FlatLabel(
            brand,
            text="WUTHERING",
            anchor="w",
            font=T.Fonts.label,
            text_color=T.WHITE,
        ).grid(row=0, column=1, sticky="w")
        FlatLabel(
            brand,
            text=f"启动器 · v{__version__}",
            anchor="w",
            font=T.Fonts.small,
            text_color=T.WHITE,
        ).grid(row=1, column=1, sticky="w")

        FlatLabel(
            self,
            text="导航",
            anchor="w",
            font=T.Fonts.label,
            text_color=T.WHITE,
        ).grid(row=1, column=0, sticky="new", padx=24, pady=(0, 4))

        nav = FlatFrame(self, fg_color="transparent")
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

        foot = FlatFrame(self, fg_color="transparent")
        foot.grid(row=4, column=0, sticky="sew", padx=16, pady=(16, 20))
        foot.grid_columnconfigure(1, weight=1)
        FlatFrame(foot, height=2, fg_color=T.WHITE).grid(
            row=0, column=0, columnspan=2, sticky="ew", pady=(0, 16)
        )
        self._status_dot = FlatLabel(
            foot, text="■", width=14, font=T.Fonts.small, text_color=T.MINT
        )
        self._status_dot.grid(row=1, column=0, sticky="w", padx=(8, 6))
        self._status_text = FlatLabel(
            foot,
            text="环境检测中",
            anchor="w",
            font=T.Fonts.label,
            text_color=T.WHITE,
        )
        self._status_text.grid(row=1, column=1, sticky="w")
        FlatLabel(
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


class PageStack(ctk.CTkFrame):
    def __init__(self, master, window: "AppWindow") -> None:
        super().__init__(master, fg_color=T.WHITE)
        self._window = window
        self._pages: dict[str, ctk.CTkFrame] = {}
        self._shown_key = ""
        self._detached = False
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(0, weight=1)

    def get(self, key: str):
        return self._pages.get(key)

    def warm(self, key: str, under: bool = False):
        """Create a page and keep it mapped underneath the stack."""
        if key in self._pages:
            return self._pages[key]
        page = self._create(key)
        page.grid(row=0, column=0, sticky="nsew")
        if under:
            page.lower()
        self._pages[key] = page
        return page

    def show(self, key: str):
        if key not in self._pages:
            self.warm(key)
        page = self._pages[key]
        try:
            if not page.winfo_manager():
                page.grid(row=0, column=0, sticky="nsew")
        except Exception:
            pass
        page.tkraise()
        self._shown_key = key
        return page

    def detach_inactive(self, active_key: str) -> None:
        """Unmap every page except the active one (used after resize preview)."""
        for key, page in self._pages.items():
            try:
                if key == active_key:
                    page.grid(row=0, column=0, sticky="nsew")
                    page.tkraise()
                else:
                    page.grid_remove()
            except Exception:
                continue
        self._shown_key = active_key
        self._detached = True

    def remap_all(self, active_key: str | None = None) -> None:
        key = active_key or self._shown_key
        for name in ("launch", "mods", "settings", "backup"):
            page = self._pages.get(name)
            if page is None:
                continue
            try:
                page.grid(row=0, column=0, sticky="nsew")
            except Exception:
                pass
        page = self._pages.get(key)
        if page is not None:
            try:
                page.tkraise()
            except Exception:
                pass
        self._shown_key = key
        self._detached = False

    def _create(self, key: str):
        if key == "launch":
            from .launch_page import LaunchPage

            return LaunchPage(self, self._window)
        if key == "mods":
            from .mods_window import ModsPage

            return ModsPage(self, self._window)
        if key == "settings":
            from .settings_page import SettingsPage

            return SettingsPage(self, self._window)
        if key == "backup":
            from .backup_page import BackupPage

            return BackupPage(self, self._window)
        raise KeyError(key)


class AppWindow(ctk.CTk):
    """The one and only launcher window."""

    _START_LABELS = {
        "dx11": "DX11",
        "dx12": "DX12 WWMI",
        "overtone": "DX12 Overtone",
    }

    def __init__(self, app: "Application") -> None:
        super().__init__()
        try:
            from .logo import apply_window_icon

            apply_window_icon(self)
        except Exception:
            pass
        # mainloop 之前不调用 update/update_idletasks，窗口会在完整构建后一次性显示。
        self._ui_ready = False
        self._revealed = False
        self._click_overlay = None
        self._atomic_job = None
        self._resize_preview_active = False
        self._live_resize_active = False
        self._live_resize_job = None
        self._resize_end_job = None
        self._resize_snapshot_job = None
        self._remap_pages_job = None
        self._last_window_size = (0, 0)
        self._modal_depth = 0
        self._minimized = False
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
        self.grid_columnconfigure(0, weight=0)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(3, weight=1)

        self.sidebar = Sidebar(self, NAV_ITEMS, on_select=self.navigate)
        self.sidebar.grid(row=0, column=0, rowspan=4, sticky="nsw")

        topbar = FlatFrame(self, height=T.TOPBAR_H, fg_color=T.WHITE)
        topbar.grid(row=0, column=1, sticky="ew", padx=T.PAD_PAGE, pady=(0, 0))
        topbar.grid_columnconfigure(0, weight=1)
        topbar.grid_propagate(False)
        self._topbar = topbar
        self.page_title = FlatLabel(
            topbar,
            text="",
            anchor="w",
            font=T.Fonts.body,
            text_color=T.BLACK,
        )
        self.page_title.grid(row=0, column=0, sticky="w")

        self.env_chip = FlatLabel(
            topbar,
            text="环境检测中",
            font=T.Fonts.label,
            fg_color=T.BLACK,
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
            command=self.refresh,
        ).grid(row=0, column=3, padx=(8, 0))

        self._topbar_rule = FlatFrame(self, height=T.BORDER_W, fg_color=T.BLACK)
        self._topbar_rule.grid(row=1, column=1, sticky="ew")

        self.banner = InlineBanner(self, overlay=True)
        self.banner.set_overlay_geometry(
            T.SIDEBAR_W + T.PAD_PAGE,
            T.TOPBAR_H + T.BORDER_W + 8,
            self._initial_width - T.SIDEBAR_W - 2 * T.PAD_PAGE,
        )

        self.stack = PageStack(self, self)
        self.stack.grid(
            row=3, column=1, sticky="nsew",
            padx=T.PAD_PAGE, pady=(16, 16),
        )

        self._setup_drop()
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.bind("<Configure>", self._on_window_configure)
        self.bind("<Unmap>", self._on_window_unmap, add="+")
        self.bind("<Map>", self._on_window_map, add="+")
        self._current = "launch"
        # 在窗口首次映射前同步构建全部页面与设置子标签并保持常驻映射；
        # 显示后不再有构建/预热卡顿，切换仅 tkraise 不透明顶层。
        self.stack.warm("launch")
        for key in ("mods", "settings", "backup"):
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
        self._install_click_overlay()
        self.navigate("launch")
        self._ui_ready = True
        self.after(4000, self.reveal)

    def reveal(self) -> None:
        if getattr(self, "_revealed", False):
            return
        self._revealed = True
        try:
            self.update_idletasks()
        except Exception:
            pass
        try:
            self.attributes("-alpha", 1.0)
        except Exception:
            pass
        if getattr(self.app, "startup_error", None):
            self.after(80, lambda: show_error(self, self.app.startup_error))
        self._last_window_size = (self.winfo_width(), self.winfo_height())
        self._schedule_resize_snapshot_refresh(260)

    def _install_click_overlay(self) -> None:
        if sys.platform != "win32":
            return
        try:
            from .click_overlay import ClickAtomicOverlay

            self._click_overlay = ClickAtomicOverlay()
            try:
                self._click_overlay.set_owner(
                    ClickAtomicOverlay.top_hwnd(self)
                )
            except Exception:
                pass
            self.bind_class(
                "WuWaAtomic", "<ButtonPress-1>", self._atomic_press, add="+"
            )
            self._apply_atomic_tags()
        except Exception:
            self._click_overlay = None

    def _apply_atomic_tags(self, root=None) -> None:
        try:
            roots = [root] if root is not None else [self]
            tk = self.tk

            def walk_paths(path):
                yield path
                try:
                    children = tk.splitlist(tk.call("winfo", "children", path))
                except Exception:
                    children = ()
                for child in children:
                    yield from walk_paths(child)

            for top in roots:
                base = str(top)
                for path in walk_paths(base):
                    try:
                        tags = tuple(tk.splitlist(tk.call("bindtags", path)))
                        if "WuWaAtomic" not in tags:
                            tk.call(
                                "bindtags", path, ("WuWaAtomic",) + tags
                            )
                    except Exception:
                        continue
        except Exception:
            pass

    def _hide_click_overlay(self) -> None:
        try:
            job = self._atomic_job
            self._atomic_job = None
            if job:
                try:
                    self.after_cancel(job)
                except Exception:
                    pass
            if self._click_overlay is not None:
                self._click_overlay.hide()
        except Exception:
            pass

    def suspend_click_overlay(self) -> None:
        """Hide/suppress the click snapshot while a modal dialog is open."""
        self._modal_depth = int(getattr(self, "_modal_depth", 0)) + 1
        self._hide_click_overlay()

    def resume_click_overlay(self) -> None:
        self._modal_depth = max(0, int(getattr(self, "_modal_depth", 0)) - 1)
        if self._modal_depth == 0:
            self._schedule_resize_snapshot_refresh(220)

    def _atomic_press(self, event) -> None:
        try:
            overlay = self._click_overlay
            if overlay is None:
                return
            if getattr(self, "_modal_depth", 0) > 0:
                return
            if getattr(self, "_minimized", False):
                return
            try:
                if self.state() == "iconic":
                    return
            except Exception:
                pass
            widget = event.widget
            if widget is None:
                return
            if getattr(widget, "_atomic", True) is False:
                return
            try:
                cls_name = widget.winfo_class()
            except Exception:
                return
            if cls_name in {
                "Entry", "TEntry", "Spinbox", "TSpinbox", "Text",
                "Scrollbar", "TScrollbar",
            }:
                return
            if overlay.capture_and_show(self):
                if self._atomic_job:
                    try:
                        self.after_cancel(self._atomic_job)
                    except Exception:
                        pass
                self._atomic_job = self.after_idle(self._settle_atomic)
        except Exception:
            pass

    def _pump_events(self, budget_ms: int = 40) -> None:
        """Drain pending Tk events for a short bounded time (no long timers)."""
        import time
        try:
            import _tkinter
        except Exception:
            return
        deadline = time.perf_counter() + max(0, budget_ms) / 1000.0
        while time.perf_counter() < deadline:
            try:
                if not self.tk.dooneevent(_tkinter.ALL_EVENTS | _tkinter.DONT_WAIT):
                    break
            except Exception:
                break

    def _settle_atomic(self) -> None:
        self._atomic_job = None
        try:
            overlay = self._click_overlay
            if overlay is None or not overlay.visible:
                return
            try:
                iconic = self.state() == "iconic" or not self.winfo_viewable()
            except Exception:
                iconic = True
            if iconic or getattr(self, "_modal_depth", 0) > 0:
                overlay.hide()
                return
            self.update_idletasks()
            try:
                self.update()
            except Exception:
                pass
            self.update_idletasks()
            overlay.hide()
            self._schedule_resize_snapshot_refresh(220)
        except Exception:
            try:
                if self._click_overlay is not None:
                    self._click_overlay.hide()
            except Exception:
                pass

    def set_env_state(self, text: str, tone: str = "info") -> None:
        colors = {
            "success": (T.MINT, T.WHITE),
            "warning": (T.OCHRE, T.WHITE),
            "error": (T.PINK, T.WHITE),
        }
        bg, fg = colors.get(tone, (T.BLACK, T.WHITE))
        try:
            self.env_chip.configure(text=text, fg_color=bg, text_color=fg)
            self.sidebar.set_status(text, tone)
        except Exception:
            pass

    def _on_window_unmap(self, event) -> None:
        if event.widget is not self or not getattr(self, "_revealed", False):
            return
        try:
            if self.state() != "iconic":
                return
        except Exception:
            return
        self._minimized = True
        self._hide_click_overlay()
        for attr in ("_resize_snapshot_job", "_remap_pages_job"):
            job = getattr(self, attr, None)
            if job:
                try:
                    self.after_cancel(job)
                except Exception:
                    pass
                setattr(self, attr, None)
        try:
            self.stack.detach_inactive(getattr(self, "_current", "launch"))
        except Exception:
            pass

    def _on_window_map(self, event) -> None:
        if (
            event.widget is not self
            or not getattr(self, "_revealed", False)
            or not getattr(self, "_minimized", False)
        ):
            return
        self._minimized = False
        self._hide_click_overlay()
        try:
            if self.stack._detached:
                self.stack.detach_inactive(
                    getattr(self, "_current", "launch")
                )
            self.update_idletasks()
        except Exception:
            pass
        try:
            self._last_window_size = (
                self.winfo_width(), self.winfo_height()
            )
        except Exception:
            pass
        self._schedule_remap_pages(220)
        self._schedule_resize_snapshot_refresh(300)

    def _on_window_configure(self, event) -> None:
        if event.widget is not self:
            return
        width = self.winfo_width() - T.SIDEBAR_W - 2 * T.PAD_PAGE
        self.banner.set_overlay_geometry(
            T.SIDEBAR_W + T.PAD_PAGE,
            T.TOPBAR_H + T.BORDER_W + 8,
            width,
        )
        self._handle_resize_configure(event)

    def _client_screen_rect(self):
        try:
            overlay = self._click_overlay
            hwnd = overlay.top_hwnd(self) if overlay is not None else 0
            if hwnd:
                from ctypes import wintypes

                u = ctypes.windll.user32
                u.GetClientRect.argtypes = [
                    ctypes.c_void_p, ctypes.POINTER(wintypes.RECT),
                ]
                u.ClientToScreen.argtypes = [
                    ctypes.c_void_p, ctypes.POINTER(wintypes.POINT),
                ]
                cr = wintypes.RECT()
                pt = wintypes.POINT(0, 0)
                if u.GetClientRect(ctypes.c_void_p(hwnd), ctypes.byref(cr)):
                    if u.ClientToScreen(ctypes.c_void_p(hwnd), ctypes.byref(pt)):
                        if cr.right > 0 and cr.bottom > 0:
                            return (pt.x, pt.y, cr.right, cr.bottom)
        except Exception:
            pass
        try:
            return (
                self.winfo_rootx(), self.winfo_rooty(),
                max(1, self.winfo_width()), max(1, self.winfo_height()),
            )
        except Exception:
            return None

    def _handle_resize_configure(self, event) -> None:
        try:
            if not getattr(self, "_revealed", False):
                return
            if getattr(self, "_minimized", False):
                return
            if not self.winfo_exists() or self.state() == "iconic":
                return
            size = (int(event.width), int(event.height))
            if size[0] <= 50 or size[1] <= 50:
                return
            if self._live_resize_active:
                self._last_window_size = size
                self._schedule_live_resize_end()
                return
            if self._resize_preview_active:
                self._update_resize_preview()
                self._schedule_finish_resize()
                self._last_window_size = size
                return
            last = getattr(self, "_last_window_size", (0, 0))
            if last[0] > 0 and size != last:
                self._last_window_size = size
                page = self.stack.get(getattr(self, "_current", ""))
                if getattr(page, "fast_live_resize", False):
                    self._begin_live_resize()
                else:
                    self._begin_resize_preview()
            else:
                self._last_window_size = size
        except Exception:
            pass

    def _begin_live_resize(self) -> None:
        if self._live_resize_active:
            return
        self._live_resize_active = True
        overlay = self._click_overlay
        try:
            if overlay is not None and overlay.visible:
                overlay.hide()
        except Exception:
            pass
        try:
            self.stack.detach_inactive(getattr(self, "_current", "launch"))
        except Exception:
            pass
        self._schedule_live_resize_end()

    def _schedule_live_resize_end(self) -> None:
        try:
            if self._live_resize_job:
                self.after_cancel(self._live_resize_job)
        except Exception:
            pass
        try:
            self._live_resize_job = self.after(700, self._finish_live_resize)
        except Exception:
            self._finish_live_resize()

    def _finish_live_resize(self) -> None:
        self._live_resize_job = None
        if not self._live_resize_active:
            return
        self._live_resize_active = False
        try:
            if self.stack._detached:
                self.stack.remap_all(getattr(self, "_current", "launch"))
                self.update_idletasks()
        except Exception:
            pass
        self._schedule_resize_snapshot_refresh(200)

    def _begin_resize_preview(self) -> None:
        if self._resize_preview_active:
            return
        self._resize_preview_active = True
        overlay = self._click_overlay
        try:
            if overlay is not None:
                if overlay.visible:
                    overlay.hide()
                rect = self._client_screen_rect()
                if rect is not None and overlay.has_snapshot:
                    overlay.show_window_at(*rect)
        except Exception:
            pass
        for widget in (self.sidebar, self._topbar, self._topbar_rule, self.stack):
            try:
                widget.grid_remove()
            except Exception:
                pass
        self._schedule_finish_resize()

    def _update_resize_preview(self) -> None:
        overlay = self._click_overlay
        if overlay is None or not overlay.visible:
            return
        rect = self._client_screen_rect()
        if rect is not None:
            try:
                overlay.resize_to(*rect)
            except Exception:
                pass

    def _schedule_finish_resize(self) -> None:
        try:
            if self._resize_end_job:
                self.after_cancel(self._resize_end_job)
        except Exception:
            pass
        try:
            self._resize_end_job = self.after(50, self._finish_resize_preview)
        except Exception:
            self._finish_resize_preview()

    def _finish_resize_preview(self) -> None:
        self._resize_end_job = None
        if not self._resize_preview_active:
            return
        try:
            self.sidebar.grid(
                row=0, column=0, rowspan=4, sticky="nsw"
            )
            self._topbar.grid(
                row=0, column=1, sticky="ew",
                padx=T.PAD_PAGE, pady=(0, 0),
            )
            self._topbar_rule.grid(row=1, column=1, sticky="ew")
            try:
                self.stack.detach_inactive(getattr(self, "_current", "launch"))
            except Exception:
                pass
            self.stack.grid(
                row=3, column=1, sticky="nsew",
                padx=T.PAD_PAGE, pady=(16, 16),
            )
            self._last_window_size = (
                self.winfo_width(), self.winfo_height()
            )
            self.update_idletasks()
        except Exception:
            pass
        self._resize_preview_active = False
        overlay = self._click_overlay
        if overlay is not None and overlay.visible:
            try:
                overlay.hide()
            except Exception:
                pass
        self._schedule_remap_pages(700)
        self._schedule_resize_snapshot_refresh(220)

    def _schedule_remap_pages(self, delay_ms: int = 700) -> None:
        try:
            if self._remap_pages_job:
                self.after_cancel(self._remap_pages_job)
        except Exception:
            pass
        try:
            self._remap_pages_job = self.after(delay_ms, self._remap_pages_later)
        except Exception:
            pass

    def _remap_pages_later(self) -> None:
        self._remap_pages_job = None
        try:
            if self._resize_preview_active or self._live_resize_active:
                self._schedule_remap_pages(350)
                return
            if getattr(self, "_minimized", False):
                return
            try:
                if self.state() == "iconic":
                    return
            except Exception:
                pass
            if not self.stack._detached:
                return
            self.stack.remap_all(getattr(self, "_current", "launch"))
            self.update_idletasks()
            self._schedule_resize_snapshot_refresh(200)
        except Exception:
            pass

    def _schedule_resize_snapshot_refresh(self, delay_ms: int = 220) -> None:
        try:
            if self._resize_snapshot_job:
                self.after_cancel(self._resize_snapshot_job)
        except Exception:
            pass
        try:
            self._resize_snapshot_job = self.after(
                delay_ms, self._refresh_resize_snapshot
            )
        except Exception:
            pass

    def _refresh_resize_snapshot(self) -> None:
        self._resize_snapshot_job = None
        try:
            overlay = self._click_overlay
            if (
                overlay is None
                or overlay.visible
                or self._resize_preview_active
                or self._live_resize_active
            ):
                return
            if getattr(self, "_minimized", False):
                return
            if not self.winfo_exists() or self.state() == "iconic":
                return
            overlay.capture_snapshot(self)
        except Exception:
            pass

    def _apply_initial_geometry(self) -> int:
        """Set the final physical geometry once, before the window is mapped.

        Doing this up front avoids the visible resize + full repaint that made
        startup look laggy/ghosted when geometry was adjusted after showing.
        """
        try:
            scale = ctk.ScalingTracker.get_widget_scaling(self) or 1.0
            screen_w = self.winfo_screenwidth()
            screen_h = self.winfo_screenheight()
            width = min(int(1120 * scale), screen_w - 60)
            height = min(int(760 * scale), screen_h - 100)
            width = max(width, min(int(900 * scale), screen_w - 60))
            height = max(height, min(int(600 * scale), screen_h - 100))
            self.tk.call("wm", "geometry", self._w, f"{width}x{height}+30+30")
            return width
        except Exception:
            return 1120

    # ------------------------------------------------------------------ nav
    def _start_text(self, key: str) -> str:
        return f"用 {self._START_LABELS.get(key, key.upper())} 开始游戏"

    def navigate(self, key: str) -> None:
        if self.banner.winfo_manager():
            self.banner.hide()
        page = self.stack.show(key)
        self._current = key
        self.sidebar.set_active(key)
        self.page_title.configure(text=f"鸣潮启动器  /  {getattr(page, 'title', '')}")
        on_show = getattr(page, "on_show", None)
        if callable(on_show) and getattr(self, "_ui_ready", False):
            self.after(15, on_show)
        elif callable(on_show):
            on_show()
        if getattr(self, "_ui_ready", False):
            self._schedule_resize_snapshot_refresh(260)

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
    def notify(
        self,
        text: str,
        tone: str = "info",
        auto_hide_ms: int | None = None,
    ) -> None:
        self.banner.show(text, tone, auto_hide_ms=auto_hide_ms)

    def confirm_dialog(
        self,
        message: str,
        *,
        title: str = "",
        confirm_text: str = "确认",
        cancel_text: str = "取消",
        danger: bool = False,
    ) -> bool:
        """In-window modal confirmation (replaces messagebox.askyesno)."""
        self.suspend_click_overlay()
        overlay = FlatFrame(self, fg_color=T.BLACK, corner_radius=0)
        overlay.place(relx=0, rely=0, relwidth=1, relheight=1)
        overlay.lift()
        overlay.bind("<Button-1>", lambda _e: None)

        card = FlatFrame(
            overlay,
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
            FlatLabel(
                card,
                text=title,
                anchor="w",
                font=T.Fonts.section,
                text_color=T.BLACK,
            ).grid(row=row, column=0, padx=24, pady=(22, 8), sticky="ew")
            row += 1
        FlatLabel(
            card,
            text=message,
            anchor="w",
            justify="left",
            wraplength=460,
            font=T.Fonts.body,
            text_color=T.BLACK,
        ).grid(row=row, column=0, padx=24, pady=(0, 20), sticky="ew")
        row += 1

        buttons = FlatFrame(card, fg_color="transparent")
        buttons.grid(row=row, column=0, padx=24, pady=(0, 22), sticky="e")
        result = tk.BooleanVar(master=self, value=False)
        decided = tk.IntVar(master=self, value=0)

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

        try:
            self.wait_variable(decided)
            return bool(result.get())
        finally:
            try:
                overlay.destroy()
            except Exception:
                pass
            self.resume_click_overlay()

    def choose_add_source(self) -> str | None:
        """In-window chooser for Mod intake: files (+archives/exe) or folder."""
        self.suspend_click_overlay()
        overlay = FlatFrame(self, fg_color=T.BLACK, corner_radius=0)
        overlay.place(relx=0, rely=0, relwidth=1, relheight=1)
        overlay.lift()
        overlay.bind("<Button-1>", lambda _e: None)

        card = FlatFrame(
            overlay,
            width=560,
            fg_color=T.WHITE,
            border_width=T.BORDER_W,
            border_color=T.WHITE,
            corner_radius=0,
        )
        card.place(relx=0.5, rely=0.5, anchor="center")
        card.grid_columnconfigure(0, weight=1)

        FlatLabel(
            card,
            text="添加模组",
            anchor="w",
            font=T.Fonts.section,
            text_color=T.BLACK,
        ).grid(row=0, column=0, padx=24, pady=(22, 8), sticky="ew")
        FlatLabel(
            card,
            text=(
                "选择 Mod 压缩包 / 自解压 exe（zip、rar、7z、exe），"
                "或者选择 Mod 文件夹。安装流程与拖入窗口相同。"
            ),
            anchor="w",
            justify="left",
            wraplength=500,
            font=T.Fonts.body,
            text_color=T.BLACK,
        ).grid(row=1, column=0, padx=24, pady=(0, 20), sticky="ew")

        buttons = FlatFrame(card, fg_color="transparent")
        buttons.grid(row=2, column=0, padx=24, pady=(0, 22), sticky="e")
        result = tk.StringVar(master=self, value="")
        decided = tk.IntVar(master=self, value=0)

        def finish(choice: str) -> None:
            result.set(choice)
            decided.set(1)

        FlatButton(
            buttons,
            text="选择压缩包 / exe",
            width=172,
            height=40,
            variant="primary",
            command=lambda: finish("files"),
        ).grid(row=0, column=0, padx=(0, 8))
        FlatButton(
            buttons,
            text="选择文件夹",
            width=120,
            height=40,
            variant="secondary",
            command=lambda: finish("folder"),
        ).grid(row=0, column=1, padx=(0, 8))
        FlatButton(
            buttons,
            text="取消",
            width=84,
            height=40,
            variant="secondary",
            command=lambda: finish(""),
        ).grid(row=0, column=2)

        try:
            self.wait_variable(decided)
            return str(result.get()) or None
        finally:
            try:
                overlay.destroy()
            except Exception:
                pass
            self.resume_click_overlay()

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
        self.update_button.configure(text=label, command=command, state="normal")
        self.update_button.set_dot(True)
        self.update_button.grid()

    def hide_update_button(self) -> None:
        self.update_button.set_dot(False)
        self.update_button.grid_remove()

    def set_update_button_state(self, state: str, text: str) -> None:
        try:
            self.update_button.configure(state=state, text=text)
        except Exception:
            pass

    # ------------------------------------------------------------------ close
    def _close(self) -> None:
        try:
            for job_attr in (
                "_atomic_job", "_resize_end_job", "_live_resize_job",
                "_resize_snapshot_job", "_remap_pages_job",
            ):
                job = getattr(self, job_attr, None)
                if job:
                    try:
                        self.after_cancel(job)
                    except Exception:
                        pass
                    setattr(self, job_attr, None)
            if self._click_overlay is not None:
                self._click_overlay.hide()
            self.app.save_config()
        except Exception:
            pass
        self.destroy()
