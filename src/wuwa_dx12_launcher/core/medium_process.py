"""Start a worker with the desktop shell's (medium-integrity) token.

WebView2 does not run inside an elevated process: an elevated Timbre never
creates its browser process, so its DevTools page (and ``describe_library``)
is unreachable.  The launcher and its bridge are normally elevated so they
can hide/restore the game's elevated window, so the Timbre work is delegated
to a medium-integrity copy of this launcher started with explorer.exe's
token.  Explorer runs at medium integrity for the interactive user; the
token is duplicated, never modified.
"""

from __future__ import annotations

import ctypes
import os
from ctypes import wintypes
from pathlib import Path

_advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

_TOKEN_QUERY = 0x0008
_TOKEN_DUPLICATE = 0x0002
_TOKEN_ASSIGN_PRIMARY = 0x0001
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_MAXIMUM_ALLOWED = 0x02000000
_SECURITY_IMPERSONATION = 2
_TOKEN_PRIMARY = 1
_LOGON_WITH_PROFILE = 1
_CREATE_UNICODE_ENVIRONMENT = 0x00000400
_CREATE_NO_WINDOW = 0x08000000
_TOKEN_ELEVATION = 20


class STARTUPINFOW(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("lpReserved", wintypes.LPWSTR),
        ("lpDesktop", wintypes.LPWSTR),
        ("lpTitle", wintypes.LPWSTR),
        ("dwX", wintypes.DWORD),
        ("dwY", wintypes.DWORD),
        ("dwXSize", wintypes.DWORD),
        ("dwYSize", wintypes.DWORD),
        ("dwXCountChars", wintypes.DWORD),
        ("dwYCountChars", wintypes.DWORD),
        ("dwFillAttribute", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("wShowWindow", wintypes.WORD),
        ("cbReserved2", wintypes.WORD),
        ("lpReserved2", ctypes.POINTER(ctypes.c_byte)),
        ("hStdInput", wintypes.HANDLE),
        ("hStdOutput", wintypes.HANDLE),
        ("hStdError", wintypes.HANDLE),
    ]


class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("hProcess", wintypes.HANDLE),
        ("hThread", wintypes.HANDLE),
        ("dwProcessId", wintypes.DWORD),
        ("dwThreadId", wintypes.DWORD),
    ]


def explorer_pid() -> int | None:
    try:
        import psutil
    except Exception:
        return None
    try:
        for process in psutil.process_iter(["pid", "name"]):
            if (process.info.get("name") or "").lower() == "explorer.exe":
                return int(process.info["pid"])
    except Exception:
        return None
    return None


def _token_elevated(token) -> bool:
    value = ctypes.c_int()
    returned = wintypes.DWORD()
    ok = _advapi32.GetTokenInformation(
        token,
        _TOKEN_ELEVATION,
        ctypes.byref(value),
        ctypes.sizeof(value),
        ctypes.byref(returned),
    )
    return True if not ok else bool(value.value)


def _environment_block(env: dict[str, str]) -> ctypes.Array:
    parts = [f"{key}={value}" for key, value in env.items() if "\0" not in key]
    blob = "\0".join(parts) + "\0\0"
    return ctypes.create_unicode_buffer(blob, len(blob))


def _configure() -> None:
    _kernel32.OpenProcess.restype = wintypes.HANDLE
    _kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    _kernel32.WaitForSingleObject.restype = wintypes.DWORD
    _kernel32.GetExitCodeProcess.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(wintypes.DWORD),
    ]
    _advapi32.OpenProcessToken.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.HANDLE),
    ]
    _advapi32.DuplicateTokenEx.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.POINTER(wintypes.HANDLE),
    ]
    _advapi32.CreateProcessWithTokenW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPCWSTR,
        wintypes.LPWSTR,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.LPCWSTR,
        ctypes.POINTER(STARTUPINFOW),
        ctypes.POINTER(PROCESS_INFORMATION),
    ]
    _advapi32.CreateProcessWithTokenW.restype = wintypes.BOOL
    _advapi32.CreateProcessAsUserW.argtypes = [
        wintypes.HANDLE,
        wintypes.LPCWSTR,
        wintypes.LPWSTR,
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.BOOL,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.LPCWSTR,
        ctypes.POINTER(STARTUPINFOW),
        ctypes.POINTER(PROCESS_INFORMATION),
    ]
    _advapi32.CreateProcessAsUserW.restype = wintypes.BOOL


def spawn_medium(
    command_line: str,
    cwd: str | Path,
    env: dict[str, str] | None = None,
    timeout: float = 240.0,
) -> tuple[bool, int | None, str]:
    """Run *command_line* with explorer's medium token.

    Returns ``(started, exit_code, error)``; ``started`` means the process was
    created (its exit code may still be nonzero).
    """
    _configure()
    pid = explorer_pid()
    if not pid:
        return False, None, "找不到 explorer.exe"
    process = _kernel32.OpenProcess(
        _PROCESS_QUERY_LIMITED_INFORMATION, False, pid
    )
    if not process:
        return False, None, f"OpenProcess(explorer)={ctypes.get_last_error()}"
    token = wintypes.HANDLE()
    try:
        if not _advapi32.OpenProcessToken(
            process,
            _TOKEN_DUPLICATE | _TOKEN_ASSIGN_PRIMARY | _TOKEN_QUERY,
            ctypes.byref(token),
        ):
            return False, None, f"OpenProcessToken={ctypes.get_last_error()}"
        duplicate = wintypes.HANDLE()
        if not _advapi32.DuplicateTokenEx(
            token,
            _MAXIMUM_ALLOWED,
            None,
            _SECURITY_IMPERSONATION,
            _TOKEN_PRIMARY,
            ctypes.byref(duplicate),
        ):
            return False, None, f"DuplicateTokenEx={ctypes.get_last_error()}"
        try:
            if _token_elevated(duplicate):
                return False, None, "explorer 进程已提权，无法借出其令牌"
            block = _environment_block(env if env is not None else dict(os.environ))
            startup = STARTUPINFOW()
            startup.cb = ctypes.sizeof(startup)
            startup.dwFlags = 0x1
            startup.wShowWindow = 0
            info = PROCESS_INFORMATION()
            flags = _CREATE_UNICODE_ENVIRONMENT | _CREATE_NO_WINDOW
            created = _advapi32.CreateProcessWithTokenW(
                duplicate,
                _LOGON_WITH_PROFILE,
                None,
                ctypes.create_unicode_buffer(command_line),
                flags,
                ctypes.byref(block),
                str(cwd),
                ctypes.byref(startup),
                ctypes.byref(info),
            )
            if not created:
                error = ctypes.get_last_error()
                # The token path can also work without SeImpersonatePrivilege
                # when SeAssignPrimaryTokenPrivilege is present.
                created = _advapi32.CreateProcessAsUserW(
                    duplicate,
                    None,
                    ctypes.create_unicode_buffer(command_line),
                    None,
                    None,
                    False,
                    flags,
                    ctypes.byref(block),
                    str(cwd),
                    ctypes.byref(startup),
                    ctypes.byref(info),
                )
                if not created:
                    return (
                        False,
                        None,
                        f"CreateProcessWithTokenW={error} "
                        f"CreateProcessAsUserW={ctypes.get_last_error()}",
                    )
            try:
                wait_ms = int(max(1.0, timeout) * 1000)
                _kernel32.WaitForSingleObject(info.hProcess, wait_ms)
                code = wintypes.DWORD(0)
                _kernel32.GetExitCodeProcess(info.hProcess, ctypes.byref(code))
                return True, int(code.value), ""
            finally:
                _kernel32.CloseHandle(info.hThread)
                _kernel32.CloseHandle(info.hProcess)
        finally:
            _kernel32.CloseHandle(duplicate)
    finally:
        if token:
            _kernel32.CloseHandle(token)
        _kernel32.CloseHandle(process)
