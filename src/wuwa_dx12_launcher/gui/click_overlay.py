"""Click-through snapshot overlay used to make in-place UI updates atomic.

Tk paints every widget into its own child HWND.  When a click changes many
widgets at once (mode cards, toggles, ...), DWM can compose partial states for
several frames.  We capture the surface pixels just before the click handler
runs, cover the surface with that snapshot while Tk repaints behind it, and
remove the snapshot only after the repaint has finished.
"""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

if sys.platform == "win32":
    _user32 = ctypes.windll.user32
    _gdi32 = ctypes.windll.gdi32
    _kernel32 = ctypes.windll.kernel32
else:  # pragma: no cover - Windows-only UI helper
    _user32 = _gdi32 = _kernel32 = None


class _WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", ctypes.c_uint),
        ("lpfnWndProc", ctypes.c_void_p),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", ctypes.c_void_p),
        ("hIcon", ctypes.c_void_p),
        ("hCursor", ctypes.c_void_p),
        ("hbrBackground", ctypes.c_void_p),
        ("lpszMenuName", ctypes.c_wchar_p),
        ("lpszClassName", ctypes.c_wchar_p),
    ]


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", ctypes.c_uint32),
        ("biWidth", ctypes.c_int32),
        ("biHeight", ctypes.c_int32),
        ("biPlanes", ctypes.c_uint16),
        ("biBitCount", ctypes.c_uint16),
        ("biCompression", ctypes.c_uint32),
        ("biSizeImage", ctypes.c_uint32),
        ("biXPelsPerMeter", ctypes.c_int32),
        ("biYPelsPerMeter", ctypes.c_int32),
        ("biClrUsed", ctypes.c_uint32),
        ("biClrImportant", ctypes.c_uint32),
    ]


class _BITMAPINFO(ctypes.Structure):
    _fields_ = [
        ("bmiHeader", _BITMAPINFOHEADER),
        ("bmiColors", ctypes.c_uint32 * 3),
    ]


class _PAINTSTRUCT(ctypes.Structure):
    _fields_ = [
        ("hdc", ctypes.c_void_p),
        ("fErase", wintypes.BOOL),
        ("rcPaint", wintypes.RECT),
        ("fRestore", wintypes.BOOL),
        ("fIncUpdate", wintypes.BOOL),
        ("rgbReserved", ctypes.c_byte * 32),
    ]


_WNDPROC = ctypes.WINFUNCTYPE(
    ctypes.c_ssize_t, ctypes.c_void_p, ctypes.c_uint,
    ctypes.c_size_t, ctypes.c_ssize_t,
)


class ClickAtomicOverlay:
    """One reusable snapshot window for the current surface."""

    _CLASS_NAME = "WuWaLauncherAtomicOverlay"

    def __init__(self) -> None:
        self._hwnd = 0
        self._mem_dc = 0
        self._bmp = 0
        self._old_bmp = 0
        self._width = 0
        self._height = 0
        self._src_width = 0
        self._src_height = 0
        self._proc = None
        self._visible = False
        self._ready = False
        if sys.platform != "win32":
            return
        self._setup_api()
        hinstance = _kernel32.GetModuleHandleW(None)
        self._instance = hinstance
        self._proc = _WNDPROC(self._wnd_proc)
        wc = _WNDCLASSW()
        wc.style = 0
        wc.lpfnWndProc = ctypes.cast(self._proc, ctypes.c_void_p).value
        wc.cbClsExtra = 0
        wc.cbWndExtra = 0
        wc.hInstance = hinstance
        wc.hIcon = 0
        wc.hCursor = 0
        wc.hbrBackground = 0
        wc.lpszMenuName = None
        wc.lpszClassName = self._CLASS_NAME
        _user32.RegisterClassW(ctypes.byref(wc))
        ex = 0x08000000 | 0x00000080 | 0x00000020  # NOACTIVATE|TOOLWINDOW|TRANSPARENT
        style = 0x80000000  # WS_POPUP
        self._hwnd = int(_user32.CreateWindowExW(
            ex, self._CLASS_NAME, "", style,
            0, 0, 10, 10, 0, 0, hinstance, None,
        ) or 0)
        self._ready = bool(self._hwnd)

    @staticmethod
    def _setup_api() -> None:
        u = _user32
        g = _gdi32
        u.RegisterClassW.restype = wintypes.ATOM
        u.RegisterClassW.argtypes = [ctypes.c_void_p]
        u.CreateWindowExW.restype = ctypes.c_void_p
        u.CreateWindowExW.argtypes = [
            ctypes.c_uint32, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint32,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
        ]
        u.DefWindowProcW.restype = ctypes.c_ssize_t
        u.DefWindowProcW.argtypes = [
            ctypes.c_void_p, ctypes.c_uint32, ctypes.c_size_t, ctypes.c_ssize_t,
        ]
        u.SetWindowLongPtrW.restype = ctypes.c_ssize_t
        u.SetWindowLongPtrW.argtypes = [
            ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t,
        ]
        u.GetWindowLongPtrW.restype = ctypes.c_ssize_t
        u.GetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int]
        u.SetWindowPos.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            ctypes.c_uint32,
        ]
        u.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
        u.UpdateWindow.argtypes = [ctypes.c_void_p]
        u.InvalidateRect.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(wintypes.RECT), wintypes.BOOL,
        ]
        u.BeginPaint.restype = ctypes.c_void_p
        u.BeginPaint.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(_PAINTSTRUCT),
        ]
        u.EndPaint.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(_PAINTSTRUCT),
        ]
        u.GetDC.restype = ctypes.c_void_p
        u.GetDC.argtypes = [ctypes.c_void_p]
        u.ReleaseDC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        u.GetClientRect.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(wintypes.RECT),
        ]
        u.ClientToScreen.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(wintypes.POINT),
        ]
        u.GetAncestor.restype = ctypes.c_void_p
        u.GetAncestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]

        g.CreateCompatibleDC.restype = ctypes.c_void_p
        g.CreateCompatibleDC.argtypes = [ctypes.c_void_p]
        g.CreateDIBSection.restype = ctypes.c_void_p
        g.CreateDIBSection.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(_BITMAPINFO), ctypes.c_uint,
            ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p, ctypes.c_uint32,
        ]
        g.SelectObject.restype = ctypes.c_void_p
        g.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        g.DeleteObject.argtypes = [ctypes.c_void_p]
        g.DeleteDC.argtypes = [ctypes.c_void_p]
        g.BitBlt.argtypes = [
            ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_uint32,
        ]
        g.StretchBlt.argtypes = [
            ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            ctypes.c_uint32,
        ]

        _kernel32.GetModuleHandleW.restype = ctypes.c_void_p
        _kernel32.GetModuleHandleW.argtypes = [ctypes.c_wchar_p]

    def _wnd_proc(self, hwnd, msg, wparam, lparam):
        try:
            if msg == 0x000F:  # WM_PAINT
                ps = _PAINTSTRUCT()
                hdc = _user32.BeginPaint(hwnd, ctypes.byref(ps))
                if hdc and self._mem_dc and self._width and self._height:
                    if (
                        self._src_width == self._width
                        and self._src_height == self._height
                    ):
                        _gdi32.BitBlt(
                            hdc, 0, 0, self._width, self._height,
                            self._mem_dc, 0, 0, 0x00CC0020,
                        )
                    else:
                        _gdi32.StretchBlt(
                            hdc, 0, 0, self._width, self._height,
                            self._mem_dc, 0, 0,
                            self._src_width, self._src_height,
                            0x00CC0020,
                        )
                _user32.EndPaint(hwnd, ctypes.byref(ps))
                return 0
            if msg == 0x0014:  # WM_ERASEBKGND
                return 1
            if msg == 0x0084:  # WM_NCHITTEST
                return -1  # HTTRANSPARENT: clicks pass through
            if msg == 0x0021:  # WM_MOUSEACTIVATE
                return 3  # MA_NOACTIVATE
        except Exception:
            pass
        try:
            return _user32.DefWindowProcW(hwnd, msg, wparam, lparam)
        except Exception:
            return 0

    @property
    def visible(self) -> bool:
        return self._visible

    @staticmethod
    def top_hwnd(widget) -> int:
        try:
            return int(_user32.GetAncestor(
                ctypes.c_void_p(int(widget.winfo_id())), 2
            ) or 0)
        except Exception:
            return 0

    @property
    def has_snapshot(self) -> bool:
        return bool(self._mem_dc and self._src_width and self._src_height)

    def _ensure_surface(self, width: int, height: int) -> bool:
        if width <= 0 or height <= 0:
            return False
        if (
            self._mem_dc
            and self._src_width == width
            and self._src_height == height
        ):
            self._width = width
            self._height = height
            return True
        if self._mem_dc:
            if self._old_bmp:
                _gdi32.SelectObject(self._mem_dc, self._old_bmp)
            if self._bmp:
                _gdi32.DeleteObject(self._bmp)
            _gdi32.DeleteDC(self._mem_dc)
            self._mem_dc = self._bmp = self._old_bmp = 0
        screen_dc = _user32.GetDC(None)
        self._mem_dc = _gdi32.CreateCompatibleDC(screen_dc)
        if screen_dc:
            _user32.ReleaseDC(None, screen_dc)
        if not self._mem_dc:
            return False
        bmi = _BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = width
        bmi.bmiHeader.biHeight = -height  # top-down
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = 0
        bits = ctypes.c_void_p()
        self._bmp = int(_gdi32.CreateDIBSection(
            self._mem_dc, ctypes.byref(bmi), 0,
            ctypes.byref(bits), 0, 0,
        ) or 0)
        if not self._bmp:
            _gdi32.DeleteDC(self._mem_dc)
            self._mem_dc = 0
            return False
        self._old_bmp = _gdi32.SelectObject(self._mem_dc, self._bmp)
        self._src_width = width
        self._src_height = height
        self._width = width
        self._height = height
        return True

    def capture_snapshot(self, top_widget):
        """Capture the surface pixels into the reusable bitmap (no show)."""
        if not self._ready:
            return None
        try:
            hwnd = self.top_hwnd(top_widget)
            if not hwnd:
                return None
            cr = wintypes.RECT()
            pt = wintypes.POINT(0, 0)
            if not _user32.GetClientRect(ctypes.c_void_p(hwnd), ctypes.byref(cr)):
                return None
            if not _user32.ClientToScreen(ctypes.c_void_p(hwnd), ctypes.byref(pt)):
                return None
            width, height = cr.right, cr.bottom
            if width <= 0 or height <= 0:
                return None
            if not self._ensure_surface(width, height):
                return None
            screen_dc = _user32.GetDC(None)
            if not screen_dc:
                return None
            try:
                _gdi32.BitBlt(
                    self._mem_dc, 0, 0, width, height,
                    screen_dc, pt.x, pt.y, 0x00CC0020,
                )
            finally:
                _user32.ReleaseDC(None, screen_dc)
            return (pt.x, pt.y, width, height)
        except Exception:
            return None

    def capture_and_show(self, top_widget) -> bool:
        """Capture the surface, cover it with the snapshot, and show it."""
        rect = self.capture_snapshot(top_widget)
        if rect is None:
            return False
        return self.show_window_at(*rect)

    def set_owner(self, owner_hwnd: int) -> None:
        """Tie the snapshot window to the launcher so minimize hides it."""
        if not self._ready or not owner_hwnd:
            return
        try:
            _user32.SetWindowLongPtrW(self._hwnd, -8, int(owner_hwnd))
        except Exception:
            pass

    def show_window_at(self, x: int, y: int, width: int, height: int) -> bool:
        if not self._ready or not self.has_snapshot:
            return False
        try:
            self._width = max(1, int(width))
            self._height = max(1, int(height))
            _user32.SetWindowPos(
                self._hwnd, -1, int(x), int(y), self._width, self._height,
                0x0010 | 0x0040,  # HWND_TOPMOST | NOACTIVATE | SHOWWINDOW
            )
            _user32.InvalidateRect(self._hwnd, None, True)
            _user32.UpdateWindow(self._hwnd)
            self._visible = True
            return True
        except Exception:
            return False

    def resize_to(self, x: int, y: int, width: int, height: int) -> None:
        if not self._ready or not self._visible:
            return
        try:
            self._width = max(1, int(width))
            self._height = max(1, int(height))
            _user32.SetWindowPos(
                self._hwnd, -1, int(x), int(y), self._width, self._height,
                0x0010 | 0x0040,
            )
            _user32.InvalidateRect(self._hwnd, None, True)
            _user32.UpdateWindow(self._hwnd)
        except Exception:
            pass

    def hide(self) -> None:
        if not self._ready or not self._visible:
            return
        try:
            _user32.ShowWindow(self._hwnd, 0)
        except Exception:
            pass
        self._visible = False
