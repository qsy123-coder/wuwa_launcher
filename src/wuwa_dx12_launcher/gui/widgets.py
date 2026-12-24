from __future__ import annotations

import tkinter as tk
from tkinter import messagebox
from typing import Callable, Sequence

import customtkinter as ctk

from ..core.errors import AppError
from . import theme as T

COLOR_OK = "#4ade80"
COLOR_WARN = "#fbbf24"
COLOR_ERROR = "#f87171"
COLOR_IDLE = "#6b7280"

_TONES = {
    "info": T.ACCENT,
    "success": T.SUCCESS,
    "warning": T.WARNING,
    "error": T.DANGER,
}


class StatusCard(ctk.CTkFrame):
    """Compact environment status row with an optional fix action."""

    def __init__(
        self,
        master,
        title: str,
        fix_command: Callable[[], None] | None = None,
        **kwargs,
    ) -> None:
        kwargs.setdefault("corner_radius", T.RADIUS_CARD)
        kwargs.setdefault("fg_color", T.SURFACE)
        kwargs.setdefault("border_width", 1)
        kwargs.setdefault("border_color", T.BORDER)
        super().__init__(master, **kwargs)
        self.grid_columnconfigure(1, weight=1)
        self._fix_command = fix_command

        self.dot = ctk.CTkLabel(
            self,
            text="●",
            width=18,
            font=ctk.CTkFont(size=14, weight="bold"),
            text_color=T.IDLE,
        )
        self.dot.grid(row=0, column=0, rowspan=2, padx=(14, 6), pady=10, sticky="n")

        self.title_label = ctk.CTkLabel(
            self,
            text=title,
            anchor="w",
            font=T.Fonts.body,
            text_color=T.TEXT,
        )
        self.title_label.grid(row=0, column=1, sticky="ew", pady=(10, 0))

        self.detail_label = ctk.CTkLabel(
            self,
            text="—",
            anchor="w",
            justify="left",
            wraplength=320,
            font=T.Fonts.small,
            text_color=T.TEXT_MUTED,
        )
        self.detail_label.grid(row=1, column=1, sticky="ew", pady=(0, 10))

        self.fix_button = ctk.CTkButton(
            self,
            text="修复",
            width=64,
            height=28,
            command=self._on_fix,
            **T.secondary_button_kwargs(),
        )
        self.fix_button.grid(row=0, column=2, rowspan=2, padx=(8, 12))
        self.fix_button.grid_remove()

    def _on_fix(self) -> None:
        if self._fix_command:
            self._fix_command()

    def set(
        self,
        ok: bool,
        detail: str,
        fix_text: str | None = None,
        fix_command: Callable[[], None] | None = None,
        warn: bool = False,
    ) -> None:
        color = T.SUCCESS if ok else (T.WARNING if warn else T.DANGER)
        self.dot.configure(text_color=color)
        self.detail_label.configure(text=detail)
        command = fix_command or self._fix_command
        if fix_text and command:
            self.fix_button.configure(text=fix_text, command=command)
            self.fix_button.grid()
        else:
            self.fix_button.grid_remove()

    def set_idle(self, detail: str = "—") -> None:
        self.dot.configure(text_color=T.IDLE)
        self.detail_label.configure(text=detail)
        self.fix_button.grid_remove()


class InlineBanner(ctk.CTkFrame):
    """Single-line (wrapping) notification inside the window, no dialog."""

    def __init__(self, master, **kwargs) -> None:
        kwargs.setdefault("corner_radius", T.RADIUS_CONTROL)
        kwargs.setdefault("fg_color", T.SURFACE)
        kwargs.setdefault("border_width", 1)
        kwargs.setdefault("border_color", T.BORDER)
        super().__init__(master, **kwargs)
        self.grid_columnconfigure(1, weight=1)
        self._hide_job: str | None = None
        self._text = ""

        self.dot = ctk.CTkLabel(
            self,
            text="●",
            width=16,
            font=T.Fonts.small,
            text_color=T.ACCENT,
        )
        self.dot.grid(row=0, column=0, padx=(12, 6), pady=8)

        self.label = ctk.CTkLabel(
            self,
            text="",
            anchor="w",
            justify="left",
            font=T.Fonts.body,
            text_color=T.TEXT,
        )
        self.label.grid(row=0, column=1, sticky="ew", pady=8)

        self.close_button = ctk.CTkButton(
            self,
            text="×",
            width=28,
            height=28,
            command=self.hide,
            **T.ghost_button_kwargs(),
        )
        self.close_button.grid(row=0, column=2, padx=(4, 8), pady=4)
        self.bind("<Configure>", self._on_resize)
        self.grid_remove()

    def _on_resize(self, event) -> None:
        self._layout()

    def _layout(self) -> None:
        if not self._text:
            return
        try:
            scale = ctk.ScalingTracker.get_widget_scaling(self) or 1.0
            physical_width = self.winfo_width()
            if physical_width <= 100:
                physical_width = int(self.master.winfo_width() * scale) if self.master else 800
            logical_width = max(200.0, physical_width / scale - 80)
            font = self.label._font
            lines = 0
            for paragraph in self._text.split("\n") or [""]:
                current = ""
                count = 1
                for char in paragraph:
                    if font.measure(current + char) > logical_width and current:
                        count += 1
                        current = char
                    else:
                        current += char
                lines += count
            line_height = font.metrics("linespace") + 4
            self.label.configure(
                wraplength=int(logical_width),
                height=int(lines * line_height),
            )
        except Exception:
            pass

    def show(
        self,
        text: str,
        tone: str = "info",
        auto_hide_ms: int | None = None,
    ) -> None:
        if self._hide_job is not None:
            try:
                self.after_cancel(self._hide_job)
            except Exception:
                pass
            self._hide_job = None
        self._text = text
        self.dot.configure(text_color=_TONES.get(tone, T.ACCENT))
        self.label.configure(text=text)
        self.grid()
        self.after_idle(self._layout)
        if auto_hide_ms:
            self._hide_job = self.after(auto_hide_ms, self.hide)

    def hide(self) -> None:
        self._hide_job = None
        try:
            self.grid_remove()
        except Exception:
            pass


def _find_host(parent):
    """Walk up to the window that owns the in-window notification area."""
    candidates = []
    try:
        candidates.append(parent.winfo_toplevel())
    except Exception:
        pass
    candidates.append(parent)
    app = getattr(parent, "app", None)
    if app is not None:
        candidates.append(getattr(app, "gui_window", None))
    for candidate in candidates:
        if candidate is not None and callable(getattr(candidate, "notify", None)):
            return candidate
    return None


def _notify(
    parent,
    text: str,
    tone: str,
    *,
    title: str = "",
    auto_hide_ms: int | None = None,
) -> bool:
    host = _find_host(parent)
    if host is None:
        return False
    if title and title not in {"提示", "警告", "启动器错误"}:
        text = f"{title}：{text}"
    try:
        host.notify(text, tone, auto_hide_ms=auto_hide_ms)
    except Exception:
        return False
    return True


def notify(parent, text: str, tone: str = "info", title: str = "") -> None:
    """Show an in-window notification; falls back to a banner-less no-op."""
    _notify(parent, text, tone, title=title, auto_hide_ms=None if tone == "error" else 5000)


def show_error(parent, error: Exception | str, title: str = "启动器错误") -> None:
    if isinstance(error, AppError):
        text = f"[{error.code}] {error.message}"
        if error.hint:
            text += f"\n处理：{error.hint}"
        if error.detail:
            text += f"\n详情：{error.detail[:800]}"
    else:
        text = str(error)
    if _notify(parent, text, "error", title=title, auto_hide_ms=None):
        return
    messagebox.showerror(title, text, parent=parent)


def show_info(parent, message: str, title: str = "提示") -> None:
    if _notify(parent, message, "info", title=title, auto_hide_ms=5000):
        return
    messagebox.showinfo(title, message, parent=parent)


def show_warning(parent, message: str, title: str = "警告") -> None:
    if _notify(parent, message, "warning", title=title, auto_hide_ms=None):
        return
    messagebox.showwarning(title, message, parent=parent)


def ask_confirm(
    parent,
    title: str,
    message: str,
    confirm_text: str = "确认",
    cancel_text: str = "取消",
    danger: bool = False,
) -> bool:
    host = _find_host(parent)
    if host is not None and callable(getattr(host, "confirm_dialog", None)):
        return bool(
            host.confirm_dialog(
                message,
                title=title,
                confirm_text=confirm_text,
                cancel_text=cancel_text,
                danger=danger,
            )
        )
    return bool(messagebox.askyesno(title, message, parent=parent))


def choose_from_list(
    parent,
    title: str,
    items: Sequence,
    labeler: Callable[[object], str] = str,
    width: int = 760,
    height: int = 420,
) -> object | None:
    """Pick one item in an in-window modal overlay (no extra Toplevel)."""
    choices = list(items)
    if not choices:
        return None
    if len(choices) == 1:
        return choices[0]

    host = parent.winfo_toplevel()
    overlay = ctk.CTkFrame(host, fg_color=("#c8ccd4", "#070a0e"), corner_radius=0)
    overlay.place(relx=0, rely=0, relwidth=1, relheight=1)
    overlay.lift()
    overlay.grid_rowconfigure(1, weight=1)
    overlay.grid_columnconfigure(1, weight=1)

    card = ctk.CTkFrame(
        overlay,
        fg_color=T.SURFACE,
        border_width=1,
        border_color=T.BORDER,
        corner_radius=T.RADIUS_CARD,
    )
    card.grid(row=1, column=1, padx=40, pady=40, sticky="nsew")
    card.grid_rowconfigure(1, weight=1)
    card.grid_columnconfigure(0, weight=1)

    ctk.CTkLabel(
        card,
        text=title,
        anchor="w",
        font=T.Fonts.section,
        text_color=T.TEXT,
    ).grid(row=0, column=0, padx=18, pady=(16, 8), sticky="ew")

    list_frame = ctk.CTkScrollableFrame(card, fg_color="transparent")
    list_frame.grid(row=1, column=0, padx=12, pady=4, sticky="nsew")
    list_frame.grid_columnconfigure(0, weight=1)

    selected = tk.IntVar(master=host, value=1)
    done = tk.IntVar(master=host, value=0)
    for index, item in enumerate(choices, start=1):
        ctk.CTkRadioButton(
            list_frame,
            text=labeler(item),
            variable=selected,
            value=index,
            anchor="w",
            font=T.Fonts.body,
            text_color=T.TEXT,
            fg_color=T.ACCENT,
            hover_color=T.ACCENT_HOVER,
        ).grid(row=index - 1, column=0, padx=8, pady=5, sticky="ew")

    footer = ctk.CTkFrame(card, fg_color="transparent")
    footer.grid(row=2, column=0, padx=18, pady=(8, 16), sticky="ew")
    footer.grid_columnconfigure(0, weight=1)

    def cancel() -> None:
        done.set(-1)

    def accept() -> None:
        done.set(int(selected.get()))

    ctk.CTkButton(
        footer, text="取消", width=90, height=34, command=cancel,
        **T.secondary_button_kwargs(),
    ).grid(row=0, column=1, padx=(8, 0))
    ctk.CTkButton(
        footer, text="选择", width=90, height=34, command=accept,
        **T.primary_button_kwargs(),
    ).grid(row=0, column=2, padx=(8, 0))

    result: object | None = None
    try:
        host.wait_variable(done)
        picked = int(done.get())
        if picked > 0:
            result = choices[picked - 1]
    finally:
        try:
            overlay.destroy()
        except Exception:
            pass
    return result
