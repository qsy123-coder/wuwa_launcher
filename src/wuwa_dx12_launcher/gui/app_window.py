"""Single-window SPA shell: sidebar + topbar + page stack."""

from __future__ import annotations

import tkinter as tk
from typing import TYPE_CHECKING, Callable

import customtkinter as ctk

from .. import APP_NAME, __version__
from ..core.diagnostics import get_logger
from ..core.errors import AppError
from . import theme as T
from .widgets import InlineBanner, show_error

if TYPE_CHECKING:
    from ..app import Application

NAV_ITEMS = (
    ("launch", "启动"),
    ("mods", "Mod 管理"),
    ("settings", "设置"),
    ("backup", "备份与回退"),
)


class Sidebar(ctk.CTkFrame):
    def __init__(
        self,
        master,
        items: tuple[tuple[str, str], ...],
        on_select: Callable[[str], None],
    ) -> None:
        super().__init__(
            master,
            width=T.SIDEBAR_W,
            corner_radius=0,
            fg_color=T.SURFACE,
            border_width=1,
            border_color=T.BORDER,
        )
        self.grid_propagate(False)
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)
        self._buttons: dict[str, ctk.CTkButton] = {}

        brand = ctk.CTkFrame(self, fg_color="transparent")
        brand.grid(row=0, column=0, sticky="ew", padx=16, pady=(18, 14))
        ctk.CTkLabel(
            brand,
            text="鸣潮启动器",
            anchor="w",
            font=T.Fonts.section,
            text_color=T.TEXT,
        ).grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(
            brand,
            text=f"v{__version__}",
            anchor="w",
            font=T.Fonts.small,
            text_color=T.TEXT_MUTED,
        ).grid(row=1, column=0, sticky="w")

        nav = ctk.CTkFrame(self, fg_color="transparent")
        nav.grid(row=1, column=0, sticky="new", padx=10, pady=4)
        nav.grid_columnconfigure(0, weight=1)
        for row, (key, label) in enumerate(items):
            button = ctk.CTkButton(
                nav,
                text=label,
                anchor="w",
                height=36,
                corner_radius=T.RADIUS_CONTROL,
                fg_color="transparent",
                hover_color=T.SURFACE_2,
                text_color=T.TEXT,
                font=T.Fonts.body,
                command=lambda k=key: on_select(k),
            )
            button.grid(row=row, column=0, sticky="ew", pady=2)
            self._buttons[key] = button

        hint = ctk.CTkLabel(
            self,
            text="把 Mod 拖进窗口即可安装",
            anchor="w",
            justify="left",
            wraplength=168,
            font=T.Fonts.small,
            text_color=T.TEXT_MUTED,
        )
        hint.grid(row=2, column=0, sticky="sw", padx=16, pady=(8, 14))

    def set_active(self, key: str) -> None:
        for name, button in self._buttons.items():
            active = name == key
            button.configure(
                fg_color=T.SURFACE_2 if active else "transparent",
                text_color=T.ACCENT if active else T.TEXT,
            )


class PageStack(ctk.CTkFrame):
    def __init__(self, master, window: "AppWindow") -> None:
        super().__init__(master, fg_color="transparent")
        self._window = window
        self._pages: dict[str, ctk.CTkFrame] = {}
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(0, weight=1)

    def get(self, key: str):
        return self._pages.get(key)

    def show(self, key: str):
        if key not in self._pages:
            page = self._create(key)
            page.grid(row=0, column=0, sticky="nsew")
            self._pages[key] = page
        page = self._pages[key]
        page.tkraise()
        on_show = getattr(page, "on_show", None)
        if callable(on_show):
            on_show()
        return page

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
        self.app = app
        self._log = get_logger()
        self._pages_step = 0
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")
        T.Fonts.init()

        self.title(f"{APP_NAME}  v{__version__}")
        self.geometry("1040x720")
        self.minsize(840, 560)
        self.configure(fg_color=T.BG)
        self.grid_columnconfigure(0, weight=0)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(2, weight=1)

        self.sidebar = Sidebar(self, NAV_ITEMS, on_select=self.navigate)
        self.sidebar.grid(row=0, column=0, rowspan=3, sticky="nsw")

        topbar = ctk.CTkFrame(self, height=T.TOPBAR_H, fg_color="transparent")
        topbar.grid(row=0, column=1, sticky="ew", padx=T.PAD_PAGE, pady=(14, 0))
        topbar.grid_columnconfigure(0, weight=1)
        topbar.grid_propagate(False)
        self.page_title = ctk.CTkLabel(
            topbar,
            text="",
            anchor="w",
            font=T.Fonts.title,
            text_color=T.TEXT,
        )
        self.page_title.grid(row=0, column=0, sticky="w")

        self.update_button = ctk.CTkButton(
            topbar,
            text="更新",
            width=110,
            height=32,
            command=lambda: None,
            **T.primary_button_kwargs(),
        )
        self.update_button.grid(row=0, column=1, sticky="e")
        self.update_button.grid_remove()

        self.banner = InlineBanner(self)
        self.banner.grid(
            row=1, column=1, sticky="ew", padx=T.PAD_PAGE, pady=(8, 0)
        )
        self.banner.grid_remove()

        self.stack = PageStack(self, self)
        self.stack.grid(
            row=2, column=1, sticky="nsew",
            padx=T.PAD_PAGE, pady=(12, T.PAD_PAGE),
        )

        self._setup_drop()
        self.protocol("WM_DELETE_WINDOW", self._close)
        self._current = "launch"
        self.navigate("launch")
        if app.startup_error:
            self.after(400, lambda: show_error(self, app.startup_error))
        self.after(60, self._fit_to_screen)

    def _fit_to_screen(self) -> None:
        """Clamp the physical window size to the screen work area (high DPI)."""
        try:
            self.update_idletasks()
            screen_w = self.winfo_screenwidth()
            screen_h = self.winfo_screenheight()
            width = min(max(self.winfo_reqwidth(), 960), screen_w - 60)
            height = min(max(self.winfo_reqheight(), 600), screen_h - 100)
            self.tk.call("wm", "geometry", self._w, f"{width}x{height}+30+30")
        except Exception:
            pass

    # ------------------------------------------------------------------ nav
    def _start_text(self, key: str) -> str:
        return f"用 {self._START_LABELS.get(key, key.upper())} 开始游戏"

    def navigate(self, key: str) -> None:
        page = self.stack.show(key)
        self._current = key
        self.sidebar.set_active(key)
        self.page_title.configure(text=getattr(page, "title", ""))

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
        overlay = ctk.CTkFrame(
            self, fg_color=("#c8ccd4", "#070a0e"), corner_radius=0
        )
        overlay.place(relx=0, rely=0, relwidth=1, relheight=1)
        overlay.lift()
        overlay.bind("<Button-1>", lambda _e: None)

        card = ctk.CTkFrame(
            overlay,
            width=480,
            fg_color=T.SURFACE,
            border_width=1,
            border_color=T.BORDER,
            corner_radius=T.RADIUS_CARD,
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
                text_color=T.TEXT,
            ).grid(row=row, column=0, padx=20, pady=(18, 6), sticky="ew")
            row += 1
        ctk.CTkLabel(
            card,
            text=message,
            anchor="w",
            justify="left",
            wraplength=420,
            font=T.Fonts.body,
            text_color=T.TEXT,
        ).grid(row=row, column=0, padx=20, pady=(0, 16), sticky="ew")
        row += 1

        buttons = ctk.CTkFrame(card, fg_color="transparent")
        buttons.grid(row=row, column=0, padx=20, pady=(0, 18), sticky="e")
        result = tk.BooleanVar(master=self, value=False)
        decided = tk.IntVar(master=self, value=0)

        def finish(ok: bool) -> None:
            result.set(ok)
            decided.set(1)

        ctk.CTkButton(
            buttons,
            text=cancel_text,
            width=88,
            height=34,
            command=lambda: finish(False),
            **T.secondary_button_kwargs(),
        ).grid(row=0, column=0, padx=(0, 8))
        confirm_kwargs = dict(T.primary_button_kwargs())
        if danger:
            confirm_kwargs.update(
                fg_color=T.DANGER,
                hover_color=T.DANGER,
                text_color=T.ACCENT_TEXT,
            )
        ctk.CTkButton(
            buttons,
            text=confirm_text,
            width=100,
            height=34,
            command=lambda: finish(True),
            **confirm_kwargs,
        ).grid(row=0, column=1)

        try:
            self.wait_variable(decided)
            return bool(result.get())
        finally:
            try:
                overlay.destroy()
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
        self.update_button.configure(text=label, command=command, state="normal")
        self.update_button.grid()

    def hide_update_button(self) -> None:
        self.update_button.grid_remove()

    # ------------------------------------------------------------------ close
    def _close(self) -> None:
        try:
            self.app.save_config()
        except Exception:
            pass
        self.destroy()
