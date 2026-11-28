from __future__ import annotations

import threading
from typing import TYPE_CHECKING

import customtkinter as ctk

from .widgets import show_error, show_info

if TYPE_CHECKING:
    from ..app import Application


class BackupWindow(ctk.CTkToplevel):
    def __init__(self, master, app: "Application") -> None:
        super().__init__(master)
        self.app = app
        self.title("备份与恢复")
        self.geometry("780x560")
        self.minsize(700, 480)
        self.transient(master)
        self.grab_set()
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=0, padx=16, pady=(16, 8), sticky="ew")
        header.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            header,
            text="每次写入 ini 或部署 add-on 前都会生成备份。\n恢复前会自动再备份一次当前状态。",
            anchor="w",
            justify="left",
            text_color=("gray40", "gray65"),
            font=ctk.CTkFont(size=11),
        ).grid(row=0, column=0, sticky="w")
        ctk.CTkButton(
            header,
            text="打开备份目录",
            width=110,
            fg_color="transparent",
            border_width=1,
            text_color=("gray20", "gray80"),
            hover_color=("gray85", "gray28"),
            command=lambda: self.app.launcher.open_path(self.app.paths.backups),
        ).grid(row=0, column=1, padx=(8, 0))
        ctk.CTkButton(header, text="关闭", width=80, command=self.destroy).grid(
            row=0, column=2, padx=(8, 0)
        )

        self.scroll = ctk.CTkScrollableFrame(self)
        self.scroll.grid(row=1, column=0, padx=16, pady=(0, 16), sticky="nsew")
        self.scroll.grid_columnconfigure(0, weight=1)
        self._populate()

    def _populate(self) -> None:
        for child in self.scroll.winfo_children():
            child.destroy()
        backups = self.app.backup.list()
        if not backups:
            ctk.CTkLabel(
                self.scroll,
                text="暂无备份。部署、启动或修改配置后会在这里出现。",
                text_color=("gray40", "gray65"),
            ).grid(row=0, column=0, padx=12, pady=24, sticky="w")
            return

        for index, info in enumerate(backups):
            card = ctk.CTkFrame(self.scroll, corner_radius=10, fg_color=("gray92", "gray18"))
            card.grid(row=index, column=0, sticky="ew", padx=4, pady=4)
            card.grid_columnconfigure(0, weight=1)
            title = f"{info.created}  {('[' + info.tag + ']') if info.tag else ''}"
            ctk.CTkLabel(
                card, text=title, anchor="w", font=ctk.CTkFont(size=12, weight="bold")
            ).grid(row=0, column=0, padx=12, pady=(10, 0), sticky="w")
            sources = "\n".join(str(entry.get("source", "")) for entry in info.entries[:4])
            if len(info.entries) > 4:
                sources += f"\n... 另有 {len(info.entries) - 4} 项"
            ctk.CTkLabel(
                card,
                text=sources or "（空）",
                anchor="w",
                justify="left",
                text_color=("gray40", "gray65"),
                font=ctk.CTkFont(size=10),
            ).grid(row=1, column=0, padx=12, pady=(2, 10), sticky="w")
            button = ctk.CTkButton(
                card,
                text="恢复",
                width=74,
                command=lambda item=info: self._restore(item, card),
            )
            button.grid(row=0, column=1, rowspan=2, padx=12)

    def _restore(self, info, card) -> None:
        from tkinter import messagebox

        if not messagebox.askyesno(
            "确认恢复",
            f"确定恢复到 {info.created} 的备份吗？\n当前文件会先自动备份。",
            parent=self,
        ):
            return
        for child in card.winfo_children():
            if isinstance(child, ctk.CTkButton):
                child.configure(state="disabled")

        def worker() -> None:
            try:
                restored = self.app.backup.restore(info.path)
            except Exception as exc:
                self.after(0, lambda: show_error(self, exc))
            else:
                self.after(0, lambda: self._finish_restore(restored))

        threading.Thread(target=worker, daemon=True).start()

    def _finish_restore(self, restored: list[str]) -> None:
        show_info(self, f"已恢复 {len(restored)} 项文件")
        self._populate()
        target = self.master
        if hasattr(target, "refresh"):
            target.refresh()
        elif hasattr(target, "master") and hasattr(target.master, "refresh"):
            target.master.refresh()

    def show(self) -> None:
        self.wait_window()
