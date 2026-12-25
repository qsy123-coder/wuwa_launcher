from __future__ import annotations

import tkinter as tk
from tkinter import messagebox
from typing import Callable, Sequence

import customtkinter as ctk

from ..core.errors import AppError
from . import theme as T


def _patch_ctk_scrollbar() -> None:
    """Remove CTkScrollbar._draw's nested update_idletasks().

    CustomTkinter 5.2.2 ends _draw with canvas.update_idletasks(), which
    recursively re-enters other scrollbar configure callbacks and turns every
    layout pass into hundreds of milliseconds.
    """
    try:
        from customtkinter.windows.widgets.core_widget_classes.ctk_base_class import (
            CTkBaseClass,
        )
        from customtkinter.windows.widgets.ctk_scrollbar import CTkScrollbar
    except Exception:
        return
    if getattr(CTkScrollbar, "_wuwa_patched_draw", False):
        return

    def _draw(self, no_color_updates=False):
        CTkBaseClass._draw(self, no_color_updates)
        corrected_start_value, corrected_end_value = (
            self._get_scrollbar_values_for_minimum_pixel_size()
        )
        requires_recoloring = self._draw_engine.draw_rounded_scrollbar(
            self._apply_widget_scaling(self._current_width),
            self._apply_widget_scaling(self._current_height),
            self._apply_widget_scaling(self._corner_radius),
            self._apply_widget_scaling(self._border_spacing),
            corrected_start_value,
            corrected_end_value,
            self._orientation,
        )
        if no_color_updates is False or requires_recoloring:
            if self._hover_state is True:
                self._canvas.itemconfig(
                    "scrollbar_parts",
                    fill=self._apply_appearance_mode(self._button_hover_color),
                    outline=self._apply_appearance_mode(self._button_hover_color),
                )
            else:
                self._canvas.itemconfig(
                    "scrollbar_parts",
                    fill=self._apply_appearance_mode(self._button_color),
                    outline=self._apply_appearance_mode(self._button_color),
                )
            if self._fg_color == "transparent":
                self._canvas.configure(
                    bg=self._apply_appearance_mode(self._bg_color)
                )
                self._canvas.itemconfig(
                    "border_parts",
                    fill=self._apply_appearance_mode(self._bg_color),
                    outline=self._apply_appearance_mode(self._bg_color),
                )
            else:
                self._canvas.configure(
                    bg=self._apply_appearance_mode(self._fg_color)
                )
                self._canvas.itemconfig(
                    "border_parts",
                    fill=self._apply_appearance_mode(self._fg_color),
                    outline=self._apply_appearance_mode(self._fg_color),
                )

    _draw.__name__ = "_draw"
    CTkScrollbar._draw = _draw
    CTkScrollbar._wuwa_patched_draw = True


_patch_ctk_scrollbar()

COLOR_OK = T.MINT
COLOR_WARN = T.OCHRE
COLOR_ERROR = T.PINK
COLOR_IDLE = T.BLACK

def make_threadsafe_post(widget, interval_ms: int = 25):
    """Return a callback poster that never calls Tk from a worker thread.

    Tkinter's after()/winfo_exists() from background threads can silently drop
    callbacks or deadlock; workers enqueue here and the Tk main thread drains.
    """
    import queue
    import threading

    pending: queue.Queue = queue.Queue()

    def post(callback) -> None:
        if threading.current_thread() is threading.main_thread():
            try:
                widget.after(0, callback)
            except Exception:
                pass
            return
        pending.put(callback)

    def drain() -> None:
        try:
            if not widget.winfo_exists():
                return
        except Exception:
            return
        while True:
            try:
                callback = pending.get_nowait()
            except queue.Empty:
                break
            try:
                callback()
            except Exception as exc:
                try:
                    from ..core.diagnostics import log_error

                    log_error("GUI 后台回调失败", exc)
                except Exception:
                    pass
        try:
            widget.after(interval_ms, drain)
        except Exception:
            pass

    try:
        widget.after(interval_ms, drain)
    except Exception:
        pass
    return post


_TONES = {
    "info": T.BLACK,
    "success": T.MINT,
    "warning": T.OCHRE,
    "error": T.PINK,
}


class FlatButton(ctk.CTkButton):
    """Flat button with invert-on-hover and pink-on-press states.

    variant:
      primary   black fill / white text, hover inverts to white / black
      secondary white fill / black text, hover inverts to black / white
      segment   borderless white cell; selected = black fill / white text
      nav       sidebar item on black; selected / hover = white fill / black text
    """

    def __init__(self, master, *args, variant: str | None = None, **kwargs) -> None:
        if variant is None:
            variant = "primary" if kwargs.get("fg_color") in {
                T.BLACK,
                T.ACCENT,
                T.PINK,
            } else "secondary"
        self._flat_variant = variant
        self._flat_hover = False
        self._flat_selected = False
        kwargs.setdefault("corner_radius", 0)
        if variant == "segment":
            kwargs.setdefault("border_width", 0)
            kwargs.setdefault("fg_color", T.WHITE)
            kwargs.setdefault("hover_color", T.BLACK)
            kwargs.setdefault("text_color", T.BLACK)
            kwargs.setdefault("border_color", T.BLACK)
        else:
            kwargs.setdefault("border_width", T.BORDER_W)
            kwargs.setdefault("border_color", T.BLACK)
            kwargs.setdefault("fg_color", T.WHITE)
            kwargs.setdefault("hover_color", T.BLACK)
            kwargs.setdefault("text_color", T.BLACK)
        kwargs.setdefault("font", getattr(T.Fonts, "button", None))
        if kwargs.get("font") is None:
            kwargs.pop("font", None)
        kwargs.setdefault(
            "text_color_disabled",
            T.WHITE if variant in {"primary", "nav"} else T.BLACK,
        )
        super().__init__(master, *args, **kwargs)
        self._apply_flat("normal")

    def _flat_colors(self, mode: str) -> tuple[str, str, str]:
        variant = self._flat_variant
        if variant == "primary":
            if mode == "hover":
                return T.WHITE, T.BLACK, T.BLACK
            if mode == "active":
                return T.PINK, T.WHITE, T.PINK
            return T.BLACK, T.WHITE, T.BLACK
        if variant == "nav":
            if mode == "active":
                return T.PINK, T.WHITE, T.PINK
            if self._flat_selected or mode == "hover":
                return T.WHITE, T.BLACK, T.WHITE
            return T.BLACK, T.WHITE, T.BLACK
        if variant == "segment":
            if mode == "active":
                return T.PINK, T.WHITE, T.PINK
            if self._flat_selected or mode == "hover":
                return T.BLACK, T.WHITE, T.BLACK
            return T.WHITE, T.BLACK, T.WHITE
        if mode == "hover":
            return T.BLACK, T.WHITE, T.BLACK
        if mode == "active":
            return T.PINK, T.WHITE, T.PINK
        return T.WHITE, T.BLACK, T.BLACK

    def _apply_flat(self, mode: str) -> None:
        try:
            bg, fg, border = self._flat_colors(mode)
            self.configure(
                fg_color=bg,
                hover_color=bg,
                text_color=fg,
                border_color=border,
            )
        except Exception:
            pass

    # Override CTkButton internal hover / click handlers.
    def _on_enter(self, event=None) -> None:
        if self._state != "disabled":
            self._flat_hover = True
            self._apply_flat("hover")

    def _on_leave(self, event=None) -> None:
        self._flat_hover = False
        self._apply_flat("normal")

    def _clicked(self, event=None) -> None:
        if self._state == "disabled":
            return
        # No delayed active/revert repaint: presenting one final state avoids
        # a one-frame button flash before the click's real result appears.
        if self._command is not None:
            self._command()

    def _flat_after_click(self) -> None:
        try:
            if not self.winfo_exists():
                return
        except Exception:
            return
        self._apply_flat("hover" if self._flat_hover else "normal")

    def set_selected(self, selected: bool) -> None:
        self._flat_selected = bool(selected)
        self._apply_flat("hover" if self._flat_hover else "normal")


class FlatSwitch(ctk.CTkFrame):
    """Square flat toggle switch (white track / black knob, on = black track)."""

    def __init__(
        self,
        master,
        variable: tk.BooleanVar | None = None,
        command: Callable[[], None] | None = None,
        **kwargs,
    ) -> None:
        kwargs.setdefault("width", 44)
        kwargs.setdefault("height", 24)
        kwargs.setdefault("fg_color", T.WHITE)
        kwargs.setdefault("border_width", T.BORDER_W)
        kwargs.setdefault("border_color", T.BLACK)
        kwargs.setdefault("corner_radius", 0)
        super().__init__(master, **kwargs)
        self.grid_propagate(False)
        self._var = variable if variable is not None else ctk.BooleanVar(value=False)
        self._command = command
        self._knob = ctk.CTkFrame(
            self, width=12, height=12, fg_color=T.BLACK,
            corner_radius=0, border_width=0,
        )
        self._knob.place(relx=0.18, rely=0.5, anchor="center", relwidth=0.30, relheight=0.56)
        for widget in (self, self._knob):
            widget.configure(cursor="hand2")
            widget.bind("<Button-1>", self._toggle)
            widget.bind("<Enter>", self._on_enter)
            widget.bind("<Leave>", self._on_leave)
        try:
            self._var.trace_add("write", lambda *_: self._refresh())
        except Exception:
            pass
        self._refresh()

    def _on_enter(self, _event=None) -> None:
        try:
            self.configure(border_color=T.PINK)
        except Exception:
            pass

    def _on_leave(self, _event=None) -> None:
        try:
            self.configure(border_color=T.BLACK)
        except Exception:
            pass

    def _toggle(self, _event=None) -> None:
        self._var.set(not bool(self._var.get()))
        self._refresh()
        if self._command is not None:
            self._command()

    def _refresh(self) -> None:
        try:
            on = bool(self._var.get())
            self.configure(fg_color=T.BLACK if on else T.WHITE)
            self._knob.configure(fg_color=T.WHITE if on else T.BLACK)
            self._knob.place_configure(relx=0.82 if on else 0.18)
        except Exception:
            pass

    def set(self, value: bool) -> None:
        self._var.set(bool(value))
        self._refresh()


class FlatSegmented(ctk.CTkFrame):
    """Segmented control built from flat cells (replaces CTkSegmentedButton)."""

    def __init__(
        self,
        master,
        values: Sequence[str],
        variable: tk.StringVar | None = None,
        command: Callable[[str], None] | None = None,
        **kwargs,
    ) -> None:
        kwargs.setdefault("fg_color", T.WHITE)
        kwargs.setdefault("border_width", T.BORDER_W)
        kwargs.setdefault("border_color", T.BLACK)
        kwargs.setdefault("corner_radius", 0)
        super().__init__(master, **kwargs)
        self._values = list(values)
        self._var = variable if variable is not None else ctk.StringVar(
            value=self._values[0] if self._values else ""
        )
        self._command = command
        self._buttons: dict[str, FlatButton] = {}
        self._state = "normal"
        self._rebuild()
        try:
            self._var.trace_add("write", lambda *_: self._sync())
        except Exception:
            pass
        self._sync()

    def _rebuild(self) -> None:
        for child in self.winfo_children():
            child.destroy()
        self._buttons.clear()
        for index, value in enumerate(self._values):
            button = FlatButton(
                self,
                text=value,
                variant="segment",
                height=34,
                width=72,
                font=getattr(T.Fonts, "button", None),
                command=lambda v=value: self._select(v),
            )
            if getattr(T.Fonts, "button", None) is None:
                button.configure(font=None)
            button.grid(row=0, column=index, sticky="ew")
            self.grid_columnconfigure(index, weight=1)
            self._buttons[value] = button
            if self._state == "disabled":
                button.configure(state="disabled")

    def _select(self, value: str) -> None:
        if self._state == "disabled":
            return
        self._var.set(value)
        if self._command is not None:
            self._command(value)

    def _sync(self) -> None:
        current = self._var.get()
        for value, button in self._buttons.items():
            selected = value == current
            if getattr(button, "_flat_selected", None) != selected:
                button.set_selected(selected)

    def set(self, value: str) -> None:
        self._var.set(value)
        self._sync()

    def configure(self, values=None, state=None, **kwargs) -> None:
        rebuild = False
        if values is not None:
            new_values = list(values)
            if new_values != self._values:
                self._values = new_values
                rebuild = True
        if state is not None:
            if state != self._state:
                self._state = state
                for button in self._buttons.values():
                    button.configure(state=state)
        if kwargs:
            super().configure(**kwargs)
        if rebuild:
            self._rebuild()
        self._sync()


class StatusCard(ctk.CTkFrame):
    """Environment status card: white block, 2px black border."""

    def __init__(
        self,
        master,
        title: str,
        fix_command: Callable[[], None] | None = None,
        **kwargs,
    ) -> None:
        kwargs.setdefault("corner_radius", 0)
        kwargs.setdefault("fg_color", T.WHITE)
        kwargs.setdefault("border_width", T.BORDER_W)
        kwargs.setdefault("border_color", T.BLACK)
        super().__init__(master, **kwargs)
        self.grid_columnconfigure(1, weight=1)
        self._fix_command = fix_command

        self.dot = ctk.CTkLabel(
            self,
            text="■",
            width=14,
            font=ctk.CTkFont(size=10, weight="bold"),
            text_color=T.BLACK,
        )
        self.dot.grid(row=0, column=0, rowspan=2, padx=(16, 8), pady=12, sticky="n")

        self.title_label = ctk.CTkLabel(
            self,
            text=title,
            anchor="w",
            font=T.Fonts.label,
            text_color=T.BLACK,
        )
        self.title_label.grid(row=0, column=1, sticky="ew", pady=(12, 0))

        self.detail_label = ctk.CTkLabel(
            self,
            text="—",
            anchor="w",
            justify="left",
            wraplength=320,
            font=T.Fonts.small,
            text_color=T.BLACK,
        )
        self.detail_label.grid(row=1, column=1, sticky="ew", pady=(2, 12))

        self.fix_button = FlatButton(
            self,
            text="修复",
            width=64,
            height=30,
            variant="secondary",
            font=T.Fonts.small,
            command=self._on_fix,
        )
        self.fix_button.grid(row=0, column=2, rowspan=2, padx=(8, 14))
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
        color = T.MINT if ok else (T.OCHRE if warn else T.PINK)
        self.dot.configure(text_color=color)
        self.detail_label.configure(text=detail)
        command = fix_command or self._fix_command
        if fix_text and command:
            self.fix_button.configure(text=fix_text, command=command)
            self.fix_button.grid()
        else:
            self.fix_button.grid_remove()

    def set_idle(self, detail: str = "—") -> None:
        self.dot.configure(text_color=T.BLACK)
        self.detail_label.configure(text=detail)
        self.fix_button.grid_remove()


class InlineBanner(ctk.CTkFrame):
    """Flat notification banner inside the window (no dialog).

    With ``overlay=True`` the banner is placed on top of the page area instead
    of occupying a grid row, so showing/hiding it never reflows the pages.
    """

    def __init__(self, master, overlay: bool = False, **kwargs) -> None:
        kwargs.setdefault("corner_radius", 0)
        kwargs.setdefault("fg_color", T.WHITE)
        kwargs.setdefault("border_width", T.BORDER_W)
        kwargs.setdefault("border_color", T.BLACK)
        super().__init__(master, **kwargs)
        self.grid_columnconfigure(1, weight=1)
        self._hide_job: str | None = None
        self._text = ""
        self._overlay = overlay
        self._overlay_geometry = (0, 0, 400)
        self.managed_externally = False
        self.on_hide = None

        self.dot = ctk.CTkLabel(
            self,
            text="■",
            width=16,
            font=T.Fonts.small,
            text_color=T.BLACK,
        )
        self.dot.grid(row=0, column=0, padx=(14, 8), pady=10)

        self.label = ctk.CTkLabel(
            self,
            text="",
            anchor="w",
            justify="left",
            font=T.Fonts.body,
            text_color=T.BLACK,
        )
        self.label.grid(row=0, column=1, sticky="ew", pady=10)

        self.close_button = FlatButton(
            self,
            text="×",
            width=30,
            height=30,
            variant="secondary",
            font=T.Fonts.small,
            command=self.hide,
        )
        self.close_button.grid(row=0, column=2, padx=(6, 10), pady=6)
        self.bind("<Configure>", self._on_resize)
        if self._overlay:
            self.place_forget()
        else:
            self.grid_remove()

    def set_overlay_geometry(self, x: int, y: int, width: int) -> None:
        self._overlay_geometry = (x, y, max(200, width))
        if self._overlay:
            try:
                if self.winfo_manager() == "place":
                    self.place_configure(x=x, y=y, width=max(200, width))
            except Exception:
                pass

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
            logical_width = max(200.0, physical_width / scale - 100)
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
        self.dot.configure(text_color=_TONES.get(tone, T.BLACK))
        self.label.configure(text=text)
        if self.managed_externally:
            pass
        elif self._overlay:
            x, y, width = self._overlay_geometry
            self.place(x=x, y=y, width=max(200, width))
            self.lift()
        else:
            self.grid()
        self.after_idle(self._layout)
        if auto_hide_ms:
            self._hide_job = self.after(auto_hide_ms, self.hide)

    def hide(self) -> None:
        self._hide_job = None
        try:
            if not self.managed_externally:
                if self._overlay:
                    self.place_forget()
                else:
                    self.grid_remove()
        except Exception:
            pass
        hook = getattr(self, "on_hide", None)
        if callable(hook):
            try:
                hook()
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
    """Show an in-window notification."""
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

    app = getattr(parent, "app", None)
    host = getattr(app, "gui_window", None) or parent.winfo_toplevel()
    try:
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        user32.SetWindowPos.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            ctypes.c_uint,
        ]
        user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
        user32.SetWindowLongPtrW.argtypes = [
            wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t,
        ]
    except Exception:
        user32 = None

    def _fh(widget):
        try:
            value = widget.tk.call("wm", "frame", widget._w)
            return int(value, 0) if isinstance(value, str) else int(value)
        except Exception:
            return 0

    top = tk.Toplevel(host)
    top.withdraw()
    top.title("")
    top.overrideredirect(True)
    top.configure(bg=T.BLACK)
    try:
        if user32 is not None:
            owner = _fh(host)
            own = _fh(top)
            if owner and own:
                user32.SetWindowLongPtrW(own, -8, owner)
    except Exception:
        pass
    try:
        x, y = host.winfo_rootx(), host.winfo_rooty()
        w, h = host.winfo_width(), host.winfo_height()
    except Exception:
        x = y = 0
        w, h = 800, 600
    top.geometry(f"{w}x{h}+{x}+{y}")

    card = ctk.CTkFrame(
        top,
        width=640,
        fg_color=T.WHITE,
        border_width=T.BORDER_W,
        border_color=T.WHITE,
        corner_radius=0,
    )
    card.place(relx=0.5, rely=0.5, anchor="center")
    card.grid_rowconfigure(1, weight=1)
    card.grid_columnconfigure(0, weight=1)

    ctk.CTkLabel(
        card,
        text=title,
        anchor="w",
        font=T.Fonts.section,
        text_color=T.BLACK,
    ).grid(row=0, column=0, padx=20, pady=(18, 8), sticky="ew")

    list_frame = ctk.CTkScrollableFrame(card, fg_color=T.WHITE, width=600, height=320)
    list_frame.grid(row=1, column=0, padx=14, pady=4, sticky="nsew")
    list_frame.grid_columnconfigure(0, weight=1)

    selected = tk.IntVar(master=top, value=1)
    done = tk.IntVar(master=top, value=0)
    for index, item in enumerate(choices, start=1):
        ctk.CTkRadioButton(
            list_frame,
            text=labeler(item),
            variable=selected,
            value=index,
            anchor="w",
            font=T.Fonts.body,
            text_color=T.BLACK,
            fg_color=T.PINK,
            hover_color=T.PINK,
            border_color=T.BLACK,
            corner_radius=0,
            radiobutton_width=18,
            radiobutton_height=18,
            border_width_unchecked=2,
            border_width_checked=2,
        ).grid(row=index - 1, column=0, padx=8, pady=6, sticky="ew")

    footer = ctk.CTkFrame(card, fg_color="transparent")
    footer.grid(row=2, column=0, padx=20, pady=(8, 18), sticky="ew")
    footer.grid_columnconfigure(0, weight=1)

    def cancel() -> None:
        done.set(-1)

    def accept() -> None:
        done.set(int(selected.get()))

    FlatButton(
        footer, text="取消", width=96, height=38, variant="secondary", command=cancel,
    ).grid(row=0, column=1, padx=(8, 0))
    FlatButton(
        footer, text="选择", width=96, height=38, variant="primary", command=accept,
    ).grid(row=0, column=2, padx=(8, 0))

    top.deiconify()
    try:
        if user32 is not None:
            user32.SetWindowPos(_fh(top), 0, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)
    except Exception:
        pass

    result: object | None = None
    try:
        top.wait_variable(done)
        picked = int(done.get())
        if picked > 0:
            result = choices[picked - 1]
    finally:
        try:
            top.destroy()
        except Exception:
            pass
    return result
