"""Backup & restore page."""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING

import customtkinter as ctk

from . import theme as T
from .widgets import ask_confirm, show_error

if TYPE_CHECKING:
    from ..app import Application
    from .app_window import AppWindow


class BackupPage(ctk.CTkFrame):
    title = "备份与回退"

    def __init__(self, master, window: "AppWindow") -> None:
        super().__init__(master, fg_color="transparent")
        self.window = window
        self.app: "Application" = window.app
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        header.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            header,
            text="每次写入 ini 或部署 add-on 前都会生成备份；恢复前会自动再备份一次当前状态。",
            anchor="w",
            justify="left",
            font=T.Fonts.small,
            text_color=T.TEXT_MUTED,
        ).grid(row=0, column=0, sticky="w")
        ctk.CTkButton(
            header,
            text="打开备份目录",
            width=120,
            height=34,
            command=lambda: self.app.launcher.open_path(self.app.paths.backups),
            **T.secondary_button_kwargs(),
        ).grid(row=0, column=1, padx=(8, 0))

        self.scroll = ctk.CTkScrollableFrame(
            self,
            fg_color=T.SURFACE,
            corner_radius=T.RADIUS_CARD,
            border_width=1,
            border_color=T.BORDER,
        )
        self.scroll.grid(row=1, column=0, sticky="nsew")
        self.scroll.grid_columnconfigure(0, weight=1)
        self._populated = False

    def on_show(self) -> None:
        self._populate()

    def _populate(self) -> None:
        for child in self.scroll.winfo_children():
            child.destroy()
        backups = self.app.backup.list()
        if not backups:
            ctk.CTkLabel(
                self.scroll,
                text="暂无备份。部署、启动或修改配置后会在这里出现。",
                font=T.Fonts.body,
                text_color=T.TEXT_MUTED,
            ).grid(row=0, column=0, padx=16, pady=24, sticky="w")
            return

        for index, info in enumerate(backups):
            row = ctk.CTkFrame(
                self.scroll,
                corner_radius=T.RADIUS_CONTROL,
                fg_color=T.SURFACE_2,
            )
            row.grid(row=index, column=0, sticky="ew", padx=8, pady=4)
            row.grid_columnconfigure(0, weight=1)
            title = f"{info.created}  {('[' + info.tag + ']') if info.tag else ''}"
            ctk.CTkLabel(
                row,
                text=title,
                anchor="w",
                font=T.Fonts.body,
                text_color=T.TEXT,
            ).grid(row=0, column=0, padx=12, pady=(10, 0), sticky="w")
            sources = "\n".join(
                str(entry.get("source", "")) for entry in info.entries[:4]
            )
            if len(info.entries) > 4:
                sources += f"\n... 另有 {len(info.entries) - 4} 项"
            ctk.CTkLabel(
                row,
                text=sources or "（空）",
                anchor="w",
                justify="left",
                text_color=T.TEXT_MUTED,
                font=T.Fonts.small,
            ).grid(row=1, column=0, padx=12, pady=(2, 10), sticky="w")
            ctk.CTkButton(
                row,
                text="恢复",
                width=74,
                height=32,
                command=lambda item=info, widget=row: self._restore(item, widget),
                **T.secondary_button_kwargs(),
            ).grid(row=0, column=1, rowspan=2, padx=12)

    def _restore(self, info, row) -> None:
        if not ask_confirm(
            self,
            "确认恢复",
            f"确定恢复到 {info.created} 的备份吗？\n当前文件会先自动备份。",
            confirm_text="恢复",
            danger=True,
        ):
            return
        for child in row.winfo_children():
            if isinstance(child, ctk.CTkButton):
                child.configure(state="disabled")

        def worker() -> None:
            try:
                restored = self.app.backup.restore(info.path)
            except Exception as exc:
                self.after(0, lambda exc=exc: show_error(self, exc))
            else:
                self.after(0, lambda: self._finish_restore(restored))

        threading.Thread(target=worker, daemon=True).start()

    def _finish_restore(self, restored: list[str]) -> None:
        self.window.notify(f"已恢复 {len(restored)} 项文件", "success", 5000)
        self._populate()
        self.window.refresh()


# Backwards-compatible name: the page used to be a Toplevel window.
BackupWindow = BackupPage
