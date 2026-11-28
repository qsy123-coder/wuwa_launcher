"""Compare "can I enable AI frame generation?" between two machines.

Run it once on a machine where the NVIDIA App toggle works and once on the
machine where it does not; the difference is in this report.  Run it **while
the game is running** — the decisive line is whether the game process really
holds NVIDIA's driver-side present proxy.

    py -3.12 tools/probe_nvidia_sm.py
    py -3.12 tools/probe_nvidia_sm.py --exe "F:\\Wuthering Waves\\Wuthering Waves Game\\Client\\Binaries\\Win64\\Client-Win64-Shipping.exe"
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import winreg
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from wuwa_dx12_launcher.core.nvidia_smooth_motion import (  # noqa: E402
    SECOND_RUNTIME_INI,
    invisible_present_windows,
    nvidia_environment,
    present_modules,
)

GAME_PROCESSES = {"client-win64-shipping.exe", "wuthering waves.exe"}
VENDOR_KEYS = (
    r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
    r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
)


def _ps(command: str) -> str:
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command", command],
            capture_output=True,
            text=True,
            timeout=20,
        )
        return out.stdout.strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return f"<unavailable: {exc}>"


def _reg_value(root, path: str, name: str):
    try:
        with winreg.OpenKey(root, path) as key:
            return winreg.QueryValueEx(key, name)[0]
    except OSError:
        return None


def hags_state() -> str:
    value = _reg_value(
        winreg.HKEY_LOCAL_MACHINE,
        r"SYSTEM\CurrentControlSet\Control\GraphicsDrivers",
        "HwSchMode",
    )
    if value is None:
        return "未设置（视为关闭）"
    return {1: "关闭", 2: "开启"}.get(int(value), f"未知({value})")


def nvidia_app_version() -> str:
    for path in VENDOR_KEYS:
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as root:
                for index in range(winreg.QueryInfoKey(root)[0]):
                    try:
                        name = winreg.EnumKey(root, index)
                        with winreg.OpenKey(root, name) as entry:
                            display = winreg.QueryValueEx(entry, "DisplayName")[0]
                            if "NVIDIA App" in display:
                                return str(
                                    winreg.QueryValueEx(entry, "DisplayVersion")[0]
                                )
                    except OSError:
                        continue
        except OSError:
            continue
    return "未安装/未找到"


def gpus() -> str:
    return _ps(
        "Get-CimInstance Win32_VideoController | "
        "ForEach-Object { $_.Name + ' | ' + $_.DriverVersion + ' | ' + $_.CurrentHorizontalResolution + 'x' + $_.CurrentVerticalResolution }"
    )


def game_pids() -> list[int]:
    import psutil

    pids: list[int] = []
    for process in psutil.process_iter(["pid", "name"]):
        if (process.info.get("name") or "").lower() in GAME_PROCESSES:
            pids.append(int(process.info["pid"]))
    return pids


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    parser = argparse.ArgumentParser()
    parser.add_argument("--exe", default="", help="game exe path (optional)")
    parser.add_argument("--reshade", action="append", default=[], help="extra reshade dir")
    args = parser.parse_args()

    print("== GPU / 驱动 ==")
    print(gpus() or "<none>")
    print(f"nvidia-smi: {_ps('nvidia-smi --query-gpu=name,driver_version --format=csv,noheader')}")
    for key, value in nvidia_environment().items():
        print(f"{key}: {value}")

    pids = game_pids()
    print(f"\n== 游戏进程 == {pids or '未运行'}")
    from wuwa_dx12_launcher.core.win32 import get_process_module_paths

    for pid in pids:
        modules = get_process_module_paths(pid)
        names = [Path(item).name for item in modules]
        hits = [Path(item).name for item in present_modules(modules)]
        injected = [
            name
            for name in names
            if name.lower().startswith(("d3d11.dll", "d3d12.dll", "dxgi.dll", "reshade"))
            or "wwmi" in name.lower()
        ]
        print(f"  pid={pid} 进程模块数={len(modules)}")
        print(f"    NVIDIA present proxy: {hits or '无（Smooth Motion 未进入该进程）'}")
        print(f"    present 相关模块: {injected or '无'}")

    windows = invisible_present_windows()
    print(f"\n== NvPresent 窗口类 == {windows or '无'}")

    candidates = [Path(p) for p in args.reshade]
    if args.exe:
        candidates.append(Path(args.exe).parent)
    candidates += [
        Path(r"F:\XXMI\WWMI\reshade"),
        Path(r"C:\XXMI\WWMI\reshade"),
    ]
    print("\n== ReShade 第二运行时 ==")
    for directory in candidates:
        if directory.is_dir():
            hit = (directory / SECOND_RUNTIME_INI).is_file()
            print(f"  {directory}: {SECOND_RUNTIME_INI}={'有' if hit else '无'}")

    verdict = "Smooth Motion 未在游戏中生效" if not pids else (
        "Smooth Motion 已进入游戏进程（会顶掉 3DMigoto/ReShade）"
        if any(present_modules(get_process_module_paths(pid)) for pid in pids)
        else "游戏在跑，但 Smooth Motion 没有进入该进程"
    )
    print(f"\n结论: {verdict}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
