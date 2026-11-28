"""Keep 3DMigoto's log switch readable for diagnostics.

A tree that ships ``[Logging] log_level = disabled`` produces no
``d3d11_log.txt`` at all.  Every "did 3DMigoto hook the swap chain" question
then becomes unanswerable - and a missing log looks exactly like a failed
injection.  The launcher therefore turns logging back on (once, with the
original file kept beside it).
"""

from __future__ import annotations

import re
from pathlib import Path

from . import startup_log

BACKUP_SUFFIX = ".before-logging"
SECTION = "logging"
KEY = "log_level"
DISABLED_VALUES = {"disabled", "none", "off", "0"}
_SECTION_RE = re.compile(r"^\s*\[([^\]]+)\]\s*$")


def _lines(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    return text.splitlines(keepends=True)


def _logging_value(path: Path | str, key: str) -> str:
    target = Path(path)
    try:
        lines = _lines(target)
    except OSError:
        return ""
    section = ""
    for line in lines:
        body = line.rstrip("\r\n")
        match = _SECTION_RE.match(body)
        if match:
            section = match.group(1).strip().lower()
            continue
        if section != SECTION or "=" not in body:
            continue
        existing, value = body.split("=", 1)
        if existing.strip().lower() == key.lower():
            return value.strip()
    return ""


def logging_level(path: Path | str) -> str:
    return _logging_value(path, KEY)


def logging_enabled(path: Path | str) -> bool:
    return logging_level(path).lower() not in DISABLED_VALUES


def ensure_logging(
    path: Path | str, level: str = "info", unbuffered: bool = True
) -> str:
    """Force ``[Logging] log_level`` to *level* and flush every line.

    Buffered logging is the other half of the "3DMigoto did not start" false
    negative: the DLL can initialise and hook the swap chain while
    ``d3d11_log.txt`` stays at its old size until the process exits, so a
    launcher that only compares file sizes sees nothing.  ``unbuffered = 1``
    makes every line land immediately.
    """
    target = Path(path)
    if not target.is_file():
        return ""
    current = logging_level(target)
    current_unbuffered = _logging_value(target, "unbuffered")
    if not current and not current_unbuffered:
        # No explicit switch: 3DMigoto's default is on, leave the tree alone.
        return ""
    need_level = bool(current) and current.lower() != level
    need_unbuffered = bool(current_unbuffered) and unbuffered and current_unbuffered != "1"
    if not need_level and not need_unbuffered:
        return ""
    try:
        raw = target.read_bytes()
    except OSError:
        return ""
    bom = raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8-sig", errors="replace")
    lines = text.splitlines(keepends=True)
    newline = "\r\n" if "\r\n" in text else "\n"
    section = ""
    replaced_level = False
    replaced_unbuffered = False
    output: list[str] = []
    for line in lines:
        body = line.rstrip("\r\n")
        ending = line[len(body):]
        match = _SECTION_RE.match(body)
        if match:
            section = match.group(1).strip().lower()
            output.append(line)
            continue
        if section == SECTION and "=" in body:
            key, value = body.split("=", 1)
            name = key.strip().lower()
            if name == KEY and need_level:
                output.append(f"{KEY} = {level}{ending or newline}")
                replaced_level = True
                continue
            if name == "unbuffered" and need_unbuffered:
                output.append(f"unbuffered = 1{ending or newline}")
                replaced_unbuffered = True
                continue
        output.append(line)
    if not replaced_level and need_level:
        # Insert a [Logging] section with the key.
        while output and not output[-1].strip():
            output.pop()
        if output and not output[-1].endswith(("\n", "\r")):
            output[-1] += newline
        output.append(f"[Logging]{newline}{KEY} = {level}{newline}")
        replaced_level = True

    backup = target.with_name(target.name + BACKUP_SUFFIX)
    if not backup.exists():
        backup.write_bytes(raw)
    data = "".join(output).encode("utf-8")
    if bom:
        data = b"\xef\xbb\xbf" + data
    try:
        target.write_bytes(data)
    except OSError as exc:
        startup_log.log(f"migoto-log: 写入 d3dx.ini 失败: {exc}", "WARNING")
        return ""
    parts = []
    if replaced_level:
        parts.append(f"log_level -> {level}")
    if replaced_unbuffered:
        parts.append("unbuffered -> 1")
    if not parts:
        return ""
    note = "d3dx.ini: " + ", ".join(parts) + f"（备份 {backup.name}）"
    startup_log.log("migoto-log: " + note)
    return note
