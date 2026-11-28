"""Detect NVIDIA App "AI 插帧" (Smooth Motion) inside the game process.

Smooth Motion is driver-level frame generation: the driver maps
``NvPresent64.dll`` into the target process, registers the invisible window
class ``InvisibleWindowClassNvPresent`` and presents through its own proxy
swap chain.  ReShade then initialises a second effect runtime for that device
(``ReShade2.ini``), and any add-on that caches a single "current runtime"
binds to the wrong one.  3DMigoto (``WWMI\\d3d11.dll``) and the RenoDX DLSS5
add-on then never see the game's swap chain: the green overlay text is gone
and the mods stay unloaded, while every module the launcher checks is present
and the injection looks healthy.

That is not a broken injection chain, so the launcher must not report it as a
missing module.  It has to tell the user that driver frame generation and the
DX11 mod stack are mutually exclusive.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass, field
from pathlib import Path

from .win32 import get_process_module_paths, is_windows

# Driver-side present proxy.  Versioned builds use the same stem.
PRESENT_MODULE_HINT = "nvpresent"
# Window class the proxy registers; match on the substring so a future
# ``InvisibleWindowClassNvPresent1`` still hits.
PRESENT_WINDOW_HINT = "nvpresent"
# ReShade keeps a second runtime for the proxy device in this ini.
SECOND_RUNTIME_INI = "ReShade2.ini"

CONFLICT_HINT = (
    "英伟达 App 的 AI 插帧（Smooth Motion）正在接管画面：它在游戏进程里另建隐藏交换链，"
    "3DMigoto/ReShade 会绑定到错误的运行时，表现就是左上角没有绿字、Mod 不加载。"
    "两者互斥 —— 要 Mod：NVIDIA App → 图形 → 鸣潮 → 关闭『AI 插帧/Smooth Motion』后重启游戏；"
    "要插帧：切 DX12 用游戏自带的 DLSS 帧生成（此时 DX11 的 WWMI Mod 不可用）。"
)


@dataclass
class SmoothMotionStatus:
    active: bool = False
    modules: list[str] = field(default_factory=list)
    windows: list[str] = field(default_factory=list)
    second_runtime: bool = False
    detail: str = ""

    def as_dict(self) -> dict[str, object]:
        return {
            "active": self.active,
            "modules": self.modules,
            "windows": self.windows,
            "second_runtime": self.second_runtime,
            "detail": self.detail,
        }


def _reg_value(root: int, path: str, name: str):
    if not is_windows():
        return None
    import winreg

    try:
        with winreg.OpenKey(root, path) as key:
            return winreg.QueryValueEx(key, name)[0]
    except OSError:
        return None


def hags_state() -> str:
    """Hardware-accelerated GPU scheduling, as the driver sees it."""
    value = _reg_value(
        0x80000002,  # HKEY_LOCAL_MACHINE
        r"SYSTEM\CurrentControlSet\Control\GraphicsDrivers",
        "HwSchMode",
    )
    if value is None:
        return "unset(off)"
    return {1: "off", 2: "on"}.get(int(value), f"unknown({value})")


def nvidia_app_version() -> str:
    if not is_windows():
        return "unknown"
    import winreg

    for path in (
        r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
        r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
    ):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as root:
                for index in range(winreg.QueryInfoKey(root)[0]):
                    try:
                        with winreg.OpenKey(root, winreg.EnumKey(root, index)) as entry:
                            display = winreg.QueryValueEx(entry, "DisplayName")[0]
                            if "NVIDIA App" in str(display):
                                return str(winreg.QueryValueEx(entry, "DisplayVersion")[0])
                    except OSError:
                        continue
        except OSError:
            continue
    return "not-installed"


def display_adapters() -> list[str]:
    """``DriverDesc DriverVersion`` for every display class instance."""
    if not is_windows():
        return []
    import winreg

    result: list[str] = []
    path = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as root:
            for index in range(winreg.QueryInfoKey(root)[0]):
                name = winreg.EnumKey(root, index)
                if not name.isdigit():
                    continue
                try:
                    with winreg.OpenKey(root, name) as entry:
                        desc = winreg.QueryValueEx(entry, "DriverDesc")[0]
                        version = winreg.QueryValueEx(entry, "DriverVersion")[0]
                        result.append(f"{desc} {version}")
                except OSError:
                    continue
    except OSError:
        return []
    return result


def nvidia_environment() -> dict[str, str]:
    """The machine-level facts that decide whether Smooth Motion is offered."""
    return {
        "adapters": "; ".join(display_adapters()) or "-",
        "hags": hags_state(),
        "nvidia_app": nvidia_app_version(),
    }


def _is_present_module(path: str) -> bool:
    name = Path(path).name.lower()
    return PRESENT_MODULE_HINT in name


def present_modules(modules: list[str]) -> list[str]:
    return [item for item in modules if _is_present_module(item)]


def _window_pid(user32, hwnd: int) -> int:
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
    return int(pid.value)


def invisible_present_windows(pid: int | None = None) -> list[str]:
    """Top-level windows whose class looks like the NVIDIA present proxy."""
    if not is_windows():
        return []
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
    except OSError:
        return []
    user32.EnumWindows.argtypes = [
        ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM),
        wintypes.LPARAM,
    ]
    user32.EnumWindows.restype = wintypes.BOOL
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetClassNameW.restype = ctypes.c_int
    user32.GetWindowThreadProcessId.argtypes = [
        wintypes.HWND,
        ctypes.POINTER(wintypes.DWORD),
    ]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD

    hits: list[str] = []
    seen: set[str] = set()

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def _callback(hwnd, _lparam):  # pragma: no cover - runs inside User32
        buffer = ctypes.create_unicode_buffer(256)
        if user32.GetClassNameW(hwnd, buffer, len(buffer)):
            name = buffer.value
            if PRESENT_WINDOW_HINT in name.lower():
                if pid is None or _window_pid(user32, hwnd) == pid:
                    if name not in seen:
                        seen.add(name)
                        hits.append(name)
        return True

    try:
        user32.EnumWindows(_callback, 0)
    except OSError:
        return []
    return hits


def probe_smooth_motion(
    pid: int | None = None,
    modules: list[str] | None = None,
    reshade_dir: Path | str | None = None,
) -> SmoothMotionStatus:
    """Collect every available Smooth Motion signal for *pid*.

    Any single signal is enough: the module proves the driver injected its
    proxy, the window class proves the proxy created its swap chain, and the
    second runtime ini proves ReShade switched to it.
    """
    status = SmoothMotionStatus()
    loaded = list(modules) if modules is not None else (
        get_process_module_paths(pid) if pid else []
    )
    status.modules = present_modules(loaded)
    status.windows = invisible_present_windows(pid)
    if reshade_dir is not None:
        status.second_runtime = (Path(reshade_dir) / SECOND_RUNTIME_INI).is_file()
    status.active = bool(status.modules or status.windows or status.second_runtime)
    if status.active:
        parts = []
        if status.modules:
            parts.append("模块=" + ", ".join(Path(p).name for p in status.modules))
        if status.windows:
            parts.append("窗口类=" + ", ".join(status.windows))
        if status.second_runtime:
            parts.append(SECOND_RUNTIME_INI)
        status.detail = "；".join(parts)
    return status
