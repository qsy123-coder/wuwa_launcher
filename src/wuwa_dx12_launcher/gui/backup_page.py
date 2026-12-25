"""Backup & restore page (flat Swiss style)."""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING

import customtkinter as ctk

from . import theme as T
from .widgets import FlatButton, ask_confirm, make_threadsafe_post, show_error

if TYPE_CHECKING:
    from ..app import Application
    from .app_window import AppWindow


class BackupPage(ctk.CTkFrame):
    title = "备份与回退"

    def __init__(self, master, window: "AppWindow") -> None:
        super().__init__(master, fg_color=T.WHITE)
        self.window = window
        self.app: "Application" = window.app
        self._post = make_threadsafe_post(self)
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        head = ctk.CTkFrame(self, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", pady=(0, 20))
        head.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            head,
            text="备份与回退",
            anchor="w",
            font=T.Fonts.display,
            text_color=T.BLACK,
        ).grid(row=0, column=0, sticky="w")
        FlatButton(
            head,
            text="▣  打开备份目录",
            width=150,
            height=44,
            variant="secondary",
            command=lambda: self.app.launcher.open_path(self.app.paths.backups),
        ).grid(row=0, column=1, padx=(16, 0), sticky="e")
        ctk.CTkLabel(
            head,
            text="每次写入 ini 或部署 add-on 前都会生成备份；恢复前会自动再备份一次当前状态。",
            anchor="w",
            justify="left",
            font=T.Fonts.body,
            text_color=T.BLACK,
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(8, 0))

        self.scroll = ctk.CTkScrollableFrame(
            self,
            fg_color=T.WHITE,
            corner_radius=0,
            border_width=0,
        )
        self.scroll.grid(row=1, column=0, sticky="nsew")
        self.scroll.grid_columnconfigure(0, weight=1)
        self._populated = False
        self._loading = False
        self._signature: int | None = None

    def _backup_signature(self) -> int | None:
        try:
            return self.app.paths.backups.stat().st_mtime_ns
        except OSError:
            return None

    def prefetch(self) -> None:
        """Start loading the backup list in the background while hidden."""
        if not self._populated and not self._loading:
            self._refresh_list()

    def on_show(self) -> None:
        signature = self._backup_signature()
        if self._populated and signature == self._signature:
            return
        self._refresh_list()

    def _post(self, callback) -> None:
        try:
            if self.winfo_exists():
                self.after(0, callback)
        except Exception:
            pass

    def _show_placeholder(self, text: str) -> None:
        for child in self.scroll.winfo_children():
            child.destroy()
        ctk.CTkLabel(
            self.scroll,
            text=text,
            font=T.Fonts.body,
            text_color=T.BLACK,
        ).grid(row=0, column=0, padx=16, pady=24, sticky="w")

    def _refresh_list(self) -> None:
        if self._loading:
            return
        self._loading = True
        if not self._populated:
            self._show_placeholder("正在读取备份 ...")

        def worker() -> None:
            try:
                backups = self.app.backup.list()
            except Exception as exc:  # noqa: BLE001 - 交回主线程显示
                self._post(lambda exc=exc: self._list_failed(exc))
            else:
                self._post(lambda: self._list_loaded(backups))

        threading.Thread(target=worker, daemon=True).start()

    def _list_loaded(self, backups) -> None:
        self._loading = False
        self._populate(backups)

    def _list_failed(self, exc: Exception) -> None:
        self._loading = False
        self._show_placeholder(f"读取备份失败：{exc}")

    def _populate(self, backups=None) -> None:
        if backups is None:
            backups = self.app.backup.list()
        for child in self.scroll.winfo_children():
            child.destroy()
        if not backups:
            ctk.CTkLabel(
                self.scroll,
                text="暂无备份。部署、启动或修改配置后会在这里出现。",
                font=T.Fonts.body,
                text_color=T.BLACK,
            ).grid(row=0, column=0, padx=16, pady=24, sticky="w")
            self._populated = True
            self._signature = self._backup_signature()
            try:
                self.window._apply_atomic_tags(self.scroll)
            except Exception:
                pass
            return

        for index, info in enumerate(backups):
            row = ctk.CTkFrame(
                self.scroll,
                corner_radius=0,
                fg_color=T.WHITE,
                border_width=T.BORDER_W,
                border_color=T.BLACK,
            )
            row.grid(row=index, column=0, sticky="ew", pady=(0, 12))
            row.grid_columnconfigure(1, weight=1)
            ctk.CTkLabel(
                row,
                text="▣",
                width=44,
                height=44,
                font=ctk.CTkFont(size=16, weight="bold"),
                fg_color=T.BLACK,
                text_color=T.WHITE,
                corner_radius=0,
            ).grid(row=0, column=0, rowspan=2, padx=(16, 14), pady=16)

            title_row = ctk.CTkFrame(row, fg_color="transparent")
            title_row.grid(row=0, column=1, sticky="w", pady=(16, 0))
            ctk.CTkLabel(
                title_row,
                text=info.created,
                anchor="w",
                font=T.Fonts.button,
                text_color=T.BLACK,
            ).grid(row=0, column=0)
            if info.tag:
                ctk.CTkLabel(
                    title_row,
                    text=info.tag,
                    height=22,
                    corner_radius=0,
                    font=T.Fonts.small,
                    fg_color=T.BLACK,
                    text_color=T.WHITE,
                ).grid(row=0, column=1, padx=(10, 0))
            ctk.CTkLabel(
                title_row,
                text=f"{len(info.entries)} 项",
                height=22,
                corner_radius=0,
                font=T.Fonts.small,
                fg_color=T.YELLOW,
                text_color=T.BLACK,
            ).grid(row=0, column=2, padx=(8, 0))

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
                text_color=T.BLACK,
                font=T.Fonts.small,
            ).grid(row=1, column=1, sticky="w", pady=(4, 16))
            FlatButton(
                row,
                text="◷  恢复",
                width=110,
                height=42,
                variant="secondary",
                command=lambda item=info, widget=row: self._restore(item, widget),
            ).grid(row=0, column=2, rowspan=2, padx=16)
        self._populated = True
        self._signature = self._backup_signature()
        try:
            self.window._apply_atomic_tags(self.scroll)
        except Exception:
            pass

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
        self._populated = False
        self._refresh_list()
        self.window.refresh()


# Backwards-compatible name: the page used to be a Toplevel window.
BackupWindow = BackupPage
