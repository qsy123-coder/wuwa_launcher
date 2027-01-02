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


class FlatButton(tk.Canvas):
    """Flat button drawn in one Canvas widget (replaces heavy CTkButton).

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
        self._state = "normal"
        self._text = str(kwargs.pop("text", ""))
        self._command = kwargs.pop("command", None)
        self._font = kwargs.pop("font", getattr(T.Fonts, "button", None))
        self._anchor = kwargs.pop("anchor", "center")
        self._dot = bool(kwargs.pop("dot", False))
        self._atomic = bool(kwargs.pop("atomic", True))
        self._border_width = int(kwargs.pop("border_width", T.BORDER_W) or 0)
        if variant == "segment":
            self._border_width = 0
        if variant == "primary":
            default_bg, default_fg, default_border = T.BLACK, T.WHITE, T.BLACK
        elif variant == "nav":
            default_bg, default_fg, default_border = T.BLACK, T.WHITE, T.WHITE
        else:
            default_bg, default_fg, default_border = T.WHITE, T.BLACK, T.BLACK
        self._base_bg = kwargs.pop("fg_color", default_bg)
        self._base_fg = kwargs.pop("text_color", default_fg)
        self._base_border = kwargs.pop("border_color", default_border)
        self._text_color_disabled = kwargs.pop(
            "text_color_disabled",
            T.WHITE if variant in {"primary", "nav"} else T.BLACK,
        )
        width = int(kwargs.pop("width", 72) or 72)
        height = int(kwargs.pop("height", 34) or 34)
        state = kwargs.pop("state", "normal")
        self._state = state if state in {"normal", "disabled"} else "normal"
        kwargs.pop("corner_radius", None)
        kwargs.pop("hover_color", None)
        kwargs.pop("border_spacing", None)
        kwargs.pop("bg_color", None)
        parent_bg = _resolve_bg(master, None)
        super().__init__(
            master,
            width=max(1, width),
            height=max(1, height),
            bg=parent_bg,
            bd=0,
            highlightthickness=0,
            cursor=kwargs.pop("cursor", "hand2"),
        )
        self._canvas = self
        self._bg_item = self.create_rectangle(0, 0, width, height, outline="")
        self._text_item = self.create_text(0, 0, text=self._text)
        self._dot_item = self.create_oval(
            0, 0, 0, 0, outline="", state="hidden"
        )
        self.bind("<Configure>", self._on_configure)
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", self._clicked)
        self._draw()

    def _flat_colors(self, mode: str) -> tuple[str, str, str]:
        variant = self._flat_variant
        if variant == "primary":
            if mode == "hover":
                return T.WHITE, T.BLACK, T.BLACK
            if mode == "active":
                return T.PINK, T.WHITE, T.PINK
            return (
                getattr(self, "_base_bg", T.BLACK),
                getattr(self, "_base_fg", T.WHITE),
                getattr(self, "_base_border", T.BLACK),
            )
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
        return (
            getattr(self, "_base_bg", T.WHITE),
            getattr(self, "_base_fg", T.BLACK),
            getattr(self, "_base_border", T.BLACK),
        )

    def _draw(self) -> None:
        try:
            width = max(1, int(self.winfo_width()))
            height = max(1, int(self.winfo_height()))
            if width <= 1 or height <= 1:
                try:
                    width = int(self.cget("width"))
                    height = int(self.cget("height"))
                except Exception:
                    pass
            mode = "hover" if self._flat_hover else "normal"
            bg, fg, border = self._flat_colors(mode)
            if self._state == "disabled":
                fg = self._text_color_disabled
            bw = self._border_width
            if self._flat_variant == "segment" and not self._flat_selected and not self._flat_hover:
                bg, fg, border = T.WHITE, T.BLACK, T.WHITE
            self.itemconfigure(
                self._bg_item,
                fill=bg,
                outline=border if bw > 0 else bg,
                width=bw if bw > 0 else 1,
            )
            inset = max(1, bw // 2)
            self.coords(
                self._bg_item,
                inset, inset, width - inset, height - inset,
            )
            anchor = self._anchor
            if anchor in ("w", "nw", "sw"):
                x = 18 if self._flat_variant == "nav" else 8
            elif anchor in ("e", "ne", "se"):
                x = width - 8
            else:
                x = width / 2.0
            y = height / 2.0
            self.itemconfigure(
                self._text_item,
                text=self._text,
                fill=fg,
                font=self._font,
                anchor=self._anchor,
            )
            self.coords(self._text_item, x, y)
            dot = getattr(self, "_dot_item", None)
            if dot is not None:
                if getattr(self, "_dot", False):
                    radius = 4
                    cx = width - 8
                    cy = 8
                    self.coords(
                        dot, cx - radius, cy - radius, cx + radius, cy + radius
                    )
                    self.itemconfigure(
                        dot,
                        fill=T.PINK,
                        outline=bg,
                        width=1,
                        state="normal",
                    )
                else:
                    self.itemconfigure(dot, state="hidden")
        except Exception:
            pass

    def _on_configure(self, _event=None) -> None:
        self._draw()

    def _apply_flat(self, mode: str) -> None:
        self._draw()

    def _on_enter(self, event=None) -> None:
        if self._state != "disabled":
            self._flat_hover = True
            self._draw()

    def _on_leave(self, event=None) -> None:
        self._flat_hover = False
        self._draw()

    def _clicked(self, event=None) -> None:
        if self._state == "disabled":
            return
        if self._command is not None:
            self._command()

    def invoke(self) -> None:
        self._clicked()

    def _flat_after_click(self) -> None:
        self._draw()

    def set_selected(self, selected: bool) -> None:
        selected = bool(selected)
        if self._flat_selected == selected:
            return
        self._flat_selected = selected
        self._draw()

    def set_dot(self, visible: bool) -> None:
        """Show or hide the red notification dot in the top-right corner."""
        visible = bool(visible)
        if bool(getattr(self, "_dot", False)) == visible:
            return
        self._dot = visible
        self._draw()

    @property
    def has_dot(self) -> bool:
        return bool(getattr(self, "_dot", False))

    def configure(self, cnf=None, **kwargs):
        if isinstance(cnf, dict):
            merged = dict(cnf)
            merged.update(kwargs)
            kwargs = merged
            cnf = None
        dirty = False
        resize = False
        if "text" in kwargs:
            self._text = str(kwargs.pop("text") or "")
            dirty = True
        if "state" in kwargs:
            state = kwargs.pop("state")
            self._state = state if state in {"normal", "disabled"} else "normal"
            dirty = True
        if "command" in kwargs:
            self._command = kwargs.pop("command")
        if "font" in kwargs:
            font = kwargs.pop("font")
            self._font = font if font is not None else getattr(T.Fonts, "button", None)
            dirty = True
        if "anchor" in kwargs:
            self._anchor = kwargs.pop("anchor")
            dirty = True
        if "fg_color" in kwargs:
            value = kwargs.pop("fg_color")
            if value:
                self._base_bg = value
                dirty = True
        if "text_color" in kwargs:
            value = kwargs.pop("text_color")
            if value:
                self._base_fg = value
                dirty = True
        if "border_color" in kwargs:
            value = kwargs.pop("border_color")
            if value:
                self._base_border = value
                dirty = True
        if "border_width" in kwargs:
            self._border_width = int(kwargs.pop("border_width") or 0)
            dirty = True
        if "width" in kwargs:
            width = int(kwargs.pop("width") or 1)
            tk.Canvas.configure(self, width=max(1, width))
            resize = True
        if "height" in kwargs:
            height = int(kwargs.pop("height") or 1)
            tk.Canvas.configure(self, height=max(1, height))
            resize = True
        kwargs.pop("corner_radius", None)
        kwargs.pop("hover_color", None)
        kwargs.pop("border_spacing", None)
        kwargs.pop("text_color_disabled", None)
        if kwargs:
            try:
                super().configure(cnf, **kwargs)
            except Exception:
                pass
        if dirty or resize:
            self._draw()
        return None

    config = configure

    def cget(self, key):
        if key == "text":
            return self._text
        if key == "state":
            return self._state
        if key == "font":
            return self._font
        if key == "width":
            return self._width_if_requested()
        if key == "height":
            return self._height_if_requested()
        try:
            return super().cget(key)
        except Exception:
            return ""

    def _width_if_requested(self):
        try:
            return int(tk.Canvas.cget(self, "width"))
        except Exception:
            return 0

    def _height_if_requested(self):
        try:
            return int(tk.Canvas.cget(self, "height"))
        except Exception:
            return 0


class FlatSwitch(tk.Canvas):
    """Square flat toggle switch drawn in one Canvas (no CTk child windows)."""

    def __init__(
        self,
        master,
        variable: tk.BooleanVar | None = None,
        command: Callable[[], None] | None = None,
        **kwargs,
    ) -> None:
        width = int(kwargs.pop("width", 44) or 44)
        height = int(kwargs.pop("height", 24) or 24)
        self._var = variable if variable is not None else ctk.BooleanVar(value=False)
        self._command = command
        self._fg_color = kwargs.pop("fg_color", T.WHITE) or T.WHITE
        self._border_color = kwargs.pop("border_color", T.BLACK) or T.BLACK
        self._border_width = int(kwargs.pop("border_width", T.BORDER_W) or 0)
        self._state = kwargs.pop("state", "normal")
        self._hover = False
        kwargs.pop("corner_radius", None)
        kwargs.pop("bg_color", None)
        parent_bg = _resolve_bg(master, None)
        super().__init__(
            master,
            width=width,
            height=height,
            bg=parent_bg,
            bd=0,
            highlightthickness=0,
            cursor="hand2",
            takefocus=0,
        )
        self._track_item = self.create_rectangle(0, 0, width, height)
        self._knob_item = self.create_rectangle(0, 0, 0, 0)
        self.bind("<Configure>", lambda _e: self._refresh())
        self.bind("<Button-1>", self._toggle)
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        try:
            self._var.trace_add("write", lambda *_: self._refresh())
        except Exception:
            pass
        self._refresh()

    def _on_enter(self, _event=None) -> None:
        if self._state != "disabled":
            self._hover = True
            self._refresh()

    def _on_leave(self, _event=None) -> None:
        self._hover = False
        self._refresh()

    def _toggle(self, _event=None) -> None:
        if self._state == "disabled":
            return
        self._var.set(not bool(self._var.get()))
        self._refresh()
        if self._command is not None:
            self._command()

    def _refresh(self) -> None:
        try:
            width = int(self.winfo_width())
            height = int(self.winfo_height())
            if width <= 1 or height <= 1:
                width = int(self.cget("width"))
                height = int(self.cget("height"))
            on = bool(self._var.get())
            border = T.PINK if self._hover else self._border_color
            inset = max(1, self._border_width // 2)
            self.coords(self._track_item, inset, inset, width - inset, height - inset)
            self.itemconfigure(
                self._track_item,
                fill=T.BLACK if on else self._fg_color,
                outline=border,
                width=max(0, self._border_width),
            )
            knob_w = max(4, round(width * 0.30))
            knob_h = max(4, round(height * 0.56))
            center_x = width * (0.82 if on else 0.18)
            center_y = height / 2.0
            self.coords(
                self._knob_item,
                round(center_x - knob_w / 2),
                round(center_y - knob_h / 2),
                round(center_x + knob_w / 2),
                round(center_y + knob_h / 2),
            )
            self.itemconfigure(
                self._knob_item,
                fill=T.WHITE if on else T.BLACK,
                outline=T.WHITE if on else T.BLACK,
            )
        except Exception:
            pass

    def configure(self, cnf=None, **kwargs):
        if isinstance(cnf, dict):
            merged = dict(cnf)
            merged.update(kwargs)
            kwargs = merged
            cnf = None
        dirty = False
        if "fg_color" in kwargs:
            value = kwargs.pop("fg_color")
            if value:
                self._fg_color = value
                dirty = True
        if "border_color" in kwargs:
            value = kwargs.pop("border_color")
            if value:
                self._border_color = value
                dirty = True
        if "border_width" in kwargs:
            self._border_width = int(kwargs.pop("border_width") or 0)
            dirty = True
        if "state" in kwargs:
            self._state = kwargs.pop("state")
            dirty = True
        kwargs.pop("corner_radius", None)
        if kwargs:
            try:
                super().configure(cnf, **kwargs)
            except Exception:
                pass
        if dirty:
            self._refresh()
        return None

    config = configure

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
                height=40,
                width=88,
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


def _resolve_bg(master, color):
    if color in (None, "", "transparent"):
        try:
            value = master.cget("bg")
            if value:
                return value
        except Exception:
            pass
        try:
            value = master.cget("fg_color")
            if isinstance(value, str) and value not in ("", "transparent"):
                return value
        except Exception:
            pass
        return T.WHITE
    return color


class FlatLabel(tk.Canvas):
    """Single-canvas replacement for CTkLabel with pixel width/height support."""

    def __init__(
        self,
        master=None,
        *,
        text: str = "",
        text_color=None,
        fg_color=None,
        corner_radius: int = 0,
        font=None,
        anchor: str = "center",
        justify: str = "left",
        wraplength: int = 0,
        width: int = 0,
        height: int = 0,
        textvariable=None,
        **kwargs,
    ) -> None:
        self._bg = _resolve_bg(master, fg_color)
        self._fg = text_color if text_color not in (None, "", "transparent") else T.BLACK
        self._font = font
        self._anchor = anchor or "center"
        self._justify = justify or "left"
        self._wraplength = int(wraplength or 0)
        self._fixed_width = int(width or 0)
        self._fixed_height = int(height or 0)
        self._text = str(text or "")
        self._var = textvariable
        self._var_trace = None
        kwargs.pop("border_width", None)
        kwargs.pop("border_color", None)
        super().__init__(
            master,
            bg=self._bg,
            bd=0,
            highlightthickness=0,
            width=max(1, self._fixed_width or 1),
            height=max(1, self._fixed_height or 1),
            **kwargs,
        )
        self._item = self.create_text(
            0, 0, text=self._text, fill=self._fg, font=self._font,
            anchor=self._anchor, justify=self._justify,
            width=self._wraplength or 0,
        )
        if self._var is not None:
            try:
                value = self._var.get()
                if value:
                    self._text = str(value)
                self._var_trace = self._var.trace_add(
                    "write", self._on_variable
                )
            except Exception:
                pass
        self._resize_and_draw()

    def _font_obj(self):
        font = self._font
        if font is None:
            return None
        if hasattr(font, "measure") and hasattr(font, "metrics"):
            return font
        try:
            from tkinter import font as tkfont

            return tkfont.Font(font=font)
        except Exception:
            return None

    def _measure(self) -> tuple[int, int]:
        font = self._font_obj()
        text = self._text
        if font is not None:
            linespace = max(1, int(font.metrics("linespace")))

            def measure(value):
                return int(font.measure(value))
        else:
            linespace = 16

            def measure(value):
                return len(value) * 8
        if not text:
            return max(1, self._fixed_width or 0), max(
                1, self._fixed_height or linespace
            )
        raw_lines = text.split("\n")
        lines: list[str] = []
        if self._wraplength > 0:
            for raw in raw_lines:
                if not raw:
                    lines.append("")
                    continue
                cur = ""
                for ch in raw:
                    candidate = cur + ch
                    if cur and measure(candidate) > self._wraplength:
                        lines.append(cur)
                        cur = ch
                    else:
                        cur = candidate
                lines.append(cur)
        else:
            lines = raw_lines
        max_width = max((measure(line) for line in lines), default=0)
        if self._wraplength > 0:
            max_width = min(max_width, self._wraplength)
        width = self._fixed_width or max(1, max_width + 2)
        height = self._fixed_height or max(1, len(lines) * linespace + 2)
        return width, height

    def _resize_and_draw(self) -> None:
        try:
            self.itemconfigure(
                self._item,
                text=self._text,
                fill=self._fg,
                font=self._font,
                anchor=self._anchor,
                justify=self._justify,
                width=self._wraplength or 0,
            )
            bbox = self.bbox(self._item)
            if bbox:
                bw = max(1, int(bbox[2] - bbox[0]))
                bh = max(1, int(bbox[3] - bbox[1]))
            else:
                bw, bh = 1, 16
            width = self._fixed_width or max(1, bw + 4)
            height = self._fixed_height or max(1, bh + 4)
            self._width = width
            self._height = height
            tk.Canvas.configure(self, width=width, height=height)
            anchor = self._anchor
            if anchor in ("w", "nw", "sw"):
                x = 2
            elif anchor in ("e", "ne", "se"):
                x = width - 2
            else:
                x = width / 2.0
            if anchor in ("n", "nw", "ne"):
                y = 2
            elif anchor in ("s", "sw", "se"):
                y = height - 2
            else:
                y = height / 2.0
            self.coords(self._item, x, y)
        except Exception:
            pass

    def _on_variable(self, *_args) -> None:
        try:
            self._text = str(self._var.get())
        except Exception:
            pass
        self._resize_and_draw()

    def configure(self, cnf=None, **kwargs):
        if isinstance(cnf, dict):
            merged = dict(cnf)
            merged.update(kwargs)
            kwargs = merged
            cnf = None
        dirty = False
        if "text" in kwargs:
            self._text = str(kwargs.pop("text") or "")
            dirty = True
        if "text_color" in kwargs:
            color = kwargs.pop("text_color")
            if color is not None:
                self._fg = color
                dirty = True
        if "fg_color" in kwargs:
            bg = _resolve_bg(self.master, kwargs.pop("fg_color"))
            self._bg = bg
            kwargs["bg"] = bg
        if "font" in kwargs:
            self._font = kwargs.pop("font")
            dirty = True
        if "anchor" in kwargs:
            self._anchor = kwargs.pop("anchor")
            dirty = True
        if "justify" in kwargs:
            self._justify = kwargs.pop("justify")
            dirty = True
        if "wraplength" in kwargs:
            self._wraplength = int(kwargs.pop("wraplength") or 0)
            dirty = True
        if "width" in kwargs:
            self._fixed_width = int(kwargs.pop("width") or 0)
            dirty = True
        if "height" in kwargs:
            self._fixed_height = int(kwargs.pop("height") or 0)
            dirty = True
        if "textvariable" in kwargs:
            self._var = kwargs.pop("textvariable")
            dirty = True
        kwargs.pop("corner_radius", None)
        if kwargs:
            super().configure(cnf, **kwargs)
        if dirty:
            if self._var is not None:
                try:
                    self._text = str(self._var.get())
                except Exception:
                    pass
            self._resize_and_draw()
        return None

    config = configure

    def cget(self, key):
        if key == "text":
            return self._text
        if key == "text_color":
            return self._fg
        if key == "fg_color":
            return self._bg
        if key == "font":
            return self._font
        try:
            return super().cget(key)
        except Exception:
            return ""


class FlatLogo(tk.Canvas):
    """Small flat launcher logo (white tile + black W + yellow accent)."""

    def __init__(self, master, *, size: int = 40) -> None:
        self._logo_size = int(size)
        super().__init__(
            master,
            width=self._logo_size,
            height=self._logo_size,
            bg=T.BLACK,
            bd=0,
            highlightthickness=0,
            takefocus=0,
        )
        self.bind("<Configure>", lambda _e: self._draw())
        self._draw()

    def _draw(self) -> None:
        try:
            width = int(self.winfo_width())
            height = int(self.winfo_height())
            if width <= 1 or height <= 1:
                width = height = self._logo_size
            side = min(width, height)
            self.delete("all")
            border = max(2, round(side * 0.055))
            inset = border // 2
            self.create_rectangle(
                inset,
                inset,
                side - inset,
                side - inset,
                fill=T.WHITE,
                outline=T.BLACK,
                width=border,
            )
            self.create_rectangle(
                round(side * 0.73),
                round(side * 0.135),
                round(side * 0.88),
                round(side * 0.28),
                fill=T.YELLOW,
                outline=T.YELLOW,
            )
            self.create_text(
                round(side * 0.48),
                round(side * 0.52),
                text="W",
                font=(
                    "Arial Black",
                    -max(8, round(side * 0.60)),
                    "bold",
                ),
                fill=T.BLACK,
                anchor="center",
            )
        except Exception:
            pass


class FlatThumbnail(tk.Canvas):
    """Small flat image frame (single Canvas) for Mod cover thumbnails."""

    def __init__(
        self,
        master,
        *,
        width: int = 96,
        height: int = 60,
        placeholder: str = "✦",
        fg_color: str = T.BLACK,
        text_color: str = T.WHITE,
    ) -> None:
        super().__init__(
            master,
            width=width,
            height=height,
            bg=fg_color,
            bd=0,
            highlightthickness=0,
            takefocus=0,
        )
        self._thumb_width = int(width)
        self._thumb_height = int(height)
        self._placeholder = str(placeholder)
        self._fg = fg_color
        self._text_color = text_color
        self._photo = None
        self._has_photo = False
        self.show_placeholder()

    def show_placeholder(self) -> None:
        self.delete("all")
        self._photo = None
        self._has_photo = False
        w, h = self._thumb_width, self._thumb_height
        self.configure(bg=self._fg)
        try:
            font = str(T.Fonts.section)
        except Exception:
            font = ("Segoe UI", 18, "bold")
        self.create_text(
            w / 2.0,
            h / 2.0,
            text=self._placeholder,
            font=font,
            fill=self._text_color,
            anchor="center",
        )
        self.create_rectangle(
            1, 1, w - 2, h - 2, outline=T.BLACK, width=T.BORDER_W
        )

    def set_photo(self, photo) -> None:
        if photo is None:
            self.show_placeholder()
            return
        self.delete("all")
        self._photo = photo
        self._has_photo = True
        w, h = self._thumb_width, self._thumb_height
        self.create_image(0, 0, anchor="nw", image=photo)
        self.create_rectangle(
            1, 1, w - 2, h - 2, outline=T.BLACK, width=T.BORDER_W
        )


class FlatFrame(tk.Frame):
    """Single-widget replacement for CTkFrame (flat fill + 2px outline)."""

    def __init__(
        self,
        master=None,
        *,
        fg_color=None,
        border_width: int = 0,
        border_color=None,
        corner_radius: int = 0,
        width: int | None = None,
        height: int | None = None,
        **kwargs,
    ) -> None:
        bg = _resolve_bg(master, fg_color)
        if width is not None:
            kwargs["width"] = width
        if height is not None:
            kwargs["height"] = height
        super().__init__(
            master,
            bg=bg,
            bd=0,
            highlightthickness=int(border_width or 0),
            highlightbackground=border_color or bg,
            highlightcolor=border_color or bg,
            **kwargs,
        )
        self._canvas = self

    def configure(self, cnf=None, **kwargs):
        if isinstance(cnf, dict):
            merged = dict(cnf)
            merged.update(kwargs)
            kwargs = merged
            cnf = None
        if "fg_color" in kwargs:
            bg = _resolve_bg(self.master, kwargs.pop("fg_color"))
            kwargs["bg"] = bg
        if "border_color" in kwargs:
            color = kwargs.pop("border_color")
            if color:
                kwargs["highlightbackground"] = color
                kwargs["highlightcolor"] = color
        if "border_width" in kwargs:
            kwargs["highlightthickness"] = int(kwargs.pop("border_width") or 0)
        kwargs.pop("corner_radius", None)
        if kwargs:
            return super().configure(cnf, **kwargs)
        return None

    config = configure

    def cget(self, key):
        if key == "fg_color":
            return super().cget("bg")
        if key == "border_color":
            return super().cget("highlightbackground")
        if key == "border_width":
            return super().cget("highlightthickness")
        return super().cget(key)


class FlatEntry(tk.Entry):
    """Single-widget entry matching CTkEntry's flat 2px border."""

    def __init__(
        self,
        master=None,
        *,
        textvariable=None,
        placeholder_text: str = "",
        placeholder_text_color: str = "#666666",
        width: int = 140,
        height: int = 34,
        fg_color: str = T.WHITE,
        text_color: str = T.BLACK,
        border_color: str = T.BLACK,
        border_width: int = T.BORDER_W,
        corner_radius: int = 0,
        font=None,
        **kwargs,
    ) -> None:
        self._placeholder = str(placeholder_text or "")
        self._placeholder_color = placeholder_text_color
        self._fg_color = fg_color or T.WHITE
        self._text_color = text_color or T.BLACK
        self._border_color = border_color or T.BLACK
        self._showing_placeholder = False
        self._syncing = False
        self._var = textvariable
        self._internal_var = None
        self._desired_width = max(1, int(width or 140))
        self._desired_height = max(20, int(height or 34))
        kwargs.pop("text_color_disabled", None)
        kwargs.pop("placeholder_text_color", None)
        kwargs.pop("corner_radius", None)
        chars = max(4, int(self._desired_width / 8.5))
        if self._placeholder:
            self._internal_var = tk.StringVar(master=master)
            initial = ""
            if textvariable is not None:
                try:
                    initial = str(textvariable.get())
                except Exception:
                    initial = ""
            if initial:
                self._internal_var.set(initial)
                self._showing_placeholder = False
                fg = self._text_color
            else:
                self._internal_var.set(self._placeholder)
                self._showing_placeholder = True
                fg = self._placeholder_color
            super().__init__(
                master,
                textvariable=self._internal_var,
                bg=self._fg_color,
                fg=fg,
                insertbackground=self._text_color,
                highlightthickness=max(0, int(border_width or 0)),
                highlightbackground=self._border_color,
                highlightcolor=self._border_color,
                relief="flat",
                bd=0,
                font=font,
                width=chars,
                **kwargs,
            )
            self.bind("<FocusIn>", self._on_focus_in, add="+")
            self.bind("<FocusOut>", self._on_focus_out, add="+")
            self._internal_var.trace_add("write", self._on_internal_change)
            if textvariable is not None:
                try:
                    textvariable.trace_add("write", self._on_external_change)
                except Exception:
                    pass
        else:
            super().__init__(
                master,
                textvariable=textvariable,
                bg=self._fg_color,
                fg=self._text_color,
                insertbackground=self._text_color,
                highlightthickness=max(0, int(border_width or 0)),
                highlightbackground=self._border_color,
                highlightcolor=self._border_color,
                relief="flat",
                bd=0,
                font=font,
                width=chars,
                **kwargs,
            )

    def _set_fg(self, color: str) -> None:
        try:
            tk.Entry.configure(self, fg=color)
        except Exception:
            pass

    def _on_focus_in(self, _event=None) -> None:
        if self._showing_placeholder:
            self._showing_placeholder = False
            self._syncing = True
            try:
                self._internal_var.set("")
            finally:
                self._syncing = False
            self._set_fg(self._text_color)

    def _on_focus_out(self, _event=None) -> None:
        if not self._showing_placeholder:
            try:
                value = self._internal_var.get()
            except Exception:
                value = ""
            if not value and self._placeholder:
                self._showing_placeholder = True
                self._syncing = True
                try:
                    self._internal_var.set(self._placeholder)
                finally:
                    self._syncing = False
                self._set_fg(self._placeholder_color)

    def _on_internal_change(self, *_args) -> None:
        if self._syncing or self._showing_placeholder:
            return
        if self._var is not None:
            try:
                value = self._internal_var.get()
                if self._var.get() != value:
                    self._var.set(value)
            except Exception:
                pass

    def _on_external_change(self, *_args) -> None:
        if self._syncing or self._internal_var is None:
            return
        try:
            value = str(self._var.get()) if self._var is not None else ""
        except Exception:
            value = ""
        self._syncing = True
        try:
            if value:
                self._showing_placeholder = False
                if self._internal_var.get() != value:
                    self._internal_var.set(value)
                self._set_fg(self._text_color)
            elif self._placeholder:
                self._showing_placeholder = True
                self._internal_var.set(self._placeholder)
                self._set_fg(self._placeholder_color)
            else:
                self._showing_placeholder = False
                self._internal_var.set("")
        finally:
            self._syncing = False

    def get(self) -> str:
        if self._showing_placeholder:
            return ""
        if self._internal_var is not None:
            try:
                return self._internal_var.get()
            except Exception:
                return ""
        return super().get()

    def _pad_y(self) -> int:
        try:
            line = int(self.tk.call("font", "metrics", self.cget("font"), "-linespace"))
        except Exception:
            line = 20
        return max(0, (self._desired_height - line - 6) // 2)

    def grid(self, cnf=None, **kwargs):
        if "ipady" not in kwargs and (not isinstance(cnf, dict) or "ipady" not in cnf):
            kwargs["ipady"] = self._pad_y()
        if isinstance(cnf, dict):
            return super().grid(cnf, **kwargs)
        if cnf is not None:
            return super().grid(cnf)
        return super().grid(**kwargs)

    def pack(self, cnf=None, **kwargs):
        if "ipady" not in kwargs and (not isinstance(cnf, dict) or "ipady" not in cnf):
            kwargs["ipady"] = self._pad_y()
        if isinstance(cnf, dict):
            return super().pack(cnf, **kwargs)
        if cnf is not None:
            return super().pack(cnf)
        return super().pack(**kwargs)

    def configure(self, cnf=None, **kwargs):
        if isinstance(cnf, dict):
            merged = dict(cnf)
            merged.update(kwargs)
            kwargs = merged
            cnf = None
        if "fg_color" in kwargs:
            bg = kwargs.pop("fg_color")
            if bg:
                self._fg_color = bg
                kwargs["bg"] = bg
        if "border_color" in kwargs:
            color = kwargs.pop("border_color")
            if color:
                self._border_color = color
                kwargs["highlightbackground"] = color
                kwargs["highlightcolor"] = color
        if "border_width" in kwargs:
            kwargs["highlightthickness"] = int(kwargs.pop("border_width") or 0)
        if "text_color" in kwargs:
            color = kwargs.pop("text_color")
            if color:
                self._text_color = color
                if not self._showing_placeholder:
                    kwargs["fg"] = color
        if "placeholder_text" in kwargs:
            self._placeholder = str(kwargs.pop("placeholder_text") or "")
        if "width" in kwargs:
            self._desired_width = max(1, int(kwargs.pop("width") or 1))
            kwargs["width"] = max(4, int(self._desired_width / 8.5))
        if "height" in kwargs:
            self._desired_height = max(20, int(kwargs.pop("height") or 34))
        kwargs.pop("corner_radius", None)
        kwargs.pop("placeholder_text_color", None)
        if kwargs:
            return super().configure(cnf, **kwargs)
        return None

    config = configure


class FlatCheckBox(tk.Canvas):
    """Single-canvas checkbox with CTkCheckBox-compatible options."""

    def __init__(
        self,
        master=None,
        *,
        text: str = "",
        variable=None,
        command=None,
        onvalue=True,
        offvalue=False,
        state: str = "normal",
        font=None,
        text_color: str = T.BLACK,
        text_color_disabled: str = "#888888",
        fg_color: str = T.BLACK,
        hover_color: str = T.PINK,
        border_color: str = T.BLACK,
        border_width: int = T.BORDER_W,
        checkmark_color: str = T.WHITE,
        checkbox_width: int = 18,
        checkbox_height: int = 18,
        corner_radius: int = 0,
        **kwargs,
    ) -> None:
        self._text = str(text or "")
        self._var = variable
        self._command = command
        self._onvalue = onvalue
        self._offvalue = offvalue
        self._state = state if state in {"normal", "disabled"} else "normal"
        self._font = font
        self._text_color = text_color
        self._text_color_disabled = text_color_disabled
        self._fg_color = fg_color or T.BLACK
        self._hover_color = hover_color or T.PINK
        self._border_color = border_color or T.BLACK
        self._border_width = int(border_width or 0)
        self._checkmark_color = checkmark_color or T.WHITE
        self._box = max(12, int(checkbox_width or 18))
        self._font_obj = None
        kwargs.pop("corner_radius", None)
        width, height = self._measure()
        super().__init__(
            master,
            width=width,
            height=height,
            bg=_resolve_bg(master, None),
            bd=0,
            highlightthickness=0,
            cursor="hand2",
        )
        self._box_item = self.create_rectangle(1, 1, 1 + self._box, 1 + self._box)
        self._mark_item = self.create_text(0, 0, text="", fill=self._checkmark_color)
        self._text_item = self.create_text(0, 0, text=self._text, anchor="w")
        self.bind("<Configure>", lambda _e: self._draw())
        self.bind("<Button-1>", self._toggle)
        self.bind("<Enter>", lambda _e: self._draw(hover=True))
        self.bind("<Leave>", lambda _e: self._draw())
        if self._var is not None:
            try:
                self._var.trace_add("write", lambda *_: self._draw())
            except Exception:
                pass
        self._draw()

    def _font_metrics(self):
        font = self._font
        if font is not None and hasattr(font, "measure") and hasattr(font, "metrics"):
            return font.measure, font.metrics
        try:
            from tkinter import font as tkfont

            f = tkfont.Font(font=font) if font is not None else tkfont.nametofont("TkDefaultFont")
            return f.measure, f.metrics
        except Exception:
            return (lambda s: len(s) * 8), (lambda k: 16)

    def _measure(self):
        measure, metrics = self._font_metrics()
        try:
            line = int(metrics("linespace"))
        except Exception:
            line = 16
        width = 4 + self._box + 8 + int(measure(self._text)) + 4
        height = max(self._box + 4, line + 4)
        return max(20, width), max(20, height)

    def _checked(self) -> bool:
        if self._var is None:
            return False
        try:
            return bool(self._var.get() == self._onvalue)
        except Exception:
            try:
                return bool(self._var.get())
            except Exception:
                return False

    def _draw(self, hover: bool = False) -> None:
        try:
            w = max(1, int(self.winfo_width()))
            h = max(1, int(self.winfo_height()))
            if w <= 1 or h <= 1:
                w, h = self._measure()
            checked = self._checked()
            disabled = self._state == "disabled"
            box_x = 1
            box_y = max(1, (h - self._box) / 2.0)
            box_fill = self._fg_color if checked else T.WHITE
            if disabled:
                box_fill = "#999999" if checked else T.WHITE
            outline = (
                self._hover_color if hover and not disabled
                else ("#999999" if disabled else self._border_color)
            )
            bw = self._border_width
            self.coords(self._box_item, box_x, box_y, box_x + self._box, box_y + self._box)
            self.itemconfigure(
                self._box_item, fill=box_fill, outline=outline, width=max(1, bw)
            )
            if checked:
                self.itemconfigure(
                    self._mark_item,
                    text="✓",
                    fill=self._checkmark_color,
                    font=self._font,
                )
                self.coords(
                    self._mark_item,
                    box_x + self._box / 2.0,
                    box_y + self._box / 2.0,
                )
            else:
                self.itemconfigure(self._mark_item, text="")
            fg = self._text_color_disabled if disabled else self._text_color
            self.itemconfigure(
                self._text_item, text=self._text, fill=fg, font=self._font
            )
            self.coords(
                self._text_item,
                box_x + self._box + 8,
                h / 2.0,
            )
        except Exception:
            pass

    def _toggle(self, _event=None) -> None:
        if self._state == "disabled":
            return
        if self._var is not None:
            try:
                if self._checked():
                    self._var.set(self._offvalue)
                else:
                    self._var.set(self._onvalue)
            except Exception:
                return
        if self._command is not None:
            self._command()

    def configure(self, cnf=None, **kwargs):
        if isinstance(cnf, dict):
            merged = dict(cnf)
            merged.update(kwargs)
            kwargs = merged
            cnf = None
        resize = False
        if "text" in kwargs:
            self._text = str(kwargs.pop("text") or "")
            resize = True
        if "state" in kwargs:
            state = kwargs.pop("state")
            self._state = state if state in {"normal", "disabled"} else "normal"
        if "text_color" in kwargs:
            self._text_color = kwargs.pop("text_color") or self._text_color
        if "fg_color" in kwargs:
            self._fg_color = kwargs.pop("fg_color") or self._fg_color
        if "border_color" in kwargs:
            self._border_color = kwargs.pop("border_color") or self._border_color
        if "border_width" in kwargs:
            self._border_width = int(kwargs.pop("border_width") or 0)
        if "font" in kwargs:
            self._font = kwargs.pop("font") or self._font
            resize = True
        if "variable" in kwargs:
            self._var = kwargs.pop("variable")
        if "command" in kwargs:
            self._command = kwargs.pop("command")
        for key in (
            "onvalue", "offvalue", "text_color_disabled", "hover_color",
            "checkmark_color", "checkbox_width", "checkbox_height",
            "corner_radius",
        ):
            kwargs.pop(key, None)
        if kwargs:
            try:
                super().configure(cnf, **kwargs)
            except Exception:
                pass
        if resize:
            w, h = self._measure()
            tk.Canvas.configure(self, width=w, height=h)
        self._draw()
        return None

    config = configure

    def cget(self, key):
        if key == "text":
            return self._text
        if key == "state":
            return self._state
        if key == "variable":
            return self._var
        try:
            return super().cget(key)
        except Exception:
            return ""


class FlatOptionMenu(tk.Canvas):
    """Single-canvas flat dropdown replacing CTkOptionMenu."""

    def __init__(
        self,
        master=None,
        *,
        values=None,
        command=None,
        width: int = 240,
        height: int = 34,
        font=None,
        fg_color: str = T.WHITE,
        text_color: str = T.BLACK,
        button_color: str = T.WHITE,
        dropdown_fg_color: str = T.WHITE,
        dropdown_text_color: str = T.BLACK,
        dropdown_hover_color: str = T.YELLOW,
        **kwargs,
    ) -> None:
        self._values = list(values or [""])
        self._command = command
        self._font = font
        self._fg = fg_color or T.WHITE
        self._text_color = text_color or T.BLACK
        self._dropdown_fg = dropdown_fg_color or T.WHITE
        self._dropdown_text = dropdown_text_color or T.BLACK
        self._dropdown_hover = dropdown_hover_color or T.YELLOW
        self._value = self._values[0] if self._values else ""
        for key in (
            "button_color", "button_hover_color", "corner_radius",
            "dropdown_fg_color", "dropdown_hover_color", "dropdown_text_color",
        ):
            kwargs.pop(key, None)
        super().__init__(
            master,
            width=max(1, int(width or 240)),
            height=max(1, int(height or 34)),
            bg=self._fg,
            bd=0,
            highlightthickness=0,
            cursor="hand2",
        )
        self._bg_item = self.create_rectangle(0, 0, 1, 1)
        self._text_item = self.create_text(0, 0, anchor="w", text=self._value)
        self._arrow_item = self.create_text(0, 0, anchor="e", text="▾")
        self._menu = tk.Menu(self, tearoff=0)
        self.bind("<Configure>", lambda _e: self._draw())
        self.bind("<Button-1>", self._open_menu)
        self._draw()

    def _draw(self) -> None:
        try:
            w = max(1, int(self.winfo_width()))
            h = max(1, int(self.winfo_height()))
            if w <= 1 or h <= 1:
                w = int(tk.Canvas.cget(self, "width"))
                h = int(tk.Canvas.cget(self, "height"))
            self.coords(self._bg_item, 1, 1, w - 1, h - 1)
            self.itemconfigure(
                self._bg_item, fill=self._fg, outline=T.BLACK, width=T.BORDER_W
            )
            self.itemconfigure(
                self._text_item,
                text=self._value,
                fill=self._text_color,
                font=self._font,
            )
            self.coords(self._text_item, 10, h / 2.0)
            self.itemconfigure(
                self._arrow_item, fill=self._text_color, font=self._font
            )
            self.coords(self._arrow_item, w - 8, h / 2.0)
        except Exception:
            pass

    def _open_menu(self, _event=None) -> None:
        try:
            self._menu.delete(0, "end")
            for value in self._values:
                self._menu.add_command(
                    label=value,
                    command=lambda v=value: self._choose(v),
                )
            x = self.winfo_rootx()
            y = self.winfo_rooty() + self.winfo_height()
            self._menu.tk_popup(x, y)
        except Exception:
            pass

    def _choose(self, value: str) -> None:
        self._value = value
        self._draw()
        if self._command is not None:
            self._command(value)

    def set(self, value: str) -> None:
        self._value = str(value)
        self._draw()

    def get(self) -> str:
        return self._value

    def configure(self, cnf=None, **kwargs):
        if isinstance(cnf, dict):
            merged = dict(cnf)
            merged.update(kwargs)
            kwargs = merged
            cnf = None
        if "values" in kwargs:
            values = list(kwargs.pop("values") or [""])
            self._values = values
            if self._value not in values and values:
                self._value = values[0]
        if "command" in kwargs:
            self._command = kwargs.pop("command")
        if kwargs:
            try:
                super().configure(cnf, **kwargs)
            except Exception:
                pass
        self._draw()
        return None

    config = configure

    def cget(self, key):
        if key == "values":
            return self._values
        try:
            return super().cget(key)
        except Exception:
            return ""


class FlatScrollbar(tk.Canvas):
    """Slim flat overlay scrollbar drawn on a single Canvas."""

    def __init__(self, master) -> None:
        super().__init__(
            master,
            width=12,
            bg=T.WHITE,
            bd=0,
            highlightthickness=0,
            cursor="arrow",
        )
        self._first = 0.0
        self._last = 1.0
        self._dragging = False
        self._drag_offset = 0.0
        self._hover = False
        self._command = None
        self.bind("<Configure>", lambda _e: self._draw())
        self.bind("<Button-1>", self._on_press)
        self.bind("<B1-Motion>", self._on_drag)
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<Enter>", lambda _e: self._set_hover(True))
        self.bind("<Leave>", lambda _e: self._set_hover(False))

    def attach(self, command) -> None:
        self._command = command

    def _set_hover(self, value: bool) -> None:
        self._hover = bool(value)
        self._draw()

    def set(self, first, last) -> None:
        try:
            self._first = max(0.0, min(1.0, float(first)))
            self._last = max(self._first, min(1.0, float(last)))
        except Exception:
            self._first, self._last = 0.0, 1.0
        if self._last - self._first >= 0.999:
            try:
                self.place_forget()
            except Exception:
                pass
            return
        try:
            self.place(relx=1.0, y=0, relheight=1.0, anchor="ne", width=12)
        except Exception:
            return
        self._draw()

    def _draw(self) -> None:
        try:
            width = int(self.winfo_width())
            height = int(self.winfo_height())
            if width <= 1 or height <= 1:
                return
            self.delete("all")
            span = max(0.0, min(1.0, self._last - self._first))
            if span >= 0.999:
                return
            top = int(self._first * height)
            bottom = int(self._last * height)
            if bottom - top < 30:
                bottom = min(height, top + 30)
            color = "#8a8a8a" if self._hover or self._dragging else "#c4c4c4"
            self.create_rectangle(3, top + 2, width - 3, bottom - 2, fill=color, outline="")
        except Exception:
            pass

    def _on_press(self, event) -> None:
        try:
            height = max(1, int(self.winfo_height()))
            if self._last - self._first >= 0.999 or self._command is None:
                return
            click = event.y / float(height)
            if self._first <= click <= self._last:
                self._drag_offset = self._first - click
            else:
                span = self._last - self._first
                self._drag_offset = -span / 2.0
            self._dragging = True
            self._move_to(click)
        except Exception:
            pass

    def _on_drag(self, event) -> None:
        if not self._dragging:
            return
        try:
            height = max(1, int(self.winfo_height()))
            self._move_to(event.y / float(height))
        except Exception:
            pass

    def _on_release(self, _event=None) -> None:
        self._dragging = False
        self._draw()

    def _move_to(self, click: float) -> None:
        try:
            if self._command is None:
                return
            span = self._last - self._first
            target = self._drag_offset + click
            target = max(0.0, min(1.0 - span, target))
            self._command("moveto", target)
        except Exception:
            pass


class FlatScrollFrame(tk.Frame):
    """Lightweight vertical scroll area: one Canvas + slim overlay scrollbar."""

    def __init__(
        self,
        master,
        *,
        fg_color: str = T.WHITE,
        width: int | None = None,
        height: int | None = None,
        border_width: int = 0,
        border_color: str | None = None,
        **kwargs,
    ) -> None:
        if border_width > 0 and border_color:
            kwargs.setdefault("highlightthickness", border_width)
            kwargs.setdefault("highlightbackground", border_color)
            kwargs.setdefault("highlightcolor", border_color)
        super().__init__(
            master,
            bg=fg_color,
            bd=0,
            highlightthickness=kwargs.pop("highlightthickness", 0),
            highlightbackground=kwargs.pop("highlightbackground", fg_color),
            highlightcolor=kwargs.pop("highlightcolor", fg_color),
            **kwargs,
        )
        self._fg = fg_color
        self.canvas = tk.Canvas(
            self,
            bg=fg_color,
            bd=0,
            highlightthickness=0,
            yscrollincrement=24,
        )
        if width is not None:
            self.canvas.configure(width=width)
        if height is not None:
            self.canvas.configure(height=height)
        self.scrollbar = FlatScrollbar(self)
        self.scrollbar.attach(self.canvas.yview)
        self.canvas.configure(yscrollcommand=self._on_yscroll)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(0, weight=1)
        self.inner = tk.Frame(
            self.canvas, bg=fg_color, bd=0, highlightthickness=0
        )
        self._window = self.canvas.create_window(
            (0, 0), window=self.inner, anchor="nw"
        )
        self.inner.bind("<Configure>", self._on_inner_configure)
        self.canvas.bind("<Configure>", self._on_canvas_configure)
        try:
            self.bind_all("<MouseWheel>", self._on_mousewheel, add="+")
        except Exception:
            pass

    def _on_yscroll(self, first: str, last: str) -> None:
        self.scrollbar.set(first, last)

    def _on_inner_configure(self, _event=None) -> None:
        try:
            self.canvas.configure(scrollregion=self.canvas.bbox("all"))
            self.scrollbar.set(*self.canvas.yview())
        except Exception:
            pass

    def _on_canvas_configure(self, event) -> None:
        try:
            # Always reserve the slim right gutter so show/hide of the
            # scrollbar never changes content width or triggers layout loops.
            self.canvas.itemconfigure(
                self._window, width=max(1, int(event.width) - 12)
            )
        except Exception:
            pass

    def _on_mousewheel(self, event):
        try:
            widget = self.winfo_containing(event.x_root, event.y_root)
            if widget is None:
                return None
            path = str(widget)
            inner_path = str(self.inner)
            canvas_path = str(self.canvas)
            bar_path = str(self.scrollbar)
            if (
                path == inner_path
                or path.startswith(inner_path + ".")
                or path == canvas_path
                or path == bar_path
            ):
                steps = int(-event.delta / 120) * 3
                if steps:
                    self.canvas.yview_scroll(steps, "units")
                    return "break"
        except Exception:
            pass
        return None


class StatusCard(FlatFrame):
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

        self.dot = FlatLabel(
            self,
            text="■",
            width=14,
            font=ctk.CTkFont(size=10, weight="bold"),
            text_color=T.BLACK,
        )
        self.dot.grid(row=0, column=0, rowspan=2, padx=(16, 8), pady=12, sticky="n")

        self.title_label = FlatLabel(
            self,
            text=title,
            anchor="w",
            font=T.Fonts.label,
            text_color=T.BLACK,
        )
        self.title_label.grid(row=0, column=1, sticky="ew", pady=(12, 0))

        self.detail_label = FlatLabel(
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


def component_message(value: object) -> str:
    """Friendly component names for status text; preserve paths and diagnostic logs."""
    import re

    text = str(value)
    return re.sub(r"(?<![\w./\\])Timbre(?:Client|Unavailable|CommandError)?(?![a-zA-Z0-9_./\\])",
                  "模组组件", text, flags=re.ASCII)


def show_error(parent, error: Exception | str, title: str = "启动器错误") -> None:
    if isinstance(error, AppError):
        text = f"[{error.code}] {error.message}"
        if error.hint:
            text += f"\n处理：{error.hint}"
        if error.detail:
            text += f"\n详情：{error.detail[:800]}"
    else:
        text = str(error)
    text = component_message(text)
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
