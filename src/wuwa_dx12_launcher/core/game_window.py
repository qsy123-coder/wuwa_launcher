"""Hide the running game while Timbre describes a new Mod.

Overtone's native runtime refuses to describe a Mod while the game window is
up (it holds the runtime's files); the process-name and process-scan checks are
not the whole gate.  Timbre's WebView2 page only comes up reliably once the
game's window is really hidden: a minimized window is still ``WS_VISIBLE``
and the game restores itself, which keeps Timbre occluded and the DevTools
port from appearing.  Hide it for the couple of seconds Timbre needs, then
show and restore it.

The game runs elevated, so these calls only take effect from an elevated
launcher/bridge, which is the normal launch path.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from pathlib import Path

SW_HIDE = 0
SW_SHOW = 5
SW_MINIMIZE = 6
SW_RESTORE = 9

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def _windows_for(pid: int, visible_only: bool = True) -> list[tuple[int, str]]:
    found: list[tuple[int, str]] = []
    user32 = _user32

    def callback(hwnd, _lparam):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value != pid:
            return True
        if visible_only and not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buffer, length + 1)
        found.append((int(hwnd), buffer.value))
        return True

    user32.EnumWindows(_enum_proc(callback), 0)
    return found


def find_game_window(pid: int) -> int | None:
    """The game's visible top-level window, preferring one with a title."""
    if not pid:
        return None
    windows = _windows_for(pid)
    if not windows:
        return None
    titled = [item for item in windows if item[1].strip()]
    return (titled or windows)[0][0]


def window_visible(hwnd: int | None) -> bool:
    if not hwnd:
        return False
    try:
        return bool(_user32.IsWindowVisible(wintypes.HWND(hwnd)))
    except OSError:
        return False


def hide_game_window(pid: int) -> int | None:
    """Hide the game's main window; returns its handle for :func:`show`."""
    hwnd = find_game_window(pid)
    if hwnd is None:
        return None
    try:
        _user32.ShowWindow(wintypes.HWND(hwnd), SW_HIDE)
    except OSError:
        return None
    return hwnd


def keep_hidden(hwnd: int | None) -> bool:
    """Re-hide a window the game may have shown again; True when hidden."""
    if not hwnd:
        return False
    try:
        _user32.ShowWindow(wintypes.HWND(hwnd), SW_HIDE)
        return not _user32.IsWindowVisible(wintypes.HWND(hwnd))
    except OSError:
        return False


def show_game_window(hwnd: int | None) -> None:
    if not hwnd:
        return
    try:
        _user32.ShowWindow(wintypes.HWND(hwnd), SW_SHOW)
        _user32.ShowWindow(wintypes.HWND(hwnd), SW_RESTORE)
        _user32.SetForegroundWindow(wintypes.HWND(hwnd))
    except OSError:
        pass


def minimize_game_window(pid: int) -> int | None:
    """Fallback: minimize the game window; returns its handle to restore."""
    hwnd = find_game_window(pid)
    if hwnd is None:
        return None
    try:
        _user32.ShowWindow(wintypes.HWND(hwnd), SW_MINIMIZE)
    except OSError:
        return None
    return hwnd


def restore_game_window(hwnd: int | None) -> None:
    if not hwnd:
        return
    try:
        _user32.ShowWindow(wintypes.HWND(hwnd), SW_RESTORE)
    except OSError:
        pass
