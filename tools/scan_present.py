"""Scan readable processes / windows for NVIDIA's present proxy (P0 helper)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

import psutil  # noqa: E402

from wuwa_dx12_launcher.core.nvidia_smooth_motion import (  # noqa: E402
    invisible_present_windows,
    present_modules,
)
from wuwa_dx12_launcher.core.win32 import get_process_module_paths  # noqa: E402


def main() -> int:
    hits = []
    for process in psutil.process_iter(["pid", "name"]):
        pid = int(process.info["pid"])
        if pid == os.getpid():
            continue
        modules = get_process_module_paths(pid)
        found = present_modules(modules)
        if found:
            names = [Path(item).name for item in found]
            hits.append((pid, process.info.get("name"), names))
    print("processes with nvpresent:", hits or "none")
    print("NvPresent windows:", invisible_present_windows() or "none")
    games = [
        (p.pid, p.info.get("name"))
        for p in psutil.process_iter(["pid", "name"])
        if (p.info.get("name") or "").lower()
        in {"client-win64-shipping.exe", "wuthering waves.exe"}
    ]
    print("game processes:", games)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
