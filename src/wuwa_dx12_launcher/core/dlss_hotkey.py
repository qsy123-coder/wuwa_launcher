"""DLSS 5 NR panel hotkey (ReShade overlay key) for DX12 Overtone.

The DLSS 5 NR panel is opened by ReShade's overlay shortcut, stored as
``[INPUT] KeyOverlay=<vk>,<ctrl>,<shift>,<alt>`` in ``Win64\\ReShade.ini``.
The launcher stores the chosen binding in ``config.overtone_dlss_hotkey`` and
writes it into the seed and the live file on save/startup.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from . import startup_log
from .win32 import set_readonly

DLSS_HOTKEY_DEFAULT = "36,0,0,0"

# label -> ReShade KeyOverlay value (VK, Ctrl, Shift, Alt)
DLSS_HOTKEY_CHOICES: tuple[tuple[str, str], ...] = (
    ("Home（默认）", "36,0,0,0"),
    ("Insert", "45,0,0,0"),
    ("小键盘 0（Insert，NumLock 开）", "96,0,0,0"),
    ("Delete", "46,0,0,0"),
    ("End", "35,0,0,0"),
    ("Page Up", "33,0,0,0"),
    ("Page Down", "34,0,0,0"),
    ("F8", "119,0,0,0"),
    ("F9", "120,0,0,0"),
    ("F10", "121,0,0,0"),
    ("Ctrl + Home", "36,1,0,0"),
    ("Ctrl + Insert", "45,1,0,0"),
    ("Ctrl + End", "35,1,0,0"),
)

_ALLOWED = {code for _label, code in DLSS_HOTKEY_CHOICES}
_LABEL_BY_CODE = {code: label for label, code in DLSS_HOTKEY_CHOICES}


def normalize_hotkey(value: object) -> str:
    text = str(value or "").strip()
    return text if text in _ALLOWED else DLSS_HOTKEY_DEFAULT


def hotkey_label(value: object) -> str:
    code = normalize_hotkey(value)
    return _LABEL_BY_CODE.get(code, DLSS_HOTKEY_CHOICES[0][0])


def hotkey_code_from_label(label: object) -> str:
    text = str(label or "")
    for name, code in DLSS_HOTKEY_CHOICES:
        if name == text:
            return code
    return DLSS_HOTKEY_DEFAULT


def overtone_reshade_ini_text(hotkey: object = DLSS_HOTKEY_DEFAULT) -> str:
    code = normalize_hotkey(hotkey)
    return (
        "[GENERAL]\nPerformanceMode=0\n\n"
        f"[ADDON]\nAddonPath=.\n\n"
        f"[INPUT]\nKeyOverlay={code}\n"
    )


def _set_key_overlay(text: str, hotkey: str) -> str:
    lines = text.splitlines(keepends=True)
    section = ""
    changed = False
    for index, line in enumerate(lines):
        body = line.rstrip("\r\n")
        ending = line[len(body):]
        stripped = body.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            section = stripped[1:-1].strip().lower()
            continue
        if section != "input":
            continue
        key = body.split("=", 1)[0].strip().lower()
        if key == "keyoverlay":
            new_body = f"KeyOverlay={hotkey}"
            if new_body != body:
                lines[index] = new_body + ending
                changed = True
            break
    else:
        # No KeyOverlay line in [INPUT] (or no [INPUT] section): leave the
        # file untouched; ReShade seeds always contain one.
        return text
    return "".join(lines) if changed else text


def apply_dlss_hotkey(path: Path | str, hotkey: object = DLSS_HOTKEY_DEFAULT) -> bool:
    """Write *hotkey* into the ``[INPUT] KeyOverlay`` line of *path*.

    Rewrites any existing KeyOverlay value; other sections and lines are kept.
    Returns True when the file changed.
    """
    target = Path(path)
    code = normalize_hotkey(hotkey)
    try:
        raw = target.read_bytes()
    except OSError:
        return False
    bom = raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8-sig", errors="replace")
    updated = _set_key_overlay(text, code)
    if updated == text:
        return False
    data = updated.encode("utf-8")
    if bom:
        data = b"\xef\xbb\xbf" + data
    set_readonly(target, False)
    handle = tempfile.NamedTemporaryFile(
        "wb", dir=str(target.parent), prefix=f".{target.name}-", suffix=".tmp", delete=False
    )
    temp_path = Path(handle.name)
    try:
        with handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, target)
    finally:
        if temp_path.exists():
            try:
                temp_path.unlink()
            except OSError:
                pass
    startup_log.log(f"dlss5-nr: 已设置 DLSS 面板快捷键 {code}: {target}")
    return True
