"""Single-Canvas in-window modal dialog.

Building a modal from several nested widgets creates many Tk child HWNDs and
maps them one after another, so the window compositor can show partial frames
(black backdrop, then card, then labels/buttons).  Reusing one Canvas avoids
that: the backdrop, card, text and buttons are drawn as canvas items and are
presented as a single surface.  The Canvas is also reused across openings so
clicking "添加模组" no longer creates/destroys a widget tree every time.
"""

from __future__ import annotations

import tkinter as tk
from typing import Any

from . import theme as T

_DEFAULT_TITLE_FONT = ("Microsoft YaHei UI", 18, "bold")
_DEFAULT_BODY_FONT = ("Microsoft YaHei UI", 15)
_DEFAULT_BUTTON_FONT = ("Microsoft YaHei UI", 15, "bold")
_UNSET = object()


class ModalButton:
    __slots__ = ("text", "value", "variant", "width", "height")

    def __init__(
        self,
        text: str,
        value: Any,
        *,
        variant: str = "secondary",
        width: int = 96,
        height: int = 40,
    ) -> None:
        self.text = str(text)
        self.value = value
        self.variant = variant if variant in {"primary", "secondary"} else "secondary"
        self.width = max(1, int(width))
        self.height = max(1, int(height))


class ModalCanvas(tk.Canvas):
    """Reusable opaque modal overlay drawn entirely on one Canvas."""

    CARD_PAD_X = 24
    CARD_PAD_TOP = 22
    CARD_PAD_BOTTOM = 22
    TITLE_GAP = 8
    BODY_GAP = 20
    BUTTON_GAP = 8

    def __init__(self, master) -> None:
        super().__init__(
            master,
            bg=T.BLACK,
            bd=0,
            highlightthickness=0,
            takefocus=1,
            cursor="arrow",
        )
        self._active = False
        self._decided: tk.IntVar | None = None
        self._value: Any = None
        self._cancel_value: Any = None
        self._buttons: list[dict[str, Any]] = []
        self._hover_index = -1
        self._render_job = None
        self._prev_focus: Any = None
        self._spec: dict[str, Any] = {}
        self.bind("<Button-1>", self._on_press)
        self.bind("<Motion>", self._on_motion)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Escape>", self._on_escape)
        self.bind("<Return>", self._on_return)
        self.bind("<KP_Enter>", self._on_return)
        self.bind("<Configure>", self._on_configure)

    # ------------------------------------------------------------------ api
    @property
    def active(self) -> bool:
        return self._active

    @staticmethod
    def _font_str(font: Any) -> Any:
        if isinstance(font, (str, tuple)):
            return font
        name = getattr(font, "name", None)
        if isinstance(name, str) and name:
            return name
        return str(font)

    def _open(
        self,
        title: str,
        message: str,
        buttons: list[ModalButton],
        *,
        card_width: int = 560,
        wrap: int = 500,
        cancel_value: Any = None,
        return_value: Any = _UNSET,
    ) -> bool:
        """Prepare and show the modal surface without blocking."""
        if self._active:
            return False
        self._active = True
        self._value = None
        self._cancel_value = cancel_value
        self._hover_index = -1
        self._buttons = []
        try:
            self._prev_focus = self.focus_get()
        except Exception:
            self._prev_focus = None
        self._spec = {
            "title": str(title or ""),
            "message": str(message or ""),
            "buttons": list(buttons),
            "card_width": max(240, int(card_width)),
            "wrap": max(120, int(wrap)),
            "return_value": return_value,
        }
        self._decided = tk.IntVar(master=self, value=0)
        self.delete("all")
        self.place(relx=0, rely=0, relwidth=1, relheight=1)
        tk.Misc.tkraise(self)
        self.configure(cursor="arrow")
        try:
            self.focus_set()
        except Exception:
            pass
        self.update_idletasks()
        self._render()
        self.update_idletasks()
        return True

    def show(
        self,
        title: str,
        message: str,
        buttons: list[ModalButton],
        *,
        card_width: int = 560,
        wrap: int = 500,
        cancel_value: Any = None,
        return_value: Any = _UNSET,
    ) -> Any:
        """Show the modal and block the caller until a button/Escape is used."""
        if not self._open(
            title,
            message,
            buttons,
            card_width=card_width,
            wrap=wrap,
            cancel_value=cancel_value,
            return_value=return_value,
        ):
            return None
        try:
            if self._decided is not None:
                self.wait_variable(self._decided)
            return self._value
        finally:
            self._hide()

    def hide_now(self) -> None:
        """Abort an open modal (used while the main window is closing)."""
        if not self._active:
            return
        self._value = self._cancel_value
        try:
            if self._decided is not None:
                self._decided.set(1)
        except Exception:
            pass
        self._hide()

    # -------------------------------------------------------------- rendering
    def _on_configure(self, _event=None) -> None:
        if not self._active or not self._spec:
            return
        if self._render_job is not None:
            return
        try:
            self._render_job = self.after_idle(self._render_later)
        except Exception:
            self._render()

    def _render_later(self) -> None:
        self._render_job = None
        if self._active:
            self._render()

    def _text_height(self, text: str, font: Any, width: int) -> int:
        if not text:
            return 0
        item = self.create_text(
            0,
            0,
            text=text,
            font=font,
            anchor="nw",
            justify="left",
            width=max(1, int(width)),
        )
        try:
            bbox = self.bbox(item)
        finally:
            self.delete(item)
        if bbox:
            return max(1, int(bbox[3] - bbox[1]))
        return 18

    def _render(self) -> None:
        spec = self._spec
        if not self._active or not spec:
            return
        title_font = self._font_str(
            getattr(T.Fonts, "section", _DEFAULT_TITLE_FONT)
        )
        body_font = self._font_str(getattr(T.Fonts, "body", _DEFAULT_BODY_FONT))
        button_font = self._font_str(
            getattr(T.Fonts, "button", _DEFAULT_BUTTON_FONT)
        )
        width = max(1, int(self.winfo_width()))
        height = max(1, int(self.winfo_height()))
        if width <= 1 or height <= 1:
            try:
                width = max(1, int(self.master.winfo_width()))
                height = max(1, int(self.master.winfo_height()))
            except Exception:
                width, height = 1120, 760
        card_w = min(int(spec["card_width"]), max(240, width - 32))
        wrap = min(int(spec["wrap"]), max(120, card_w - 2 * self.CARD_PAD_X))
        title = spec["title"]
        message = spec["message"]
        buttons: list[ModalButton] = spec["buttons"]

        title_h = self._text_height(title, title_font, card_w - 2 * self.CARD_PAD_X)
        body_h = self._text_height(message, body_font, wrap)
        row_h = max((b.height for b in buttons), default=0)
        card_h = self.CARD_PAD_TOP + title_h
        if message:
            card_h += self.TITLE_GAP + body_h + self.BODY_GAP
        card_h += row_h + self.CARD_PAD_BOTTOM
        card_h = min(card_h, max(120, height - 32))

        x0 = (width - card_w) // 2
        y0 = (height - card_h) // 2
        x1 = x0 + card_w
        y1 = y0 + card_h

        self.delete("all")
        self.create_rectangle(
            x0,
            y0,
            x1,
            y1,
            fill=T.WHITE,
            outline=T.WHITE,
            width=T.BORDER_W,
        )
        cur_y = y0 + self.CARD_PAD_TOP
        if title:
            self.create_text(
                x0 + self.CARD_PAD_X,
                cur_y,
                text=title,
                font=title_font,
                fill=T.BLACK,
                anchor="nw",
                justify="left",
                width=card_w - 2 * self.CARD_PAD_X,
            )
        cur_y += title_h
        if message:
            cur_y += self.TITLE_GAP
            self.create_text(
                x0 + self.CARD_PAD_X,
                cur_y,
                text=message,
                font=body_font,
                fill=T.BLACK,
                anchor="nw",
                justify="left",
                width=wrap,
            )
            cur_y += body_h + self.BODY_GAP

        row_y = y1 - self.CARD_PAD_BOTTOM - row_h
        total_w = sum(b.width for b in buttons)
        if len(buttons) > 1:
            total_w += self.BUTTON_GAP * (len(buttons) - 1)
        bx = x1 - self.CARD_PAD_X - total_w
        self._buttons = []
        for index, button in enumerate(buttons):
            by = row_y + (row_h - button.height) // 2
            rect = self.create_rectangle(
                bx,
                by,
                bx + button.width,
                by + button.height,
                fill=T.WHITE,
                outline=T.BLACK,
                width=T.BORDER_W,
            )
            text = self.create_text(
                bx + button.width / 2.0,
                by + button.height / 2.0,
                text=button.text,
                font=button_font,
                fill=T.BLACK,
                anchor="center",
            )
            self._buttons.append(
                {
                    "rect": rect,
                    "text": text,
                    "x0": bx,
                    "y0": by,
                    "x1": bx + button.width,
                    "y1": by + button.height,
                    "value": button.value,
                    "variant": button.variant,
                }
            )
            self._paint_button(index, False)
            bx += button.width + self.BUTTON_GAP

    def _paint_button(self, index: int, hover: bool) -> None:
        if index < 0 or index >= len(self._buttons):
            return
        data = self._buttons[index]
        if data["variant"] == "primary":
            bg, fg = (T.WHITE, T.BLACK) if hover else (T.BLACK, T.WHITE)
        else:
            bg, fg = (T.BLACK, T.WHITE) if hover else (T.WHITE, T.BLACK)
        self.itemconfigure(data["rect"], fill=bg, outline=T.BLACK)
        self.itemconfigure(data["text"], fill=fg)

    # ----------------------------------------------------------------- events
    def _hit_test(self, x: int, y: int) -> int:
        for index, data in enumerate(self._buttons):
            if (
                data["x0"] <= x <= data["x1"]
                and data["y0"] <= y <= data["y1"]
            ):
                return index
        return -1

    def _on_motion(self, event) -> None:
        if not self._active:
            return
        index = self._hit_test(int(event.x), int(event.y))
        if index != self._hover_index:
            previous = self._hover_index
            self._hover_index = index
            self._paint_button(previous, False)
            self._paint_button(index, True)
        try:
            self.configure(cursor="hand2" if index >= 0 else "arrow")
        except Exception:
            pass

    def _on_leave(self, _event=None) -> None:
        if not self._active or self._hover_index < 0:
            return
        previous = self._hover_index
        self._hover_index = -1
        self._paint_button(previous, False)
        try:
            self.configure(cursor="arrow")
        except Exception:
            pass

    def _on_press(self, event) -> None:
        if not self._active:
            return
        index = self._hit_test(int(event.x), int(event.y))
        if index >= 0:
            self._finish(self._buttons[index]["value"])

    def _on_escape(self, _event=None) -> None:
        if self._active:
            self._finish(self._cancel_value)

    def _on_return(self, _event=None) -> None:
        if not self._active:
            return
        value = self._spec.get("return_value", _UNSET)
        if value is not _UNSET:
            self._finish(value)

    def _finish(self, value: Any) -> None:
        if not self._active:
            return
        self._value = value
        try:
            if self._decided is not None:
                self._decided.set(1)
        except Exception:
            pass

    def _hide(self) -> None:
        self._active = False
        self._hover_index = -1
        job = self._render_job
        self._render_job = None
        if job is not None:
            try:
                self.after_cancel(job)
            except Exception:
                pass
        try:
            self.place_forget()
        except Exception:
            pass
        previous_focus = self._prev_focus
        self._prev_focus = None
        if previous_focus is not None:
            try:
                if previous_focus.winfo_exists():
                    previous_focus.focus_set()
            except Exception:
                pass
        try:
            self.configure(cursor="arrow")
            self.update_idletasks()
        except Exception:
            pass
