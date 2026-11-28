from __future__ import annotations

import tkinter as tk
from tkinter import messagebox
from typing import Callable, Iterable, Sequence

import customtkinter as ctk

from ..core.errors import AppError

COLOR_OK = "#4ade80"
COLOR_WARN = "#fbbf24"
COLOR_ERROR = "#f87171"
COLOR_IDLE = "#6b7280"


class StatusCard(ctk.CTkFrame):
    def __init__(
        self,
        master,
        title: str,
        fix_command: Callable[[], None] | None = None,
        **kwargs,
    ) -> None:
        super().__init__(master, corner_radius=12, fg_color=("gray92", "gray17"), **kwargs)
        self.grid_columnconfigure(1, weight=1)
        self._fix_command = fix_command

        self.dot = ctk.CTkLabel(
            self,
            text="●",
            width=24,
            font=ctk.CTkFont(size=17, weight="bold"),
            text_color=COLOR_IDLE,
        )
        self.dot.grid(row=0, column=0, rowspan=2, padx=(14, 8), pady=9)

        self.title_label = ctk.CTkLabel(
            self,
            text=title,
            anchor="w",
            font=ctk.CTkFont(size=12, weight="bold"),
        )
        self.title_label.grid(row=0, column=1, sticky="ew", pady=(9, 0))

        self.detail_label = ctk.CTkLabel(
            self,
            text="—",
            anchor="w",
            justify="left",
            wraplength=390,
            font=ctk.CTkFont(size=11),
            text_color=("gray35", "gray65"),
        )
        self.detail_label.grid(row=1, column=1, sticky="ew", pady=(0, 9))

        self.fix_button = ctk.CTkButton(
            self,
            text="修复",
            width=54,
            height=26,
            corner_radius=8,
            fg_color="transparent",
            border_width=1,
            text_color=("gray20", "gray80"),
            hover_color=("gray85", "gray28"),
            command=self._on_fix,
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
        color = COLOR_OK if ok else (COLOR_WARN if warn else COLOR_ERROR)
        self.dot.configure(text_color=color)
        self.detail_label.configure(text=detail)
        command = fix_command or self._fix_command
        if fix_text and command:
            self.fix_button.configure(text=fix_text, command=command)
            self.fix_button.grid()
        else:
            self.fix_button.grid_remove()

    def set_idle(self, detail: str = "—") -> None:
        self.dot.configure(text_color=COLOR_IDLE)
        self.detail_label.configure(text=detail)
        self.fix_button.grid_remove()


def show_error(parent, error: Exception | str, title: str = "启动器错误") -> None:
    if isinstance(error, AppError):
        text = f"[{error.code}] {error.message}"
        if error.hint:
            text += f"\n\n处理：{error.hint}"
        if error.detail:
            text += f"\n\n详情：{error.detail[:1200]}"
    else:
        text = str(error)
    messagebox.showerror(title, text, parent=parent)


def show_info(parent, message: str, title: str = "提示") -> None:
    messagebox.showinfo(title, message, parent=parent)


def show_warning(parent, message: str, title: str = "警告") -> None:
    messagebox.showwarning(title, message, parent=parent)


def choose_from_list(
    parent,
    title: str,
    items: Sequence,
    labeler: Callable[[object], str] = str,
    width: int = 760,
    height: int = 420,
) -> object | None:
    if not items:
        return None
    if len(items) == 1:
        return items[0]

    dialog = ctk.CTkToplevel(parent)
    dialog.title(title)
    dialog.geometry(f"{width}x{height}")
    dialog.transient(parent)
    dialog.grab_set()
    dialog.grid_columnconfigure(0, weight=1)
    dialog.grid_rowconfigure(1, weight=1)

    ctk.CTkLabel(dialog, text=title, anchor="w", font=ctk.CTkFont(size=14, weight="bold")).grid(
        row=0, column=0, padx=18, pady=(16, 8), sticky="ew"
    )

    listbox = tk.Listbox(
        dialog,
        activestyle="none",
        selectmode=tk.SINGLE,
        bg="#1b1b1f",
        fg="#e5e7eb",
        selectbackground="#2563eb",
        selectforeground="#ffffff",
        highlightthickness=0,
        borderwidth=0,
        font=("Microsoft YaHei UI", 10),
    )
    listbox.grid(row=1, column=0, padx=18, pady=6, sticky="nsew")
    for item in items:
        listbox.insert(tk.END, labeler(item))
    listbox.selection_set(0)

    result: dict[str, object | None] = {"value": None}

    def accept() -> None:
        selection = listbox.curselection()
        if selection:
            result["value"] = items[selection[0]]
        dialog.destroy()

    footer = ctk.CTkFrame(dialog, fg_color="transparent")
    footer.grid(row=2, column=0, padx=18, pady=(6, 16), sticky="ew")
    footer.grid_columnconfigure(0, weight=1)
    ctk.CTkButton(footer, text="取消", width=90, fg_color="transparent", border_width=1,
                  text_color=("gray20", "gray80"), hover_color=("gray85", "gray28"),
                  command=dialog.destroy).grid(row=0, column=1, padx=(8, 0))
    ctk.CTkButton(footer, text="选择", width=90, command=accept).grid(row=0, column=2, padx=(8, 0))
    listbox.bind("<Double-Button-1>", lambda _event: accept())
    dialog.bind("<Return>", lambda _event: accept())
    dialog.bind("<Escape>", lambda _event: dialog.destroy())
    dialog.wait_window()
    return result["value"]
