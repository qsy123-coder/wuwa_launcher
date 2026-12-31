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


_VK_NAMES = {
    0x08: "Backspace",
    0x09: "Tab",
    0x0D: "Enter",
    0x10: "Shift",
    0x11: "Ctrl",
    0x12: "Alt",
    0x13: "Pause",
    0x14: "CapsLock",
    0x1B: "Esc",
    0x20: "Space",
    0x21: "Page Up",
    0x22: "Page Down",
    0x23: "End",
    0x24: "Home",
    0x25: "Left",
    0x26: "Up",
    0x27: "Right",
    0x28: "Down",
    0x2C: "PrintScreen",
    0x2D: "Insert",
    0x2E: "Delete",
    0x5B: "Win",
    0x5C: "Win",
    0x60: "小键盘 0",
    0x61: "小键盘 1",
    0x62: "小键盘 2",
    0x63: "小键盘 3",
    0x64: "小键盘 4",
    0x65: "小键盘 5",
    0x66: "小键盘 6",
    0x67: "小键盘 7",
    0x68: "小键盘 8",
    0x69: "小键盘 9",
    0x6A: "小键盘 *",
    0x6B: "小键盘 +",
    0x6D: "小键盘 -",
    0x6E: "小键盘 .",
    0x6F: "小键盘 /",
    0x90: "NumLock",
    0x91: "ScrollLock",
    0xC0: "`",
    0xBA: ";",
    0xBB: "=",
    0xBC: ",",
    0xBD: "-",
    0xBE: ".",
    0xBF: "/",
    0xDB: "[",
    0xDC: "\\",
    0xDD: "]",
    0xDE: "'",
}


def _vk_name(vk: int) -> str:
    if vk in _VK_NAMES:
        return _VK_NAMES[vk]
    if 0x70 <= vk <= 0x87:
        return f"F{vk - 0x6F}"
    if 0x41 <= vk <= 0x5A:
        return chr(vk)
    if 0x30 <= vk <= 0x39:
        return chr(vk)
    return f"VK {vk}"


def describe_hotkey(value: object) -> str:
    """Human-readable label for a ReShade KeyOverlay value (Home, F9, ...)."""
    text = str(value or "").strip()
    parts = [part.strip() for part in text.split(",")]
    if not parts or not parts[0].isdigit():
        return "Home"
    vk = int(parts[0])
    mods = [int(part) if part.isdigit() else 0 for part in parts[1:4]]
    mods += [0] * (3 - len(mods))
    canonical = f"{vk},{mods[0]},{mods[1]},{mods[2]}"
    for label, code in DLSS_HOTKEY_CHOICES:
        if code == canonical:
            return label.replace("（默认）", "")
    prefix = ""
    if mods[0]:
        prefix += "Ctrl + "
    if mods[1]:
        prefix += "Shift + "
    if mods[2]:
        prefix += "Alt + "
    return prefix + _vk_name(vk)


def read_dlss_hotkey(path: Path | str) -> str:
    """Read ``[INPUT] KeyOverlay`` from *path*; default Home when absent."""
    target = Path(path)
    try:
        text = target.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return DLSS_HOTKEY_DEFAULT
    section = ""
    for line in text.splitlines():
        body = line.strip()
        if body.startswith("[") and body.endswith("]"):
            section = body[1:-1].strip().lower()
            continue
        if section != "input" or "=" not in body:
            continue
        key, value = body.split("=", 1)
        if key.strip().lower() == "keyoverlay":
            parts = [p.strip() for p in value.split(",")]
            if parts and parts[0].isdigit():
                mods = [p if p in {"0", "1"} else "0" for p in parts[1:4]]
                mods += ["0"] * (3 - len(mods))
                return f"{parts[0]},{mods[0]},{mods[1]},{mods[2]}"
    return DLSS_HOTKEY_DEFAULT


def read_dlss_hotkey_label(path: Path | str) -> str:
    return describe_hotkey(read_dlss_hotkey(path))
