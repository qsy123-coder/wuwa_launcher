"""Medium-integrity Timbre host (for an elevated launcher).

WebView2 refuses to create its browser process when Timbre runs elevated, so
the DevTools page never opens.  When the launcher is elevated (administrator
manifest), :class:`TimbreClient` starts this hidden helper with explorer's
medium token; the helper launches Timbre at medium integrity, keeps its window
hidden and reports the Timbre PID in a ready file.  The elevated launcher then
talks to Timbre's loopback DevTools port normally.

The helper also watches the launcher process that asked for it: if the
launcher disappears without running its shutdown hooks, the helper stops
Timbre so the WebView2 user-data directory is not left locked by an orphan.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

from . import startup_log


def _write_json(path: Path, data: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.replace(temp, path)


def _pid_alive(pid: int) -> bool:
    """Best-effort check whether *pid* is still running (Windows or POSIX)."""
    if pid <= 0:
        return True
    if os.name == "nt":
        try:
            import ctypes

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.OpenProcess.restype = ctypes.c_void_p
            kernel32.OpenProcess.argtypes = [
                ctypes.c_ulong,
                ctypes.c_int,
                ctypes.c_ulong,
            ]
            kernel32.GetExitCodeProcess.argtypes = [
                ctypes.c_void_p,
                ctypes.POINTER(ctypes.c_ulong),
            ]
            kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
            handle = kernel32.OpenProcess(0x1000, 0, int(pid))
            if not handle:
                # ERROR_ACCESS_DENIED (5) still means the process exists.
                return ctypes.get_last_error() == 5
            try:
                code = ctypes.c_ulong(0)
                if kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                    return int(code.value) == 259  # STILL_ACTIVE
                return True
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            pass
    try:
        import psutil

        return bool(psutil.pid_exists(int(pid)))
    except Exception:
        return True


def _stop(proc: subprocess.Popen) -> None:
    try:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(3)
            except subprocess.TimeoutExpired:
                proc.kill()
                try:
                    proc.wait(2)
                except subprocess.TimeoutExpired:
                    pass
    except Exception:
        pass


def _wait_owned(proc: subprocess.Popen, owner_pid: int) -> None:
    """Block until Timbre exits, stopping it if its owning launcher dies."""
    if owner_pid <= 0:
        proc.wait()
        return
    while proc.poll() is None:
        if not _pid_alive(owner_pid):
            startup_log.log(
                f"timbre-host: 启动器进程 {owner_pid} 已退出，"
                f"结束隐藏 Timbre pid={proc.pid}"
            )
            _stop(proc)
            return
        time.sleep(0.5)


def _token_summary() -> str:
    """Describe the host's current token (elevation/integrity/restrictions)."""
    try:
        import ctypes
        from ctypes import wintypes

        advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        advapi32.OpenProcessToken.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.HANDLE),
        ]
        advapi32.OpenProcessToken.restype = wintypes.BOOL
        advapi32.GetTokenInformation.argtypes = [
            wintypes.HANDLE,
            ctypes.c_int,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
        ]
        advapi32.GetTokenInformation.restype = wintypes.BOOL
        advapi32.GetSidSubAuthorityCount.argtypes = [ctypes.c_void_p]
        advapi32.GetSidSubAuthorityCount.restype = ctypes.POINTER(wintypes.BYTE)
        advapi32.GetSidSubAuthority.argtypes = [ctypes.c_void_p, wintypes.DWORD]
        advapi32.GetSidSubAuthority.restype = ctypes.POINTER(wintypes.DWORD)

        token = wintypes.HANDLE()
        if not advapi32.OpenProcessToken(
            kernel32.GetCurrentProcess(), 0x0008, ctypes.byref(token)
        ):
            return f"OpenProcessToken={ctypes.get_last_error()}"

        def _dword(info_class: int) -> int | None:
            value = wintypes.DWORD(0)
            returned = wintypes.DWORD(0)
            ok = advapi32.GetTokenInformation(
                token,
                info_class,
                ctypes.byref(value),
                ctypes.sizeof(value),
                ctypes.byref(returned),
            )
            return int(value.value) if ok else None

        try:
            elevated = _dword(20)
            elevation_type = _dword(18)
            has_restrictions = _dword(21)
            size = wintypes.DWORD(0)
            advapi32.GetTokenInformation(
                token, 25, None, 0, ctypes.byref(size)
            )
            integrity = "unknown"
            if size.value:
                buffer = ctypes.create_string_buffer(size.value)
                if advapi32.GetTokenInformation(
                    token, 25, buffer, size.value, ctypes.byref(size)
                ):
                    class _SidAndAttributes(ctypes.Structure):
                        _fields_ = [
                            ("Sid", ctypes.c_void_p),
                            ("Attributes", wintypes.DWORD),
                        ]

                    class _MandatoryLabel(ctypes.Structure):
                        _fields_ = [("Label", _SidAndAttributes)]

                    label = ctypes.cast(
                        buffer, ctypes.POINTER(_MandatoryLabel)
                    ).contents
                    sid = label.Label.Sid
                    if sid:
                        count = advapi32.GetSidSubAuthorityCount(sid)
                        if count and count.contents.value:
                            rid = advapi32.GetSidSubAuthority(
                                sid, count.contents.value - 1
                            )
                            if rid:
                                integrity = f"0x{rid.contents.value:x}"
            return (
                f"elevated={bool(elevated)} elevation_type={elevation_type} "
                f"has_restrictions={bool(has_restrictions)} "
                f"integrity={integrity}"
            )
        finally:
            kernel32.CloseHandle(token)
    except Exception as exc:  # noqa: BLE001
        return f"unknown({type(exc).__name__}: {exc})"


def _whoami_groups() -> str:
    try:
        result = subprocess.run(
            ["whoami.exe", "/groups"],
            capture_output=True,
            timeout=5,
            text=True,
            errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        text = (result.stdout or "") + (result.stderr or "")
        return text.strip()[:4000] or f"<no output rc={result.returncode}>"
    except Exception as exc:  # noqa: BLE001
        return f"<failed: {type(exc).__name__}: {exc}>"


def _icacls(path: Path) -> str:
    try:
        result = subprocess.run(
            ["icacls.exe", str(path)],
            capture_output=True,
            timeout=5,
            text=True,
            errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        text = (result.stdout or "") + (result.stderr or "")
        return text.strip()[:3000] or f"<no output rc={result.returncode}>"
    except Exception as exc:  # noqa: BLE001
        return f"<failed: {type(exc).__name__}: {exc}>"


def _describe_path(path: Path) -> str:
    try:
        exists = path.exists()
        readable = os.access(path, os.R_OK)
        executable = os.access(path, os.X_OK)
        stat = path.stat() if exists else None
        size = stat.st_size if stat is not None else -1
        return (
            f"{path} exists={exists} access_R={readable} "
            f"access_X={executable} size={size}"
        )
    except Exception as exc:  # noqa: BLE001
        return f"{path} stat_failed={type(exc).__name__}: {exc}"


def _log_failure_context(
    step: str, exe: Path | None, cwd: Path | None, result_path: Path | None
) -> None:
    try:
        startup_log.log(
            f"timbre-host: 失败步骤={step} token={_token_summary()}"
        )
        startup_log.log("timbre-host: whoami /groups\n" + _whoami_groups())
        for label, path in (("exe", exe), ("cwd", cwd), ("result", result_path)):
            if path is None:
                continue
            startup_log.log(f"timbre-host: path {_describe_path(path)}")
            startup_log.log(f"timbre-host: icacls[{label}]\n" + _icacls(path))
    except Exception:  # noqa: BLE001
        pass


def run_host(request_path: Path | str) -> int:
    request = Path(request_path)
    result_path: Path | None = None
    exe: Path | None = None
    cwd: Path | None = None
    proc: subprocess.Popen | None = None
    guard = None
    step = "init"
    try:
        startup_log.log(f"timbre-host: 开始 request={request} token={_token_summary()}")
        step = "read_request"
        data = json.loads(request.read_text(encoding="utf-8"))
        result_path = Path(data["result"])
        exe = Path(data["exe"])
        cwd = Path(data.get("cwd") or exe.parent)
        env = dict(data.get("env") or {})
        hide = bool(data.get("hide_windows", True))
        owner_pid = int(data.get("owner_pid") or 0)
        startup_log.log(
            f"timbre-host: 参数 exe={exe} cwd={cwd} result={result_path} "
            f"owner_pid={owner_pid} hide={hide}"
        )
        startup_log.log(f"timbre-host: path {_describe_path(exe)}")
        startup_log.log(f"timbre-host: path {_describe_path(cwd)}")
        startup_log.log(f"timbre-host: path {_describe_path(result_path)}")
        step = "check_owner"
        if owner_pid > 0 and not _pid_alive(owner_pid):
            payload = {"ok": False, "error": "启动器进程已退出"}
            _write_json(result_path, payload)
            return 1
        kwargs: dict[str, object] = {
            "cwd": str(cwd),
            "env": env,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
        }
        if os.name == "nt":
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            startupinfo.wShowWindow = 0
            kwargs["startupinfo"] = startupinfo
            flags = 0
            if hasattr(subprocess, "CREATE_NEW_PROCESS_GROUP"):
                flags |= subprocess.CREATE_NEW_PROCESS_GROUP
            kwargs["creationflags"] = flags
        step = "popen_timbre"
        startup_log.log(f"timbre-host: 准备启动 Timbre exe={exe} cwd={cwd}")
        proc = subprocess.Popen([str(exe)], **kwargs)  # type: ignore[arg-type]
        startup_log.log(f"timbre-host: Timbre 进程已创建 pid={proc.pid}")
        if hide:
            step = "hide_windows"
            try:
                from .timbre_window import hide_timbre_windows

                guard = hide_timbre_windows(proc.pid)
            except Exception as hide_exc:  # noqa: BLE001
                startup_log.log(
                    f"timbre-host: hide_windows 忽略 {type(hide_exc).__name__}: {hide_exc}"
                )
        step = "write_ready"
        _write_json(
            result_path,
            {
                "ok": True,
                "timbre_pid": int(proc.pid),
                "helper_pid": os.getpid(),
            },
        )
        startup_log.log(
            f"timbre-host: 中权限 Timbre 已启动 pid={proc.pid} helper={os.getpid()}"
        )
        step = "wait_owned"
        _wait_owned(proc, owner_pid)
        return 0
    except Exception as exc:
        payload = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        startup_log.log(
            f"timbre-host: 启动失败 步骤={step} {payload['error']}", "WARNING"
        )
        if result_path is not None:
            try:
                _write_json(result_path, payload)
            except Exception:
                pass
        try:
            startup_log.log_exception(exc, f"timbre-host 步骤={step}")
        except Exception:  # noqa: BLE001
            pass
        _log_failure_context(step, exe, cwd, result_path)
        return 1
    finally:
        if guard is not None:
            try:
                guard.stop()
            except Exception:
                pass
        if proc is not None and proc.poll() is None:
            _stop(proc)
