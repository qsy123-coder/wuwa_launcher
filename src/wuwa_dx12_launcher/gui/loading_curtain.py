"""An opaque, independently composited child above the entire Tk client."""

from __future__ import annotations

import ctypes as c
import math
import os
from ctypes import wintypes as w
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .click_overlay import _BITMAPINFO, _PAINTSTRUCT, _WNDCLASSW, _WNDPROC


def _frames(scale):
    width, height = round(240 * scale), round(108 * scale)
    font_path = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts/msyh.ttc"
    try:
        font = ImageFont.truetype(str(font_path), round(16 * scale))
        label = "正在加载"
    except OSError:
        font, label = ImageFont.load_default(), "Loading..."
    frames = []
    for step in range(20):
        image = Image.new("RGB", (width, height), "white")
        draw = ImageDraw.Draw(image)
        for col in range(-3, 4):
            amplitude = (1 + math.cos(math.tau * (step / 20 - col / 8))) / 2
            x = width // 2 + round(col * 10 * scale)
            y = round(35 * scale)
            h = round((4 + 14 * amplitude) * scale)
            r = round(2 * scale)
            draw.rounded_rectangle((x-r, y-h, x+r, y+h), radius=r,
                                   fill="#ff3366" if amplitude > .7 else "#191919")
        draw.text((width // 2, round(80 * scale)), label, font=font, anchor="mm", fill="black")
        frames.append(image.tobytes("raw", "BGRX"))
    return width, height, frames


class LoadingCurtain:
    """Use native paint/timer messages even inside a blocking Windows file picker."""

    def __init__(self, widget):
        self.u = u = c.WinDLL("user32", use_last_error=True)
        self.g = c.WinDLL("gdi32")
        self.k = c.WinDLL("kernel32")
        self.k.GetModuleHandleW.restype = c.c_void_p
        u.GetAncestor.restype = u.CreateWindowExW.restype = u.BeginPaint.restype = c.c_void_p
        u.DefWindowProcW.restype = c.c_ssize_t
        u.DefWindowProcW.argtypes = [w.HWND, w.UINT, c.c_size_t, c.c_ssize_t]
        self.parent = w.HWND(u.GetAncestor(w.HWND(widget.winfo_id()), 2))
        self.width, self.height, self.frames = _frames(u.GetDpiForWindow(self.parent) / 96 or 1)
        self._rect = w.RECT()
        self.index = 0
        self.info = _BITMAPINFO()
        header = self.info.bmiHeader
        header.biSize = c.sizeof(header)
        header.biWidth, header.biHeight = self.width, -self.height
        header.biPlanes, header.biBitCount = 1, 32
        self.proc = _WNDPROC(self._message)
        self.name = f"WuWaLoading{id(self)}"
        self.instance = c.c_void_p(self.k.GetModuleHandleW(None))
        wc = _WNDCLASSW()
        wc.hInstance, wc.lpszClassName = self.instance, self.name
        wc.lpfnWndProc = c.cast(self.proc, c.c_void_p)
        wc.hbrBackground = 6  # COLOR_WINDOW + 1
        if not u.RegisterClassW(c.byref(wc)):
            raise c.WinError(c.get_last_error())
        # WS_EX_LAYERED keeps Tk painting behind us. A child follows its owner
        # through minimize/restore without creating another taskbar entry.
        self.hwnd = w.HWND(u.CreateWindowExW(
            0x08080000, self.name, "", 0x44000000, 0, 0, 1, 1,
            self.parent, None, self.instance, None))
        if not self.hwnd or not u.SetLayeredWindowAttributes(self.hwnd, 0, 255, 2):
            error = c.get_last_error()
            self.close()
            raise c.WinError(error)
        self.visible = False
        self.size = (widget.winfo_width(), widget.winfo_height())

    def _message(self, raw, msg, wp, lp):
        hwnd = w.HWND(raw)
        if msg == 0x113:  # WM_TIMER
            self.index = (self.index + 1) % len(self.frames)
            self.u.InvalidateRect(hwnd, c.byref(self._rect), False)
            return 0
        if msg == 0x0F:  # WM_PAINT
            ps = _PAINTSTRUCT()
            dc = w.HDC(self.u.BeginPaint(hwnd, c.byref(ps)))
            try:
                if not self.u.EqualRect(c.byref(ps.rcPaint), c.byref(self._rect)):
                    self.u.FillRect(dc, c.byref(ps.rcPaint), 6)
                self.g.SetDIBitsToDevice(dc, self._rect.left, self._rect.top,
                                         self.width, self.height, 0, 0, 0, self.height,
                                         self.frames[self.index], c.byref(self.info), 0)
            finally:
                self.u.EndPaint(hwnd, c.byref(ps))
            return 0
        if msg == 0x14:  # WM_ERASEBKGND
            return 1
        return self.u.DefWindowProcW(hwnd, msg, wp, lp)

    def show(self, animate=True):
        rect = w.RECT()
        if not self.u.IsIconic(self.parent) and self.u.GetClientRect(self.parent, c.byref(rect)):
            if rect.right > 1 and rect.bottom > 1:
                self.size = (rect.right, rect.bottom)
        width, height = self.size
        x, y = (width-self.width)//2, (height-self.height)//2
        self._rect = w.RECT(x, y, x+self.width, y+self.height)
        self.opacity(255)
        self.u.SetWindowPos(self.hwnd, None, 0, 0, width, height, 0x0050)
        self.visible = True
        self.u.InvalidateRect(self.hwnd, None, False)
        self.u.UpdateWindow(self.hwnd)
        if animate:
            self.u.SetTimer(self.hwnd, 1, 40, None)
        else:
            self.u.KillTimer(self.hwnd, 1)

    def opacity(self, alpha):
        self.u.SetLayeredWindowAttributes(self.hwnd, 0, alpha, 2)

    def hide(self):
        self.u.KillTimer(self.hwnd, 1)
        self.u.ShowWindow(self.hwnd, 0)
        self.visible = False

    def close(self):
        if self.hwnd and self.u.IsWindow(self.hwnd):
            self.u.DestroyWindow(self.hwnd)
        self.u.UnregisterClassW(self.name, self.instance)
