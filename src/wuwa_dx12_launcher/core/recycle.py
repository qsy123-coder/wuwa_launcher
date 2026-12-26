"""Send a Mod folder to the Windows Recycle Bin (legacy backend fallback)."""

from __future__ import annotations

import ctypes
import os
from ctypes import wintypes
from pathlib import Path

FO_DELETE = 3
FOF_SILENT = 0x0004
FOF_NOCONFIRMATION = 0x0010
FOF_ALLOWUNDO = 0x0040
FOF_NOERRORUI = 0x0400


class _SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("wFunc", wintypes.UINT),
        ("pFrom", ctypes.c_void_p),
        ("pTo", ctypes.c_void_p),
        ("fFlags", wintypes.WORD),
        ("fAnyOperationsAborted", wintypes.BOOL),
        ("hNameMappings", ctypes.c_void_p),
        ("lpszProgressTitle", ctypes.c_wchar_p),
    ]


def send_to_recycle_bin(path: Path | str) -> bool:
    """Move *path* (file or folder) to the Recycle Bin.

    Returns True only when Windows reported success and the source path is
    gone.  The native Timbre ``delete_mods`` command is preferred in the
    normal backend; this is the fallback for the legacy folder manager.
    """
    target = Path(path)
    if not target.exists():
        return False
    if os.name != "nt":
        return False
    try:
        text = str(target.resolve())
        buffer = ctypes.create_unicode_buffer(len(text) + 2)
        for index, char in enumerate(text):
            buffer[index] = char
        operation = _SHFILEOPSTRUCTW()
        operation.hwnd = None
        operation.wFunc = FO_DELETE
        operation.pFrom = ctypes.cast(buffer, ctypes.c_void_p)
        operation.pTo = None
        operation.fFlags = (
            FOF_ALLOWUNDO
            | FOF_NOCONFIRMATION
            | FOF_SILENT
            | FOF_NOERRORUI
        )
        operation.fAnyOperationsAborted = False
        operation.hNameMappings = None
        operation.lpszProgressTitle = None
        shell32 = ctypes.windll.shell32
        shell32.SHFileOperationW.argtypes = [
            ctypes.POINTER(_SHFILEOPSTRUCTW)
        ]
        shell32.SHFileOperationW.restype = ctypes.c_int
        result = shell32.SHFileOperationW(ctypes.byref(operation))
        return int(result) == 0 and not target.exists()
    except Exception:
        return False
