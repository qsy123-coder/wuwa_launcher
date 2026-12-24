# CustomTkinter 单窗口 SPA 代码模板

以下模板可直接落到 `src/wuwa_dx12_launcher/gui/`，作为重构起点。

## 1. `theme.py`：设计 token

```python
from __future__ import annotations

import customtkinter as ctk

# (light, dark)
BG = ("#f6f7f9", "#111318")
SURFACE = ("#ffffff", "#181b22")
SURFACE_2 = ("#eef0f4", "#20242d")
BORDER = ("#e2e5ea", "#2a2f3a")
TEXT = ("#15181d", "#e8eaed")
TEXT_MUTED = ("#6b7280", "#9aa3b2")
ACCENT = ("#2563eb", "#4f8cff")
ACCENT_HOVER = ("#1d4ed8", "#3b78f0")
SUCCESS = ("#15803d", "#4ade80")
WARNING = ("#b45309", "#fbbf24")
DANGER = ("#b91c1c", "#f87171")

PAD_PAGE = 24
PAD_CARD = 16
GAP = 12
RADIUS_CARD = 10
RADIUS_CONTROL = 8
RADIUS_TAG = 6
SIDEBAR_W = 200
TOPBAR_H = 56

_FONT_FAMILY = "Microsoft YaHei UI"


def _font(size: int, weight: str = "normal") -> ctk.CTkFont:
    return ctk.CTkFont(family=_FONT_FAMILY, size=size, weight=weight)


class Fonts:
    title: ctk.CTkFont
    section: ctk.CTkFont
    body: ctk.CTkFont
    small: ctk.CTkFont

    @classmethod
    def init(cls) -> None:
        cls.title = _font(21, "bold")
        cls.section = _font(14, "bold")
        cls.body = _font(13)
        cls.small = _font(11)
```

## 2. 页面基类与页面栈

```python
class BasePage(ctk.CTkFrame):
    title = ""

    def __init__(self, master, app) -> None:
        super().__init__(master, fg_color="transparent")
        self.app = app
        self.grid_columnconfigure(0, weight=1)

    def on_show(self) -> None:
        """每次切到本页时调用：刷新数据、重置焦点。"""


class PageStack(ctk.CTkFrame):
    def __init__(self, master, app, routes: dict[str, type[BasePage]]) -> None:
        super().__init__(master, fg_color="transparent")
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(0, weight=1)
        self._pages: dict[str, BasePage] = {}
        self._routes = routes
        self._app = app
        self._current = ""

    def show(self, name: str) -> None:
        if name not in self._pages:
            page = self._routes[name](self, self._app)
            page.grid(row=0, column=0, sticky="nsew")
            self._pages[name] = page
        page = self._pages[name]
        page.tkraise()
        page.on_show()
        self._current = name

    @property
    def current(self) -> str:
        return self._current
```

## 3. 侧栏

```python
class Sidebar(ctk.CTkFrame):
    def __init__(self, master, items: list[tuple[str, str]], on_select) -> None:
        super().__init__(master, width=200, corner_radius=0,
                         fg_color=SURFACE, border_width=1, border_color=BORDER)
        self.grid_propagate(False)
        self.grid_columnconfigure(0, weight=1)
        self._buttons: dict[str, ctk.CTkButton] = {}
        self._on_select = on_select
        for row, (key, label) in enumerate(items):
            btn = ctk.CTkButton(
                self, text=label, anchor="w", height=36, corner_radius=8,
                fg_color="transparent", hover_color=SURFACE_2,
                text_color=TEXT, font=Fonts.body,
                command=lambda k=key: self._on_select(k),
            )
            btn.grid(row=row, column=0, sticky="ew", padx=10, pady=(0 if row else 12, 2))
            self._buttons[key] = btn

    def set_active(self, key: str) -> None:
        for k, btn in self._buttons.items():
            btn.configure(fg_color=SURFACE_2 if k == key else "transparent",
                          text_color=ACCENT if k == key else TEXT)
```

## 4. 页内提示条（替代 show_info / messagebox）

```python
class InlineBanner(ctk.CTkFrame):
    """放在页面顶部，4 秒后自动收起；错误保留到用户关闭。"""

    _TONES = {"info": ("surface_2", TEXT), "success": (SUCCESS, SURFACE),
              "warning": (WARNING, SURFACE), "error": (DANGER, SURFACE)}

    def __init__(self, master) -> None:
        super().__init__(master, corner_radius=8, border_width=1, border_color=BORDER)
        self.grid_columnconfigure(0, weight=1)
        self.label = ctk.CTkLabel(self, text="", anchor="w", font=Fonts.body)
        self.label.grid(row=0, column=0, sticky="ew", padx=12, pady=8)
        self.close_btn = ctk.CTkButton(
            self, text="×", width=28, height=28, fg_color="transparent",
            hover_color=SURFACE_2, text_color=TEXT_MUTED,
            command=self.hide,
        )
        self.close_btn.grid(row=0, column=1, padx=(0, 6))
        self.grid_remove()

    def show(self, text: str, tone: str = "info", auto_hide_ms: int | None = 4000) -> None:
        bg, fg = self._TONES.get(tone, self._TONES["info"])
        self.configure(fg_color=bg)
        self.label.configure(text=text, text_color=fg)
        self.grid()
        if auto_hide_ms:
            self.after(auto_hide_ms, self.hide)

    def hide(self) -> None:
        self.grid_remove()
```

## 5. 窗内确认遮罩（替代 messagebox.askyesno）

```python
class ConfirmOverlay(ctk.CTkFrame):
    def __init__(self, master) -> None:
        super().__init__(master, fg_color=("gray80", "gray8"), corner_radius=0)
        self.grid_rowconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)
        self.grid_columnconfigure(0, weight=1)
        self.grid_columnconfigure(2, weight=1)
        card = ctk.CTkFrame(self, fg_color=SURFACE, border_width=1,
                            border_color=BORDER, corner_radius=10)
        card.grid(row=1, column=1, padx=40, pady=40, sticky="nsew")
        card.grid_columnconfigure(0, weight=1)
        self.message = ctk.CTkLabel(card, text="", font=Fonts.body,
                                    text_color=TEXT, wraplength=380, justify="left")
        self.message.grid(row=0, column=0, columnspan=2, padx=20, pady=(20, 16), sticky="w")
        self._result = False
        ctk.CTkButton(card, text="取消", fg_color=SURFACE_2, text_color=TEXT,
                      hover_color=BORDER, height=36, corner_radius=8,
                      command=lambda: self._finish(False)).grid(
            row=1, column=0, padx=(20, 6), pady=(0, 20), sticky="e")
        ctk.CTkButton(card, text="确认", fg_color=ACCENT, hover_color=ACCENT_HOVER,
                      text_color="#ffffff", height=36, corner_radius=8,
                      command=lambda: self._finish(True)).grid(
            row=1, column=1, padx=(6, 20), pady=(0, 20), sticky="e")

    def ask(self, message: str, on_done) -> None:
        self.message.configure(text=message)
        self._on_done = on_done
        self.place(relx=0, rely=0, relwidth=1, relheight=1)
        self.lift()

    def _finish(self, ok: bool) -> None:
        self.place_forget()
        self._on_done(ok)
```

## 6. 主窗口装配

```python
class AppWindow(ctk.CTk):
    def __init__(self, app) -> None:
        super().__init__()
        ctk.set_appearance_mode("dark")
        self.app = app
        self.title(f"wuwa-dx12-launcher  v{app.version}")
        self.geometry("1040x720")
        self.minsize(880, 640)
        self.configure(fg_color=BG)
        Fonts.init()
        self.grid_columnconfigure(0, weight=0)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(1, weight=1)

        self.sidebar = Sidebar(
            self,
            [("launch", "启动"), ("mods", "Mod 管理"),
             ("settings", "设置"), ("backup", "备份与回退")],
            on_select=self._navigate,
        )
        self.sidebar.grid(row=0, column=0, rowspan=2, sticky="nsw")

        self.topbar = ctk.CTkFrame(self, height=56, fg_color="transparent")
        self.topbar.grid(row=0, column=1, sticky="ew", padx=PAD_PAGE, pady=(12, 0))
        self.page_title = ctk.CTkLabel(self.topbar, text="", font=Fonts.title,
                                       text_color=TEXT, anchor="w")
        self.page_title.pack(side="left")

        self.stack = PageStack(self, app, ROUTES)
        self.stack.grid(row=1, column=1, sticky="nsew", padx=PAD_PAGE, pady=(8, PAD_PAGE))

        self._navigate("launch")

    def _navigate(self, key: str) -> None:
        self.sidebar.set_active(key)
        self.stack.show(key)
        self.page_title.configure(text=self.stack._pages[key].title)
```

## 7. 后台任务回到主线程

```python
import queue

class Poller:
    """工作线程只往队列放结果；主线程用 after 定时消费。"""

    def __init__(self, widget, interval_ms: int = 50) -> None:
        self._widget = widget
        self._q: queue.Queue = queue.Queue()
        self._interval = interval_ms
        self._closed = False
        self._poll()

    def submit(self, fn, on_done) -> None:
        import threading
        def worker() -> None:
            try:
                self._q.put((on_done, fn(), None))
            except Exception as exc:  # noqa: BLE001 - 交回主线程处理
                self._q.put((on_done, None, exc))
        threading.Thread(target=worker, daemon=True).start()

    def _poll(self) -> None:
        if self._closed:
            return
        try:
            while True:
                on_done, value, exc = self._q.get_nowait()
                if self._widget.winfo_exists():
                    on_done(value, exc)
        except queue.Empty:
            pass
        self._widget.after(self._interval, self._poll)

    def stop(self) -> None:
        self._closed = True
```
