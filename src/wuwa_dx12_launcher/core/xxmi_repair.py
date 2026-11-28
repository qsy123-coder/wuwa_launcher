"""Fill an incomplete user-selected XXMI from the bundled payload.

Users often point the launcher at an ``XXMI`` folder that contains only the
WWMI part (``WWMI\\d3dx.ini`` and ``Core\\WWMI``) but not ReShade's
``WWMI\\reshade\\d3d12.dll``.  The launcher already ships that file; copy just
the missing required pieces so the selected tree can drive DX11, and never
overwrite anything the user already has.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from . import startup_log
from .paths import XXMI_REQUIRED_PARTS, missing_xxmi_parts


def repair_xxmi(root: Path | str, payload_root: Path | str) -> list[str]:
    """Copy missing required XXMI files from ``payload_root/XXMI``.

    Returns the destination paths that were copied.  A partial result is
    possible when the payload itself is incomplete or a destination is locked;
    callers should re-check :func:`missing_xxmi_parts` afterwards.
    """
    target = Path(root)
    source = Path(payload_root) / "XXMI"
    if not source.is_dir():
        startup_log.log(f"repair: 内置 XXMI 不存在 {source}", "WARNING")
        return []

    installed: list[str] = []
    for parts, label in XXMI_REQUIRED_PARTS:
        destination = target.joinpath(*parts)
        try:
            if destination.is_file():
                continue
        except OSError:
            pass
        origin = source.joinpath(*parts)
        if not origin.is_file():
            startup_log.log(f"repair: 内置 XXMI 缺少 {label}", "WARNING")
            continue
        try:
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(origin, destination)
            installed.append(str(destination))
        except OSError as exc:
            startup_log.log(f"repair: 复制 {label} 失败: {exc}", "WARNING")
    if installed:
        startup_log.log(
            f"repair: 已从内置 XXMI 补齐 {len(installed)} 个文件: "
            + ", ".join(installed[:10])
        )
    return installed


def repair_report(root: Path | str, payload_root: Path | str) -> tuple[list[str], list[str]]:
    """Convenience wrapper returning ``(copied, still_missing)``."""
    copied = repair_xxmi(root, payload_root)
    return copied, missing_xxmi_parts(root)
