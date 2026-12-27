"""Enumerate visible windows (with child texts) and capture screenshots.

The Overtone client can show a standard ``#32770`` message box whose title is
empty; the actual error text lives in child controls (``Static``/``DirectUIHWND``)
and never reaches ``Client.log``.  The process watcher and the diagnostics
bundle use this module to record the window list, the control texts and a PNG
of the dialog so the message can be read offline.
"""

from __future__ import annotations

import ctypes
import os
from pathlib import Path
from typing import Any

WM_GETTEXT = 0x000D
WM_GETTEXTLENGTH = 0x000E
SMTO_ABORTIFHUNG = 0x0002
GW_OWNER = 4
SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

if os.name == "nt":
    from ctypes import wintypes

    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _user32.SendMessageTimeoutW.argtypes = [
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
        wintypes.UINT,
        wintypes.UINT,
        ctypes.POINTER(ctypes.c_size_t),
    ]
    _user32.SendMessageTimeoutW.restype = ctypes.c_ssize_t
    _user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    _user32.GetWindowTextLengthW.restype = ctypes.c_int
    _user32.GetWindowTextW.argtypes = [
        wintypes.HWND,
        wintypes.LPWSTR,
        ctypes.c_int,
    ]
    _user32.GetWindowTextW.restype = ctypes.c_int
    _user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _user32.GetClassNameW.restype = ctypes.c_int
    _user32.GetWindowRect.argtypes = [
        wintypes.HWND,
        ctypes.POINTER(wintypes.RECT),
    ]
    _user32.GetWindowRect.restype = wintypes.BOOL
    _user32.GetWindowThreadProcessId.argtypes = [
        wintypes.HWND,
        ctypes.POINTER(wintypes.DWORD),
    ]
    _user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    _user32.IsWindowVisible.argtypes = [wintypes.HWND]
    _user32.IsWindowVisible.restype = wintypes.BOOL
    _user32.IsWindowEnabled.argtypes = [wintypes.HWND]
    _user32.IsWindowEnabled.restype = wintypes.BOOL
    _user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
    _user32.GetWindow.restype = wintypes.HWND
    _enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def _class_name(hwnd: int) -> str:
    try:
        buffer = ctypes.create_unicode_buffer(256)
        _user32.GetClassNameW(wintypes.HWND(hwnd), buffer, 256)
        return buffer.value
    except Exception:  # noqa: BLE001
        return ""


def _read_send_message_text(hwnd: int) -> str:
    """Cross-process ``WM_GETTEXT`` (works for Static/Button/Edit controls)."""
    try:
        result = ctypes.c_size_t(0)
        ok = _user32.SendMessageTimeoutW(
            wintypes.HWND(hwnd),
            WM_GETTEXTLENGTH,
            0,
            0,
            SMTO_ABORTIFHUNG,
            150,
            ctypes.byref(result),
        )
        if not ok:
            return ""
        length = int(result.value)
        if length <= 0:
            return ""
        length = min(length, 4096)
        buffer = ctypes.create_unicode_buffer(length + 2)
        pointer = ctypes.cast(buffer, ctypes.c_void_p).value
        ok = _user32.SendMessageTimeoutW(
            wintypes.HWND(hwnd),
            WM_GETTEXT,
            length + 1,
            int(pointer or 0),
            SMTO_ABORTIFHUNG,
            150,
            ctypes.byref(result),
        )
        if not ok:
            return ""
        return buffer.value
    except Exception:  # noqa: BLE001
        return ""


def _window_text(hwnd: int) -> str:
    text = ""
    try:
        length = _user32.GetWindowTextLengthW(wintypes.HWND(hwnd))
        if length > 0:
            length = min(length, 4096)
            buffer = ctypes.create_unicode_buffer(length + 2)
            _user32.GetWindowTextW(wintypes.HWND(hwnd), buffer, length + 2)
            text = buffer.value
    except Exception:  # noqa: BLE001
        text = ""
    if not text:
        text = _read_send_message_text(hwnd)
    return " ".join(text.split())[:2000]


def _window_rect(hwnd: int) -> tuple[int, int, int, int] | None:
    try:
        rect = wintypes.RECT()
        if not _user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(rect)):
            return None
        return (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom))
    except Exception:  # noqa: BLE001
        return None


def _child_texts(hwnd: int, limit: int = 40) -> list[dict[str, str]]:
    found: list[dict[str, str]] = []
    seen: set[str] = set()
    if os.name != "nt":
        return found

    def callback(child, _lparam):  # type: ignore[no-untyped-def]
        try:
            if not _user32.IsWindowVisible(child):
                return True
            text = " ".join(_window_text(int(child)).split())[:1000]
            if text and text not in seen:
                seen.add(text)
                found.append({"class": _class_name(int(child)), "text": text})
                if len(found) >= limit:
                    return False
        except Exception:  # noqa: BLE001
            pass
        return True

    try:
        _user32.EnumChildWindows(hwnd, _enum_proc(callback), 0)
    except Exception:  # noqa: BLE001
        pass
    return found


def enumerate_windows(
    pids: set[int] | None = None,
    visible_only: bool = True,
    max_windows: int = 300,
    collect_children: bool | None = None,
) -> list[dict[str, Any]]:
    """Return top-level windows, with child control texts for dialogs."""
    if os.name != "nt":
        return []
    target_pids = {int(pid) for pid in pids} if pids else None
    rows: list[dict[str, Any]] = []

    def callback(hwnd, _lparam):  # type: ignore[no-untyped-def]
        if len(rows) >= max_windows:
            return False
        try:
            pid = wintypes.DWORD(0)
            _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            owner_pid = int(pid.value)
            if target_pids is not None and owner_pid not in target_pids:
                return True
            visible = bool(_user32.IsWindowVisible(hwnd))
            if visible_only and not visible:
                return True
            cls = _class_name(int(hwnd))
            title = _window_text(int(hwnd))
            rect = _window_rect(int(hwnd)) or (0, 0, 0, 0)
            owner_handle = _user32.GetWindow(hwnd, GW_OWNER)
            row: dict[str, Any] = {
                "hwnd": f"0x{int(hwnd):x}",
                "pid": owner_pid,
                "title": title,
                "class": cls,
                "visible": visible,
                "enabled": bool(_user32.IsWindowEnabled(hwnd)),
                "rect": [rect[0], rect[1], rect[2], rect[3]],
                "owner": f"0x{int(owner_handle):x}" if owner_handle else "",
            }
            width = rect[2] - rect[0]
            height = rect[3] - rect[1]
            if collect_children is not None:
                want_children = bool(collect_children)
            else:
                want_children = (
                    target_pids is not None
                    or cls == "#32770"
                    or not title.strip()
                    or (0 < width <= 1200 and 0 < height <= 900)
                )
            if want_children and cls != "#32768":  # skip system menu popups
                texts = _child_texts(int(hwnd))
                if texts:
                    row["texts"] = texts
                    row["text"] = "\n".join(item["text"] for item in texts)
            rows.append(row)
        except Exception:  # noqa: BLE001
            pass
        return True

    try:
        _user32.EnumWindows(_enum_proc(callback), 0)
    except Exception:  # noqa: BLE001
        return []
    rows.sort(key=lambda item: (int(item.get("pid") or 0), str(item.get("class") or "")))
    return rows


def capture_window_png(
    hwnd: int,
    path: Path | str,
    rect: tuple[int, int, int, int] | list[int] | None = None,
    margin: int = 8,
) -> bool:
    """Grab the on-screen pixels of *hwnd* into a PNG; never raises."""
    if os.name != "nt":
        return False
    try:
        box = tuple(int(v) for v in rect) if rect else _window_rect(int(hwnd))
        if not box or len(box) != 4:
            return False
        left, top, right, bottom = box
        if right - left < 8 or bottom - top < 8:
            return False
        virtual_x = int(_user32.GetSystemMetrics(SM_XVIRTUALSCREEN))
        virtual_y = int(_user32.GetSystemMetrics(SM_YVIRTUALSCREEN))
        virtual_w = int(_user32.GetSystemMetrics(SM_CXVIRTUALSCREEN))
        virtual_h = int(_user32.GetSystemMetrics(SM_CYVIRTUALSCREEN))
        if virtual_w > 0 and virtual_h > 0:
            left = max(virtual_x, left - margin)
            top = max(virtual_y, top - margin)
            right = min(virtual_x + virtual_w, right + margin)
            bottom = min(virtual_y + virtual_h, bottom + margin)
        if right - left < 8 or bottom - top < 8:
            return False
        try:
            from PIL import ImageGrab
        except Exception:  # noqa: BLE001
            return False
        target = Path(path)
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            return False
        attempts = (
            {"all_screens": True, "include_layered_windows": True},
            {"all_screens": True},
            {},
        )
        for kwargs in attempts:
            try:
                image = ImageGrab.grab(
                    bbox=(left, top, right, bottom), **kwargs
                )
                image.save(target, format="PNG")
                if target.is_file() and target.stat().st_size > 0:
                    return True
            except Exception:  # noqa: BLE001
                continue
    except Exception:  # noqa: BLE001
        return False
    return False
