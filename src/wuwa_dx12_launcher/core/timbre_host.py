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


def run_host(request_path: Path | str) -> int:
    request = Path(request_path)
    result_path: Path | None = None
    proc: subprocess.Popen | None = None
    guard = None
    try:
        data = json.loads(request.read_text(encoding="utf-8"))
        result_path = Path(data["result"])
        exe = Path(data["exe"])
        cwd = Path(data.get("cwd") or exe.parent)
        env = dict(data.get("env") or {})
        hide = bool(data.get("hide_windows", True))
        owner_pid = int(data.get("owner_pid") or 0)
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
        proc = subprocess.Popen([str(exe)], **kwargs)  # type: ignore[arg-type]
        if hide:
            try:
                from .timbre_window import hide_timbre_windows

                guard = hide_timbre_windows(proc.pid)
            except Exception:
                pass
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
        _wait_owned(proc, owner_pid)
        return 0
    except Exception as exc:
        payload = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        startup_log.log(f"timbre-host: 启动失败 {payload['error']}", "WARNING")
        if result_path is not None:
            try:
                _write_json(result_path, payload)
            except Exception:
                pass
        return 1
    finally:
        if guard is not None:
            try:
                guard.stop()
            except Exception:
                pass
        if proc is not None and proc.poll() is None:
            _stop(proc)
