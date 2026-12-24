"""Native Windows file drag-and-drop for Tk windows.

Tk has no file-drop API on Windows, and the launcher runs elevated while
Explorer (the drag source) runs at medium integrity.  Windows UIPI normally
drops WM_DROPFILES from a lower-integrity window to a higher one, so besides
``DragAcceptFiles`` this calls ``ChangeWindowMessageFilterEx`` to allow
``WM_DROPFILES`` / ``WM_COPYDATA`` / ``WM_COPYGLOBALDATA`` through UIPI, then
subclasses the Tk toplevel window procedure to read the dropped paths.

The subclassed window procedure must not call back into Tk/Tcl: Windows
invokes it while Tk's main loop is inside its C event dispatch with the GIL
temporarily released, and re-entering ``widget.after(...)`` from that ctypes
callback corrupted the GIL thread state (fatal ``PyEval_RestoreThread`` ->
``abort()``) when a real Explorer drag delivered WM_DROPFILES.  Instead the
window procedure only appends the paths to ``_pending``; a Tk ``after`` poll
scheduled from normal Tk context drains the queue and invokes the callback.
"""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes
from typing import Callable

WM_DROPFILES = 0x0233
WM_COPYDATA = 0x004A
WM_COPYGLOBALDATA = 0x0049
GWLP_WNDPROC = -4
MSGFLT_ALLOW = 1

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(
    LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
)

_LIVE: dict[int, "DropTarget"] = {}


def _user32():
    user32 = ctypes.windll.user32
    user32.GetParent.restype = wintypes.HWND
    user32.GetParent.argtypes = [wintypes.HWND]
    try:
        user32.SetWindowLongPtrW.restype = ctypes.c_void_p
        user32.SetWindowLongPtrW.argtypes = [
            wintypes.HWND,
            ctypes.c_int,
            ctypes.c_void_p,
        ]
        user32.CallWindowProcW.restype = LRESULT
        user32.CallWindowProcW.argtypes = [
            ctypes.c_void_p,
            wintypes.HWND,
            wintypes.UINT,
            wintypes.WPARAM,
            wintypes.LPARAM,
        ]
    except AttributeError:
        pass
    try:
        user32.ChangeWindowMessageFilterEx.restype = wintypes.BOOL
        user32.ChangeWindowMessageFilterEx.argtypes = [
            wintypes.HWND,
            wintypes.UINT,
            wintypes.DWORD,
            ctypes.c_void_p,
        ]
    except AttributeError:
        pass
    return user32


def _shell32():
    shell32 = ctypes.windll.shell32
    shell32.DragAcceptFiles.restype = None
    shell32.DragAcceptFiles.argtypes = [wintypes.HWND, wintypes.BOOL]
    shell32.DragQueryFileW.restype = wintypes.UINT
    shell32.DragQueryFileW.argtypes = [
        ctypes.c_void_p,
        wintypes.UINT,
        wintypes.LPWSTR,
        wintypes.UINT,
    ]
    shell32.DragFinish.restype = None
    shell32.DragFinish.argtypes = [ctypes.c_void_p]
    return shell32


def _toplevel_hwnd(widget) -> int:
    """The real Win32 HWND of a Tk toplevel (TkTopLevel wrapper)."""
    root = widget.winfo_toplevel() if hasattr(widget, "winfo_toplevel") else widget
    child = int(root.winfo_id())
    parent = int(_user32().GetParent(child) or 0)
    return parent or child


def query_drop_paths(hdrop: int) -> list[str]:
    """Read the file paths from one WM_DROPFILES HDROP handle."""
    shell32 = _shell32()
    count = int(shell32.DragQueryFileW(hdrop, 0xFFFFFFFF, None, 0))
    paths: list[str] = []
    for index in range(count):
        length = int(shell32.DragQueryFileW(hdrop, index, None, 0))
        if length <= 0:
            continue
        buffer = ctypes.create_unicode_buffer(length + 1)
        shell32.DragQueryFileW(hdrop, index, buffer, length + 1)
        if buffer.value:
            paths.append(buffer.value)
    return paths


class DropTarget:
    """Accept file drops on one Tk window and call *callback(paths)*."""

    _POLL_MS = 80

    def __init__(self, widget, callback: Callable[[list[str]], None]) -> None:
        self.widget = widget
        self.callback = callback
        self.hwnd = 0
        self._old_proc = 0
        self._new_proc = None
        # Filled from the Win32 window procedure (ctypes callback); drained
        # from Tk context by _poll.  A list append is atomic under the GIL.
        self._pending: list[list[str]] = []
        self._polling = False
        if sys.platform == "win32":
            self.enable()

    def enable(self) -> None:
        if sys.platform != "win32":
            return
        self._attach()
        # Tk creates its real TkTopLevel wrapper only when the window is
        # mapped; re-check shortly after the mainloop starts and move the
        # hook to the final HWND if Tk recreated it.
        for delay in (50, 250, 800):
            try:
                self.widget.after(delay, self._recheck)
            except Exception:
                break
        self._start_poll()

    def _start_poll(self) -> None:
        if self._polling:
            return
        self._polling = True
        try:
            self.widget.after(self._POLL_MS, self._poll)
        except Exception:
            self._polling = False

    def _poll(self) -> None:
        self._polling = False
        try:
            if not self.widget.winfo_exists():
                return
        except Exception:
            return
        while self._pending:
            paths = self._pending.pop(0)
            try:
                self.callback(paths)
            except Exception:
                pass
        self._start_poll()

    def _recheck(self) -> None:
        try:
            hwnd = _toplevel_hwnd(self.widget)
        except Exception:
            return
        if hwnd != self.hwnd or not self._old_proc:
            self._attach()

    def _attach(self) -> None:
        user32 = _user32()
        shell32 = _shell32()
        try:
            hwnd = _toplevel_hwnd(self.widget)
        except Exception:
            return
        if hwnd == self.hwnd and self._old_proc:
            return
        if self._old_proc:
            self.close()
        self.hwnd = hwnd
        # Let the medium-integrity Explorer deliver drops to this elevated window.
        for message in (WM_DROPFILES, WM_COPYDATA, WM_COPYGLOBALDATA):
            try:
                user32.ChangeWindowMessageFilterEx(
                    self.hwnd, message, MSGFLT_ALLOW, None
                )
            except Exception:
                pass
        try:
            shell32.DragAcceptFiles(self.hwnd, True)
        except Exception:
            pass
        self._new_proc = WNDPROC(self._window_proc)
        try:
            old = user32.SetWindowLongPtrW(
                self.hwnd, GWLP_WNDPROC, ctypes.cast(self._new_proc, ctypes.c_void_p)
            )
        except Exception:
            old = 0
        if old:
            self._old_proc = int(old)
            _LIVE[self.hwnd] = self

    def close(self) -> None:
        if sys.platform != "win32" or not self._old_proc:
            return
        try:
            user32 = _user32()
            shell32 = _shell32()
            user32.SetWindowLongPtrW(self.hwnd, GWLP_WNDPROC, self._old_proc)
            shell32.DragAcceptFiles(self.hwnd, False)
        except Exception:
            pass
        finally:
            _LIVE.pop(self.hwnd, None)
            self._old_proc = 0
            self._new_proc = None

    def _window_proc(self, hwnd, msg, wparam, lparam):
        if msg == WM_DROPFILES:
            try:
                paths = query_drop_paths(int(wparam))
            except Exception:
                paths = []
            try:
                _shell32().DragFinish(ctypes.c_void_p(int(wparam)))
            except Exception:
                pass
            if paths:
                # Never call Tk from this ctypes callback (see module docstring).
                self._pending.append(paths)
            return 0
        try:
            return _user32().CallWindowProcW(
                ctypes.c_void_p(self._old_proc), hwnd, msg, wparam, lparam
            )
        except Exception:
            return 0


def enable_drop(widget, callback: Callable[[list[str]], None]) -> DropTarget | None:
    """Attach *callback* to file drops on *widget*'s toplevel window."""
    if sys.platform != "win32":
        return None
    try:
        target = DropTarget(widget, callback)
        widget._drop_target = target
        return target
    except Exception:
        return None
