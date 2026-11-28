"""Identify the NVIDIA RTX generation for the DLSS5 NR runtime."""

from __future__ import annotations

import re
import subprocess
import sys
from functools import lru_cache

_CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


def _run(command: list[str]) -> str:
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=15,
            creationflags=_CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return result.stdout or ""


@lru_cache(maxsize=1)
def nvidia_generation() -> str | None:
    """``20-30``, ``40``, ``50`` or ``None`` for the active NVIDIA adapter."""
    text = _run(
        [
            "powershell.exe",
            "-NoProfile",
            "-Command",
            "Get-CimInstance Win32_VideoController | Select-Object -ExpandProperty Name",
        ]
    )
    if not text.strip():
        text = _run(["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"])
    for line in text.splitlines():
        match = re.search(r"RTX\s*(\d{2})\d{2}", line, re.IGNORECASE)
        if match is None:
            continue
        family = match.group(1)
        if family in {"20", "30"}:
            return "20-30"
        if family in {"40", "50"}:
            return family
    return None
