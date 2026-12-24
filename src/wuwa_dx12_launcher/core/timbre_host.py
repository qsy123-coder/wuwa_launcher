"""Medium-integrity Timbre host (for an elevated launcher).

WebView2 refuses to create its browser process when Timbre runs elevated, so
the DevTools page never opens.  When the launcher is elevated (administrator
manifest), :class:`TimbreClient` starts this hidden helper with explorer's
medium token; the helper launches Timbre at medium integrity, keeps its window
hidden and reports the Timbre PID in a ready file.  The elevated launcher then
talks to Timbre's loopback DevTools port normally.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from . import startup_log


def _write_json(path: Path, data: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.replace(temp, path)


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
        proc.wait()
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
            try:
                proc.terminate()
            except Exception:
                pass
