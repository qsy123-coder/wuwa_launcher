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
_TOKEN_INTEGRITY_LEVEL = 25
_TOKEN_USER = 1
_TOKEN_DEFAULT_DACL = 6
_TOKEN_ADJUST_PRIVILEGES = 0x0020
_TOKEN_ADJUST_DEFAULT = 0x0080
_GENERIC_ALL_ACCESS = 0x10000000
_ACL_REVISION = 2
_SE_GROUP_INTEGRITY = 0x00000020
_SE_PRIVILEGE_ENABLED = 0x00000002
_DISABLE_MAX_PRIVILEGE = 0x00000001
_LUA_TOKEN = 0x00000004
_MEDIUM_INTEGRITY_RID = 0x2000
_MEDIUM_PROCESS_NAMES = (
    "explorer.exe",
    "shellexperiencehost.exe",
    "startmenuexperiencehost.exe",
    "searchhost.exe",
    "runtimebroker.exe",
    "sihost.exe",
    "ctfmon.exe",
    "textinputhost.exe",
    "applicationframehost.exe",
)


class SID_AND_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", wintypes.DWORD)]


class TOKEN_MANDATORY_LABEL(ctypes.Structure):
    _fields_ = [("Label", SID_AND_ATTRIBUTES)]


class TOKEN_USER(ctypes.Structure):
    _fields_ = [("User", SID_AND_ATTRIBUTES)]


class TOKEN_DEFAULT_DACL(ctypes.Structure):
    _fields_ = [("DefaultDacl", ctypes.c_void_p)]


class LUID(ctypes.Structure):
    _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]


class LUID_AND_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("Luid", LUID), ("Attributes", wintypes.DWORD)]


class TOKEN_PRIVILEGES(ctypes.Structure):
    _fields_ = [
        ("PrivilegeCount", wintypes.DWORD),
        ("Privileges", LUID_AND_ATTRIBUTES * 1),
    ]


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
    _advapi32.CreateRestrictedToken.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.HANDLE),
    ]
    _advapi32.CreateRestrictedToken.restype = wintypes.BOOL
    _advapi32.GetTokenInformation.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    _advapi32.GetTokenInformation.restype = wintypes.BOOL
    _advapi32.SetTokenInformation.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    _advapi32.SetTokenInformation.restype = wintypes.BOOL
    _advapi32.ConvertStringSidToSidW.argtypes = [
        wintypes.LPCWSTR,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    _advapi32.ConvertStringSidToSidW.restype = wintypes.BOOL
    _advapi32.GetLengthSid.argtypes = [ctypes.c_void_p]
    _advapi32.GetLengthSid.restype = wintypes.DWORD
    _advapi32.InitializeAcl.argtypes = [
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
    ]
    _advapi32.InitializeAcl.restype = wintypes.BOOL
    _advapi32.AddAccessAllowedAce.argtypes = [
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_void_p,
    ]
    _advapi32.AddAccessAllowedAce.restype = wintypes.BOOL
    _advapi32.GetSidSubAuthorityCount.argtypes = [ctypes.c_void_p]
    _advapi32.GetSidSubAuthorityCount.restype = ctypes.POINTER(wintypes.BYTE)
    _advapi32.GetSidSubAuthority.argtypes = [
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    _advapi32.GetSidSubAuthority.restype = ctypes.POINTER(wintypes.DWORD)
    _advapi32.LookupPrivilegeValueW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        ctypes.POINTER(LUID),
    ]
    _advapi32.LookupPrivilegeValueW.restype = wintypes.BOOL
    _advapi32.AdjustTokenPrivileges.argtypes = [
        wintypes.HANDLE,
        wintypes.BOOL,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.c_void_p,
        ctypes.c_void_p,
    ]
    _advapi32.AdjustTokenPrivileges.restype = wintypes.BOOL
    _kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    _kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    _kernel32.LocalFree.restype = ctypes.c_void_p
    _kernel32.ProcessIdToSessionId.argtypes = [
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    _kernel32.ProcessIdToSessionId.restype = wintypes.BOOL


def _token_integrity_rid(token) -> int | None:
    try:
        size = wintypes.DWORD(0)
        _advapi32.GetTokenInformation(
            token, _TOKEN_INTEGRITY_LEVEL, None, 0, ctypes.byref(size)
        )
        if not size.value:
            return None
        buffer = ctypes.create_string_buffer(size.value)
        if not _advapi32.GetTokenInformation(
            token,
            _TOKEN_INTEGRITY_LEVEL,
            buffer,
            size.value,
            ctypes.byref(size),
        ):
            return None
        label = ctypes.cast(
            buffer, ctypes.POINTER(TOKEN_MANDATORY_LABEL)
        ).contents
        sid = label.Label.Sid
        if not sid:
            return None
        count = _advapi32.GetSidSubAuthorityCount(sid)
        if not count or not count.contents.value:
            return None
        rid = _advapi32.GetSidSubAuthority(sid, count.contents.value - 1)
        return int(rid.contents.value) if rid else None
    except Exception:
        return None


def _duplicate_pid_token(pid: int) -> tuple[wintypes.HANDLE | None, str]:
    process = _kernel32.OpenProcess(
        _PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid)
    )
    if not process:
        return None, f"OpenProcess={ctypes.get_last_error()}"
    token = wintypes.HANDLE()
    try:
        if not _advapi32.OpenProcessToken(
            process,
            _TOKEN_DUPLICATE | _TOKEN_ASSIGN_PRIMARY | _TOKEN_QUERY,
            ctypes.byref(token),
        ):
            return None, f"OpenProcessToken={ctypes.get_last_error()}"
        duplicate = wintypes.HANDLE()
        if not _advapi32.DuplicateTokenEx(
            token,
            _MAXIMUM_ALLOWED,
            None,
            _SECURITY_IMPERSONATION,
            _TOKEN_PRIMARY,
            ctypes.byref(duplicate),
        ):
            return None, f"DuplicateTokenEx={ctypes.get_last_error()}"
        return duplicate, ""
    finally:
        if token:
            _kernel32.CloseHandle(token)
        if process:
            _kernel32.CloseHandle(process)


def _session_id(pid: int) -> int | None:
    sid = wintypes.DWORD(0)
    if not _kernel32.ProcessIdToSessionId(int(pid), ctypes.byref(sid)):
        return None
    return int(sid.value)


def _candidate_medium_pids(exclude: set[int] | None = None) -> list[tuple[int, str]]:
    try:
        import psutil
    except Exception:
        return []
    skip = set(exclude or ())
    skip.add(os.getpid())
    my_session = _session_id(os.getpid())
    result: list[tuple[int, str]] = []
    try:
        for proc in psutil.process_iter(["pid", "name"]):
            try:
                pid = int(proc.info["pid"])
                name = str(proc.info.get("name") or "").lower()
                if pid in skip or name not in _MEDIUM_PROCESS_NAMES:
                    continue
                if my_session is not None:
                    session = _session_id(pid)
                    if session is not None and session != my_session:
                        continue
                result.append((pid, name))
            except (psutil.Error, OSError, ValueError):
                continue
    except Exception:
        return result
    result.sort(key=lambda item: _MEDIUM_PROCESS_NAMES.index(item[1]))
    return result


def _enable_privileges(*names: str) -> None:
    token = wintypes.HANDLE()
    if not _advapi32.OpenProcessToken(
        _kernel32.GetCurrentProcess(),
        _TOKEN_ADJUST_PRIVILEGES | _TOKEN_QUERY,
        ctypes.byref(token),
    ):
        return
    try:
        for name in names:
            luid = LUID()
            if not _advapi32.LookupPrivilegeValueW(
                None, name, ctypes.byref(luid)
            ):
                continue
            privileges = TOKEN_PRIVILEGES()
            privileges.PrivilegeCount = 1
            privileges.Privileges[0].Luid = luid
            privileges.Privileges[0].Attributes = _SE_PRIVILEGE_ENABLED
            _advapi32.AdjustTokenPrivileges(
                token,
                False,
                ctypes.byref(privileges),
                0,
                None,
                None,
            )
    finally:
        if token:
            _kernel32.CloseHandle(token)


def _apply_user_default_dacl(token) -> tuple[bool, str]:
    """Give *token* a default DACL that includes its own user SID.

    A restricted token derived from an elevated built-in Administrator token
    can carry a default DACL that only names Administrators (which is now a
    deny-only SID).  Creating anonymous pipes or other objects with the
    default DACL then fails with WinError 5, breaking Python subprocess setup
    inside the medium host.  Granting the token user's SID (plus SYSTEM) full
    access restores the normal per-user default ACL.
    """
    size = wintypes.DWORD(0)
    _advapi32.GetTokenInformation(
        token, _TOKEN_USER, None, 0, ctypes.byref(size)
    )
    if not size.value:
        return False, f"TokenUser size error={ctypes.get_last_error()}"
    user_buf = ctypes.create_string_buffer(size.value)
    if not _advapi32.GetTokenInformation(
        token, _TOKEN_USER, user_buf, size.value, ctypes.byref(size)
    ):
        return False, f"TokenUser={ctypes.get_last_error()}"
    user_sid = ctypes.cast(
        user_buf, ctypes.POINTER(TOKEN_USER)
    ).contents.User.Sid
    if not user_sid:
        return False, "TokenUser sid null"
    system_sid = ctypes.c_void_p()
    if not _advapi32.ConvertStringSidToSidW(
        "S-1-5-18", ctypes.byref(system_sid)
    ):
        return False, f"ConvertStringSidToSid(SYSTEM)={ctypes.get_last_error()}"
    acl = ctypes.create_string_buffer(256)
    try:
        if not _advapi32.InitializeAcl(
            ctypes.byref(acl), len(acl), _ACL_REVISION
        ):
            return False, f"InitializeAcl={ctypes.get_last_error()}"
        if not _advapi32.AddAccessAllowedAce(
            ctypes.byref(acl),
            _ACL_REVISION,
            _GENERIC_ALL_ACCESS,
            user_sid,
        ):
            return False, f"AddAccessAllowedAce(user)={ctypes.get_last_error()}"
        if not _advapi32.AddAccessAllowedAce(
            ctypes.byref(acl),
            _ACL_REVISION,
            _GENERIC_ALL_ACCESS,
            system_sid,
        ):
            return False, f"AddAccessAllowedAce(system)={ctypes.get_last_error()}"
        default_dacl = TOKEN_DEFAULT_DACL(
            ctypes.cast(acl, ctypes.c_void_p)
        )
        if not _advapi32.SetTokenInformation(
            token,
            _TOKEN_DEFAULT_DACL,
            ctypes.byref(default_dacl),
            ctypes.sizeof(default_dacl),
        ):
            return (
                False,
                f"SetTokenInformation(TokenDefaultDacl)={ctypes.get_last_error()}",
            )
        return True, ""
    finally:
        if system_sid:
            _kernel32.LocalFree(system_sid)


def _synthesized_medium_token() -> tuple[wintypes.HANDLE | None, str]:
    """Create a restricted Medium-integrity token from the current token."""
    _enable_privileges(
        "SeAssignPrimaryTokenPrivilege",
        "SeIncreaseQuotaPrivilege",
        "SeImpersonatePrivilege",
    )
    base = wintypes.HANDLE()
    if not _advapi32.OpenProcessToken(
        _kernel32.GetCurrentProcess(),
        _TOKEN_DUPLICATE
        | _TOKEN_QUERY
        | _TOKEN_ASSIGN_PRIMARY
        | _TOKEN_ADJUST_DEFAULT,
        ctypes.byref(base),
    ):
        return None, f"OpenProcessToken(current)={ctypes.get_last_error()}"
    restricted = wintypes.HANDLE()
    try:
        if not _advapi32.CreateRestrictedToken(
            base,
            _DISABLE_MAX_PRIVILEGE | _LUA_TOKEN,
            0,
            None,
            0,
            None,
            0,
            None,
            ctypes.byref(restricted),
        ):
            return None, f"CreateRestrictedToken={ctypes.get_last_error()}"
        sid_ptr = ctypes.c_void_p()
        if not _advapi32.ConvertStringSidToSidW(
            "S-1-16-8192", ctypes.byref(sid_ptr)
        ):
            _kernel32.CloseHandle(restricted)
            return None, f"ConvertStringSidToSid={ctypes.get_last_error()}"
        try:
            label = TOKEN_MANDATORY_LABEL()
            label.Label.Sid = sid_ptr
            label.Label.Attributes = _SE_GROUP_INTEGRITY
            label_size = ctypes.sizeof(TOKEN_MANDATORY_LABEL) + int(
                _advapi32.GetLengthSid(sid_ptr)
            )
            if not _advapi32.SetTokenInformation(
                restricted,
                _TOKEN_INTEGRITY_LEVEL,
                ctypes.byref(label),
                label_size,
            ):
                _kernel32.CloseHandle(restricted)
                return None, f"SetTokenInformation={ctypes.get_last_error()}"
        finally:
            if sid_ptr:
                _kernel32.LocalFree(sid_ptr)
        dacl_ok, dacl_error = _apply_user_default_dacl(restricted)
        if not dacl_ok:
            _log_route(
                f"medium-process: 设置派生令牌默认 DACL 失败：{dacl_error}",
                "WARNING",
            )
        return restricted, ""
    finally:
        if base:
            _kernel32.CloseHandle(base)


def _spawn_with_token(
    token,
    command_line: str,
    cwd: str | Path,
    env: dict[str, str] | None,
    timeout: float,
) -> tuple[bool, int | None, str]:
    block = _environment_block(env if env is not None else dict(os.environ))
    startup = STARTUPINFOW()
    startup.cb = ctypes.sizeof(startup)
    startup.dwFlags = 0x1
    startup.wShowWindow = 0
    startup.lpDesktop = "winsta0\\default"
    info = PROCESS_INFORMATION()
    flags = _CREATE_UNICODE_ENVIRONMENT | _CREATE_NO_WINDOW
    created = _advapi32.CreateProcessWithTokenW(
        token,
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
        created = _advapi32.CreateProcessAsUserW(
            token,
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


def _direct_spawn(
    command_line: str,
    cwd: str | Path,
    env: dict[str, str] | None,
    timeout: float,
) -> tuple[bool, int | None, str]:
    import subprocess

    try:
        proc = subprocess.Popen(
            command_line,
            cwd=str(cwd),
            env=dict(env if env is not None else os.environ),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=_CREATE_NO_WINDOW,
        )
        try:
            code = proc.wait(timeout=max(1.0, float(timeout)))
        except subprocess.TimeoutExpired:
            return True, None, ""
        return True, int(code), ""
    except Exception as exc:  # noqa: BLE001
        return False, None, f"direct={type(exc).__name__}: {exc}"


def _log_route(message: str, level: str = "INFO") -> None:
    try:
        from . import startup_log

        startup_log.log(message, level)
    except Exception:
        pass


def spawn_medium(
    command_line: str,
    cwd: str | Path,
    env: dict[str, str] | None = None,
    timeout: float = 240.0,
) -> tuple[bool, int | None, str]:
    """Run *command_line* with a medium-integrity token.

    Tries, in order: explorer's token (normal desktop), any other same-session
    medium-integrity shell/broker process, a Medium-integrity restricted token
    derived from the current (elevated) token, and finally a direct launch with
    the current token (e.g. all-elevated Administrator/cloud-PC sessions).
    Returns ``(started, exit_code, error)``.
    """
    _configure()
    reasons: list[str] = []
    tried: set[int] = set()

    def fail(message: str) -> None:
        reasons.append(message)
        _log_route(f"medium-process: {message}")

    def try_pid(pid: int, label: str):
        tried.add(pid)
        token, error = _duplicate_pid_token(pid)
        if token is None:
            fail(f"{label} pid={pid}: {error}")
            return None
        try:
            if _token_elevated(token):
                fail(f"{label} pid={pid}: 进程已提权，无法借出其令牌")
                return None
            rid = _token_integrity_rid(token)
            if rid is not None and rid != _MEDIUM_INTEGRITY_RID:
                fail(f"{label} pid={pid}: 完整性级别 0x{rid:x}，不是中权限")
                return None
            started, code, error = _spawn_with_token(
                token, command_line, cwd, env, timeout
            )
            if started:
                level = "INFO" if not code else "WARNING"
                _log_route(
                    f"medium-process: 通过 {label} pid={pid} 启动成功 "
                    f"exit_code={code}",
                    level,
                )
                return (True, code, "")
            fail(f"{label} pid={pid}: {error}")
            return None
        finally:
            if token:
                _kernel32.CloseHandle(token)

    pid = explorer_pid()
    if pid:
        result = try_pid(pid, "explorer")
        if result is not None:
            return result
    else:
        fail("explorer: 找不到 explorer.exe")

    candidates = _candidate_medium_pids(tried)
    _log_route(
        f"medium-process: 同会话中权限候选进程 {len(candidates)} 个"
    )
    for candidate_pid, name in candidates:
        result = try_pid(candidate_pid, name)
        if result is not None:
            return result

    token, error = _synthesized_medium_token()
    if token is not None:
        try:
            started, code, spawn_error = _spawn_with_token(
                token, command_line, cwd, env, timeout
            )
            if started:
                level = "INFO" if not code else "WARNING"
                _log_route(
                    f"medium-process: 通过派生中权限令牌启动成功 "
                    f"exit_code={code}",
                    level,
                )
                return (True, code, "")
            fail(f"synthesized: {spawn_error}")
        finally:
            if token:
                _kernel32.CloseHandle(token)
    else:
        fail(f"synthesized: {error}")

    # Last resort: launch with the current token.  WebView2 may still work on
    # newer builds; if it does not, Timbre logs the real failure.
    started, code, direct_error = _direct_spawn(command_line, cwd, env, timeout)
    if started:
        fail_note = "; ".join(reasons[-3:])
        _log_route(
            "medium-process: 中权限令牌均不可用，已使用当前权限直接启动 "
            f"exit_code={code} ({fail_note})"
        )
        return (True, code, "")
    fail(direct_error)
    return False, None, "; ".join(reasons[-5:])
