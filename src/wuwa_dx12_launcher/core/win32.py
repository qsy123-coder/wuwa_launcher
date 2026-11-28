from __future__ import annotations

import ctypes
import os
import re
import stat
import struct
from ctypes import wintypes
from pathlib import Path

_IS_WINDOWS = os.name == "nt"
_version = ctypes.WinDLL("version", use_last_error=True) if _IS_WINDOWS else None
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True) if _IS_WINDOWS else None


def is_windows() -> bool:
    return _IS_WINDOWS


def parse_version(text: str) -> tuple[int, int, int, int]:
    if not text:
        return (0, 0, 0, 0)
    match = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?(?:\.(\d+))?", text)
    if not match:
        return (0, 0, 0, 0)
    return tuple(int(group) if group is not None else 0 for group in match.groups())  # type: ignore[return-value]


def _query(block: int, sub_block: str):
    if _version is None:
        return None
    pointer = ctypes.c_void_p()
    length = wintypes.UINT()
    ok = _version.VerQueryValueW(
        block, sub_block, ctypes.byref(pointer), ctypes.byref(length)
    )
    if not ok or not pointer.value or length.value == 0:
        return None
    return pointer, length.value


def _query_string(block: int, sub_block: str) -> str:
    result = _query(block, sub_block)
    if result is None:
        return ""
    pointer, length = result
    try:
        value = ctypes.wstring_at(pointer.value, length)
    except (ValueError, OSError):
        return ""
    return value.split("\x00", 1)[0].strip()


def get_file_version_info(path: Path | str) -> dict[str, str]:
    if not _IS_WINDOWS or _version is None:
        return {}
    path_text = str(path)
    if not os.path.isfile(path_text):
        return {}
    try:
        size = _version.GetFileVersionInfoSizeW(path_text, None)
    except OSError:
        return {}
    if not size:
        return {}
    buffer = ctypes.create_string_buffer(size)
    try:
        if not _version.GetFileVersionInfoW(path_text, 0, size, buffer):
            return {}
    except OSError:
        return {}
    block = ctypes.cast(buffer, ctypes.c_void_p)

    translations: list[tuple[int, int]] = []
    translation = _query(block, "\\VarFileInfo\\Translation")
    if translation is not None:
        pointer, length = translation
        raw = ctypes.string_at(pointer.value, length)
        for offset in range(0, len(raw) - 3, 4):
            translations.append(struct.unpack_from("<HH", raw, offset))
    if not translations:
        translations = [(0x0409, 0x04B0)]

    info: dict[str, str] = {}
    keys = (
        "ProductName",
        "FileDescription",
        "FileVersion",
        "ProductVersion",
        "CompanyName",
        "OriginalFilename",
    )
    for language, codepage in translations:
        prefix = f"\\StringFileInfo\\{language:04x}{codepage:04x}\\"
        for key in keys:
            if key in info:
                continue
            value = _query_string(block, prefix + key)
            if value:
                info[key] = value

    if "FileVersion" not in info or "ProductVersion" not in info:
        fixed = _query(block, "\\")
        if fixed is not None:
            pointer, length = fixed
            raw = ctypes.string_at(pointer.value, length)
            if len(raw) >= 24:
                file_ms, file_ls, product_ms, product_ls = struct.unpack_from(
                    "<IIII", raw, 8
                )
                info.setdefault(
                    "FileVersion",
                    f"{file_ms >> 16}.{file_ms & 0xFFFF}.{file_ls >> 16}.{file_ls & 0xFFFF}",
                )
                info.setdefault(
                    "ProductVersion",
                    f"{product_ms >> 16}.{product_ms & 0xFFFF}.{product_ls >> 16}.{product_ls & 0xFFFF}",
                )
    return info


def set_readonly(path: Path | str, readonly: bool) -> bool:
    target = Path(path)
    if not target.exists():
        return False
    try:
        target.chmod(stat.S_IREAD if readonly else (stat.S_IWRITE | stat.S_IREAD))
        return True
    except OSError:
        return False


def is_admin() -> bool:
    if not _IS_WINDOWS:
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def is_compiled_build() -> bool:
    """True inside a Nuitka/PyInstaller build.

    Nuitka does not set ``sys.frozen``.  It injects a module-level
    ``__compiled__`` object and sets ``sys.executable`` to ``<dist>\\python.exe``
    (which does not exist on disk), so the real binary has to come from
    ``sys.argv[0]``.
    """
    import sys

    return bool(
        "__compiled__" in globals()
        or getattr(sys, "frozen", False)
        or getattr(sys, "_nuitka_binary_dir", None)
        or hasattr(sys, "compiled")
    )


def _compiled_entry() -> Path | None:
    """Return the real shipped exe path for frozen/Nuitka builds.

    Using the plain ``-m package`` form for a compiled build makes the
    elevated child exit immediately with an argparse error and no window.
    """
    import sys

    if not is_compiled_build():
        return None
    for raw in (sys.argv[0] if sys.argv else "", sys.executable):
        if not raw:
            continue
        try:
            candidate = Path(raw).resolve()
        except OSError:
            continue
        if (
            candidate.suffix.lower() == ".exe"
            and candidate.name.lower() not in {"python.exe", "pythonw.exe"}
            and candidate.is_file()
        ):
            return candidate
    return None


def relaunch_self_as_admin(extra_args: list[str] | None = None) -> int:
    """Relaunch this Python entry point elevated; return ShellExecuteW code."""
    if not _IS_WINDOWS:
        return 0
    import subprocess
    import sys

    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    shell32.ShellExecuteW.argtypes = [
        wintypes.HWND,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        ctypes.c_int,
    ]
    shell32.ShellExecuteW.restype = ctypes.c_void_p
    entry = _compiled_entry()
    if entry is not None:
        command = [str(entry)]
        arguments = list(extra_args or ["--gui"])
    elif getattr(sys, "frozen", False):
        command = [sys.executable]
        arguments = list(extra_args or ["--gui"])
    else:
        # Source checkout: ``-m wuwa_dx12_launcher`` fails because the package
        # lives under src/ and ``run.py`` is what puts it on sys.path.  Relaunch
        # the running script so the elevated child can import it.
        script = Path(sys.argv[0]).resolve() if sys.argv and sys.argv[0] else None
        if script is not None and script.suffix.lower() == ".py" and script.is_file():
            command = [sys.executable, str(script)]
        else:
            command = [sys.executable, "-m", "wuwa_dx12_launcher"]
        arguments = list(extra_args or ["--gui"])
    params = subprocess.list2cmdline(arguments)
    result = shell32.ShellExecuteW(
        None,
        "runas",
        command[0],
        params,
        str(Path.cwd()),
        1,
    )
    return int(result) if result else 0


def get_process_module_paths(pid: int) -> list[str]:
    """Return loaded module paths for a process (64-bit, LIST_MODULES_ALL)."""
    if not _IS_WINDOWS:
        return []
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    psapi = ctypes.WinDLL("psapi", use_last_error=True)
    PROCESS_QUERY_INFORMATION = 0x0400
    PROCESS_VM_READ = 0x0010
    LIST_MODULES_ALL = 0x03
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    psapi.EnumProcessModulesEx.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(wintypes.HMODULE),
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        wintypes.DWORD,
    ]
    psapi.EnumProcessModulesEx.restype = wintypes.BOOL
    psapi.GetModuleFileNameExW.argtypes = [
        wintypes.HANDLE,
        wintypes.HMODULE,
        wintypes.LPWSTR,
        wintypes.DWORD,
    ]
    psapi.GetModuleFileNameExW.restype = wintypes.DWORD
    handle = kernel32.OpenProcess(
        PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, pid
    )
    if not handle:
        return []
    try:
        modules = (wintypes.HMODULE * 4096)()
        needed = wintypes.DWORD()
        if not psapi.EnumProcessModulesEx(
            handle,
            ctypes.cast(modules, ctypes.POINTER(wintypes.HMODULE)),
            ctypes.sizeof(modules),
            ctypes.byref(needed),
            LIST_MODULES_ALL,
        ):
            return []
        count = min(needed.value // ctypes.sizeof(wintypes.HMODULE), len(modules))
        result: list[str] = []
        for index in range(count):
            buffer = ctypes.create_unicode_buffer(32768)
            if psapi.GetModuleFileNameExW(
                handle, modules[index], buffer, len(buffer)
            ):
                result.append(buffer.value)
        return result
    finally:
        kernel32.CloseHandle(handle)


def is_readonly(path: Path | str) -> bool:
    target = Path(path)
    try:
        attributes = getattr(target.stat(), "st_file_attributes", 0)
        if attributes:
            return bool(attributes & stat.FILE_ATTRIBUTE_READONLY)
        return not os.access(target, os.W_OK)
    except OSError:
        return False


class SingleInstance:
    ERROR_ALREADY_EXISTS = 183

    def __init__(self, name: str) -> None:
        self._handle = None
        self.already_running = False
        if not _IS_WINDOWS or _kernel32 is None:
            return
        try:
            _kernel32.CreateMutexW.argtypes = [
                wintypes.LPVOID,
                wintypes.BOOL,
                wintypes.LPCWSTR,
            ]
            _kernel32.CreateMutexW.restype = wintypes.HANDLE
            self._handle = _kernel32.CreateMutexW(None, False, name)
            self.already_running = ctypes.get_last_error() == self.ERROR_ALREADY_EXISTS
        except OSError:
            self._handle = None

    def close(self) -> None:
        if self._handle and _kernel32 is not None:
            try:
                _kernel32.CloseHandle(self._handle)
            except OSError:
                pass
            self._handle = None

    def __enter__(self) -> "SingleInstance":
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self.close()
