"""Diagnostics packaging.

Works in three situations:

* normal GUI/CLI run with a constructed ``Application``;
* ``Application`` construction failed (no config, no portable probe);
* the process died before any normal logging existed.

The early ``startup.log`` / ``last-run.json`` / ``crash-*.txt`` files written
by :mod:`wuwa_dx12_launcher.core.startup_log` are always collected, from every
fallback directory, so a failed start on a fresh cloud desktop still produces
a bundle with a real stack trace.
"""

from __future__ import annotations

import importlib.metadata
import json
import locale
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import startup_log
from .game_log import decode_kuro_log, is_kuro_game_log

if TYPE_CHECKING:
    from ..app import Application

_MAX_COPY = 8 * 1024 * 1024
_LOG_SUFFIXES = {".log", ".txt", ".json", ".xml", ".ini", ".bat"}


# --------------------------------------------------------------------- utils
def _tail(path: Path, limit: int = 256 * 1024) -> str:
    try:
        data = path.read_bytes()
    except OSError:
        return ""
    if len(data) > limit:
        data = data[-limit:]
    return data.decode("utf-8", errors="replace")


def _run(command: list[str], timeout: float = 8.0) -> str:
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            timeout=timeout,
            text=True,
            errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        out = (result.stdout or "") + (result.stderr or "")
        return out.strip() or f"<exit {result.returncode}, no output>"
    except Exception as exc:
        return f"<failed: {exc}>"


def _safe_write(path: Path, text: str) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", errors="backslashreplace")
    except OSError:
        pass


def _safe_json(path: Path, data: Any) -> None:
    _safe_write(
        path, json.dumps(data, ensure_ascii=False, indent=2, default=str)
    )


def _file_info(path: Path) -> dict[str, object]:
    try:
        stat = path.stat()
        return {
            "path": str(path),
            "exists": True,
            "is_file": path.is_file(),
            "is_dir": path.is_dir(),
            "size": stat.st_size,
            "mtime": datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds"),
        }
    except OSError as exc:
        return {"path": str(path), "exists": False, "error": str(exc)}


def _attr(obj: Any, name: str, default: Any = None) -> Any:
    try:
        return getattr(obj, name)
    except Exception:
        return default


def _stamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


# ----------------------------------------------------------------- locations
def _output_dir(app: Any | None, override: Path | None) -> Path:
    candidates: list[Path] = []
    if override is not None:
        candidates.append(Path(override))
    logs = _attr(_attr(app, "paths", None), "logs", None)
    if logs is not None:
        candidates.append(Path(logs))
    portable_data = _attr(_attr(app, "portable", None), "data", None)
    if portable_data is not None:
        candidates.append(Path(portable_data) / "logs")
    current = startup_log.log_dir()
    if current is not None:
        candidates.append(current)
    for directory in startup_log.candidate_dirs():
        candidates.append(directory)

    for directory in candidates:
        try:
            directory.mkdir(parents=True, exist_ok=True)
            probe = directory / f".diag-write-{os.getpid()}"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
            return directory
        except OSError:
            continue
    return Path(tempfile.mkdtemp(prefix="wuwa-diag-"))


_TAIL_LIMIT = 2 * 1024 * 1024
_TAIL_NAMES = {"d3d11_log.txt", "overtone.log"}


def _tail_limit(name: str) -> int | None:
    """Large per-frame logs are shipped by tail instead of being skipped."""
    lowered = name.lower()
    if is_kuro_game_log(name):
        # 游戏日志解密后才有阅读价值；大文件按尾部截断。
        return _TAIL_LIMIT
    if lowered in _TAIL_NAMES:
        return _TAIL_LIMIT
    if lowered.startswith("wuthering waves") and lowered.endswith(".log"):
        return _TAIL_LIMIT
    return None


def _log_sources(app: Any | None) -> list[tuple[Path, str]]:
    """(file, origin) pairs for every log-ish file worth shipping."""
    found: list[tuple[Path, str]] = []
    seen: set[str] = set()

    def add(path: Path, origin: str) -> None:
        try:
            if not path.is_file():
                return
            lowered = path.name.lower()
            suffix = path.suffix.lower()
            if suffix == ".png":
                # Dialog screenshots captured by the Overtone process watcher.
                if not lowered.startswith(("dialog-", "window-")):
                    return
            elif suffix not in _LOG_SUFFIXES and ".log." not in lowered:
                return
            key = str(path.resolve()).lower()
            if key in seen:
                return
            if _tail_limit(path.name) is None and path.stat().st_size > _MAX_COPY:
                return
            seen.add(key)
            found.append((path, origin))
        except OSError:
            return

    app_logs = _attr(_attr(app, "paths", None), "logs", None)
    if app_logs is not None:
        for item in _iter_dir(Path(app_logs)):
            add(item, "app")
    portable_data = _attr(_attr(app, "portable", None), "data", None)
    if portable_data is not None:
        for item in _iter_dir(Path(portable_data) / "logs"):
            add(item, "portable")
        # A mode switch backs up Win64\ReShade.log before deleting it; that is
        # the only copy of the failed DX12 attempt after falling back to DX11.
        try:
            backups = sorted(
                (Path(portable_data) / "backups").glob("*/Win64__*.log")
            )[-8:]
        except OSError:
            backups = []
        for item in backups:
            add(item, "backup")

    for directory in startup_log.candidate_dirs():
        origin = "startup"
        if startup_log.log_dir() is not None and directory == startup_log.log_dir():
            origin = "startup"
        for item in _iter_dir(directory):
            add(item, origin)

    config = _attr(app, "config", None)
    wwmi = _attr(config, "wwmi_dir", "") or ""
    game = _attr(config, "game_root", "") or ""
    xxmi = _attr(config, "xxmi_exe", "") or ""
    if wwmi:
        add(Path(wwmi) / "reshade" / "ReShade.log", "reshade")
        add(Path(wwmi) / "d3dx.log", "xxmi")
        # 3DMigoto's own log is the only place that says whether the mod layer
        # hooked the game's swap chain (green text / mods) even when ReShade
        # looks healthy.
        add(Path(wwmi) / "d3d11_log.txt", "migoto")
        # The Smooth Motion swap-chain proxy logs every vtable patch and
        # Present it routes back into 3DMigoto.
        add(Path(wwmi) / "WuWaSwapchainProxy.log", "proxy")
    if game:
        win64 = Path(game) / "Client" / "Binaries" / "Win64"
        add(win64 / "ReShade.log", "game")
        for item in sorted(_iter_dir(win64 / "CrashSightLog"))[-3:]:
            add(item, "crash")
        # UE's own log says whether the engine reached rendering and which
        # graphics API / DLSS feature it created.  Include the newest logs
        # by mtime (cgsdk_.log is the Kuro SDK log and sorts before Client*).
        logs_dir = Path(game) / "Client" / "Saved" / "Logs"
        try:
            recent_logs = sorted(
                _iter_dir(logs_dir),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )[:6]
        except OSError:
            recent_logs = sorted(_iter_dir(logs_dir))[-2:]
        for item in recent_logs:
            add(item, "game")
        add(logs_dir / "cgsdk_.log", "game")
        for sub in ("LauncherBridge", "PatchTemp", "Resources"):
            try:
                sub_dir = Path(game) / "Client" / "Saved" / sub
                if sub_dir.is_dir():
                    for item in sorted(sub_dir.rglob("*"))[:30]:
                        if item.is_file():
                            add(item, "launcher")
            except OSError:
                pass
        for item in sorted(
            _iter_dir(Path(game) / "Client" / "Saved" / "Crashes")
        )[-12:]:
            add(item, "crash")
        crashes = Path(game) / "Client" / "Saved" / "Crashes"
        try:
            if crashes.is_dir():
                for item in sorted(crashes.rglob("*"))[:12]:
                    if item.is_file():
                        add(item, "crash")
        except OSError:
            pass
        # DX12 add-on output lives only in Win64; without it a failed DX12
        # launch cannot be explained from the bundle.
        for name in (
            "wwmi_dx12_addon.log",
            "wwmi_dx12_addon.prev.log",
            "wwmi_dx12_crash.log",
            "ReShade.ini",
            "dlss5-nr.build.json",
            "MFGAdaUnlock.ini",
        ):
            add(win64 / name, "game")
    if xxmi:
        add(Path(xxmi).parent.parent.parent / "XXMI Launcher Log.txt", "xxmi")
    local = os.environ.get("LOCALAPPDATA")
    if local:
        # Overtone's own run log says whether the host injected and how many
        # mods the profile chose; Timbre's log says whether intake described
        # the new mods.  Neither is under the launcher's data folder.
        overtone_dir = Path(local) / "Overtone"
        add(overtone_dir / "wuwa" / "overtone.log", "overtone")
        add(overtone_dir / "timbre.log", "timbre")
        for item in _iter_dir(overtone_dir):
            add(item, "overtone")
        for item in _iter_dir(overtone_dir / "wuwa"):
            add(item, "overtone")
        for item in _iter_dir(
            Path(local) / "CrashReportClient" / "Saved" / "Logs"
        ):
            add(item, "crash")
    return found


def _iter_dir(directory: Path) -> list[Path]:
    try:
        if not directory.is_dir():
            return []
        return sorted(
            (p for p in directory.iterdir() if p.is_file()),
            key=lambda p: p.name,
        )
    except OSError:
        return []


# ---------------------------------------------------------------- collectors
def _summary(app: Any | None, reason: str, stage: Path) -> dict[str, object]:
    data: dict[str, object] = {
        "created": datetime.now().isoformat(timespec="seconds"),
        "session": startup_log.SESSION,
        "reason": reason,
        "computer": platform.node(),
        "user": os.environ.get("USERNAME", ""),
        "cwd": _safe_cwd(),
        "argv": sys.argv,
        "executable": sys.executable,
        "argv0": sys.argv[0] if sys.argv else "",
        "frozen": bool(getattr(sys, "frozen", False)),
        "compiled": bool(
            "__compiled__" in globals()
            or getattr(sys, "_nuitka_binary_dir", None)
            or hasattr(sys, "compiled")
        ),
        "python": sys.version.replace("\n", " "),
        "platform": platform.platform(),
        "startup_log": str(startup_log.log_path() or ""),
        "log_dirs": [str(d) for d in startup_log.candidate_dirs()],
        "bitness": 64 if sys.maxsize > 2**32 else 32,
        "stderr_present": sys.stderr is not None,
    }
    try:
        from .. import __version__ as pkg_version

        data["launcher_version"] = pkg_version
    except Exception:
        data["launcher_version"] = ""
    if app is not None:
        data["portable"] = bool(_attr(app, "portable", None))
        portable = _attr(app, "portable", None)
        data["root"] = str(_attr(portable, "root", "") or "")
        data["payload"] = str(_attr(portable, "payload", "") or "")
        data["data"] = str(_attr(_attr(app, "paths", None), "base", "") or "")
        config = _attr(app, "config", None)
        try:
            data["config"] = config.to_dict()
        except Exception as exc:
            data["config"] = {"error": str(exc)}
        startup_error = _attr(app, "startup_error", None)
        if startup_error is not None:
            data["startup_error"] = {
                "type": type(startup_error).__name__,
                "text": str(startup_error),
                "attrs": {
                    k: getattr(startup_error, k, None)
                    for k in ("code", "message", "hint", "detail", "context")
                },
            }
        try:
            data["mode_status"] = app.dual_mode.status()
        except Exception as exc:
            data["mode_status"] = {"error": f"{type(exc).__name__}: {exc}"}
        try:
            data["timbre_bundle"] = str(app.timbre_bundle or "")
        except Exception:
            data["timbre_bundle"] = ""
        try:
            state_file = Path(app.paths.base) / "overtone-intake.json"
            data["overtone_intake_state"] = (
                json.loads(state_file.read_text(encoding="utf-8"))
                if state_file.is_file()
                else {}
            )
        except Exception as exc:
            data["overtone_intake_state"] = {"error": str(exc)}
        try:
            from .mods import count_mods

            wwmi = _attr(config, "wwmi_dir", "") or ""
            if wwmi:
                data["mods"] = count_mods(Path(wwmi) / "Mods").to_dict()
        except Exception as exc:
            data["mods"] = {"error": f"{type(exc).__name__}: {exc}"}
    else:
        data["portable"] = None
        data["application"] = "not constructed"

    if _attr(_attr(app, "portable", None), "payload", None):
        try:
            from .payload import PayloadStore

            payload_root = Path(app.portable.payload)
            manifest = PayloadStore(payload_root).manifest()
            data["payload_manifest"] = {
                "version": manifest.version,
                "created": manifest.created,
                "files": len(manifest.files),
            }
            # Missing / half-copied files only: hashing 1.2 GB during
            # 导出诊断 is not worth it, and those two failures are the ones
            # that survive a re-extract badly enough to need support.
            problems = manifest.verify(payload_root, hash=False)
            data["payload_verify"] = {
                "checked": len(manifest.files),
                "problem_count": len(problems),
                "problems": problems[:50],
            }
        except Exception as exc:
            data["payload_manifest_error"] = str(exc)

    try:
        from .win32 import _compiled_entry, is_admin

        data["admin"] = is_admin()
        try:
            data["elevation_entry"] = str(_compiled_entry() or "")
        except Exception as exc:
            data["elevation_entry"] = f"error: {exc}"
    except Exception:
        data["admin"] = None
    return data


def _safe_cwd() -> str:
    try:
        return os.getcwd()
    except OSError:
        return "<unavailable>"


def _python_text() -> str:
    lines = [
        f"sys.version: {sys.version.replace(chr(10), ' ')}",
        f"sys.executable: {sys.executable}",
        f"sys.prefix: {sys.prefix}",
        f"sys.base_prefix: {getattr(sys, 'base_prefix', '')}",
        f"sys.frozen: {getattr(sys, 'frozen', False)}",
        f"nuitka: {bool(getattr(sys, '_nuitka_binary_dir', None))}",
        f"meipass: {getattr(sys, '_MEIPASS', '')}",
        f"sys.maxsize: {sys.maxsize}",
        f"sys.flags: {sys.flags}",
        f"default encoding: {sys.getdefaultencoding()}",
        f"filesystem encoding: {sys.getfilesystemencoding()}",
        f"preferred encoding: {locale.getpreferredencoding(False)}",
        f"sys.path:",
    ]
    for item in sys.path:
        lines.append(f"  {item}")
    lines.append("")
    lines.append("packages:")
    for name in (
        "customtkinter",
        "darkdetect",
        "pillow",
        "psutil",
        "requests",
        "cryptography",
        "certifi",
    ):
        try:
            lines.append(f"  {name}: {importlib.metadata.version(name)}")
        except Exception as exc:
            lines.append(f"  {name}: <unavailable: {exc}>")
    lines.append("")
    lines.append("tkinter:")
    try:
        import tkinter

        lines.append(f"  TkVersion: {tkinter.TkVersion}")
        lines.append(f"  TclVersion: {tkinter.TclVersion}")
        interp = tkinter.Tcl()
        lines.append(f"  patchlevel: {interp.eval('info patchlevel')}")
        lines.append(f"  library: {interp.eval('info library')}")
    except Exception as exc:
        lines.append(f"  error: {type(exc).__name__}: {exc}")
    lines.append("")
    lines.append("environment:")
    for key in sorted(os.environ):
        value = os.environ[key]
        if _is_sensitive(key):
            value = "<redacted>"
        lines.append(f"  {key}={value}")
    return "\n".join(lines)


def _is_sensitive(key: str) -> bool:
    upper = key.upper()
    return any(
        token in upper
        for token in ("TOKEN", "SECRET", "PASSWORD", "PASSWD", "PRIVATE_KEY", "APIKEY")
    )


def _probe_text(app: Any | None) -> str:
    lines: list[str] = []
    commands = [
        ("cmd ver", ["cmd", "/c", "ver"], 5.0),
        ("whoami", ["whoami"], 5.0),
        ("where python", ["where", "python"], 5.0),
        ("python --version", ["python", "--version"], 5.0),
        (
            "powershell version",
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "$PSVersionTable.PSVersion.ToString()",
            ],
            10.0,
        ),
        (
            "OS",
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "Get-CimInstance Win32_OperatingSystem | Select-Object Caption,Version,BuildNumber,OSArchitecture | Format-List",
            ],
            15.0,
        ),
        (
            "GPU",
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "Get-CimInstance Win32_VideoController | Select-Object Name,DriverVersion,AdapterRAM | Format-List",
            ],
            15.0,
        ),
        (
            "Defender",
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "Get-MpComputerStatus | Select-Object AntivirusEnabled,RealTimeProtectionEnabled,AMServiceEnabled | Format-List",
            ],
            15.0,
        ),
        (
            "session",
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "(Get-Process -Id $PID).SessionId; [Environment]::UserInteractive",
            ],
            10.0,
        ),
    ]
    for label, command, timeout in commands:
        lines.append(f"### {label}")
        lines.append(_run(command, timeout=timeout))
        lines.append("")

    lines.append("### display metrics")
    try:
        import ctypes

        user32 = ctypes.windll.user32
        lines.append(f"screen: {user32.GetSystemMetrics(0)}x{user32.GetSystemMetrics(1)}")
        try:
            lines.append(f"dpi: {user32.GetDpiForSystem()}")
        except Exception:
            pass
        lines.append(f"remote session: {user32.GetSystemMetrics(0x1000)}")
        lines.append(f"RDP: {user32.GetSystemMetrics(0x1001)}")
    except Exception as exc:
        lines.append(f"error: {type(exc).__name__}: {exc}")
    lines.append("")

    lines.append("### path checks")
    paths: list[Path] = []
    config = _attr(app, "config", None)
    if config is not None:
        for value in (
            _attr(config, "game_root", ""),
            _attr(config, "wwmi_dir", ""),
            _attr(config, "xxmi_exe", ""),
        ):
            if value:
                paths.append(Path(value))
                if "wwmi" in str(value).lower():
                    wwmi_path = Path(value)
                    paths.extend(
                        [
                            wwmi_path / "Core" / "WWMI",
                            wwmi_path / "Mods",
                            wwmi_path / "reshade" / "d3d12.dll",
                        ]
                    )
    portable = _attr(app, "portable", None)
    if portable is not None:
        paths.extend(
            [
                Path(_attr(portable, "root", ".")),
                Path(_attr(portable, "payload", ".")),
                Path(_attr(portable, "payload", ".")) / "XXMI",
                Path(_attr(portable, "data", ".")),
                Path(_attr(portable, "data", ".")) / "XXMI",
            ]
        )
    else:
        for directory in startup_log.candidate_dirs():
            paths.append(directory)
    for path in paths:
        lines.append(json.dumps(_file_info(path), ensure_ascii=False))
    lines.append("")

    lines.append("### write test")
    directory = startup_log.log_dir()
    if directory is not None:
        try:
            probe = directory / f".write-test-{os.getpid()}"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
            lines.append(f"writable: {directory}")
        except OSError as exc:
            lines.append(f"NOT writable: {directory}: {exc}")
    return "\n".join(lines)


def _system_text() -> str:
    lines = [
        f"platform: {platform.platform()}",
        f"version: {platform.version()}",
        f"machine: {platform.machine()}",
        f"processor: {platform.processor()}",
        f"node: {platform.node()}",
        f"user: {os.environ.get('USERNAME', '')}",
        f"cwd: {_safe_cwd()}",
        f"sys.executable: {sys.executable}",
        f"frozen: {getattr(sys, 'frozen', False)}",
        "python: " + sys.version.replace("\n", " "),
        "",
        "Processes:",
    ]
    try:
        import psutil

        for process in psutil.process_iter(["pid", "name"]):
            try:
                lines.append(
                    f"{process.info['pid']:>7} {process.info.get('name', '')}"
                )
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
    except Exception as exc:
        lines.append(f"<psutil unavailable: {type(exc).__name__}: {exc}>")
    return "\n".join(lines)


def _processes_text() -> str:
    """One JSON row per process with parent, exe and command line."""
    rows: list[str] = []
    try:
        import psutil

        for process in psutil.process_iter(
            [
                "pid",
                "ppid",
                "name",
                "exe",
                "cmdline",
                "create_time",
                "username",
            ]
        ):
            try:
                info = process.info
                created = info.get("create_time")
                rows.append(
                    json.dumps(
                        {
                            "pid": info.get("pid"),
                            "ppid": info.get("ppid"),
                            "name": info.get("name"),
                            "exe": info.get("exe") or "",
                            "cmdline": " ".join(
                                str(item) for item in (info.get("cmdline") or [])
                            )[:500],
                            "created": (
                                datetime.fromtimestamp(created).isoformat(
                                    timespec="seconds"
                                )
                                if created
                                else ""
                            ),
                            "username": info.get("username") or "",
                        },
                        ensure_ascii=False,
                        default=str,
                    )
                )
            except (psutil.Error, OSError, ValueError, TypeError):
                continue
    except Exception as exc:  # noqa: BLE001
        return f"<psutil unavailable: {type(exc).__name__}: {exc}>"
    return "\n".join(rows)


_GAME_WINDOW_PROCESSES = {
    "client-win64-shipping.exe",
    "wuthering waves.exe",
    "krwebclient.exe",
    "krsdkexternal.exe",
}
_DIALOG_TITLE_HINTS = (
    "error",
    "failed",
    "warning",
    "crash",
    "cannot",
    "unable",
    "错误",
    "失败",
    "警告",
    "提示",
    "异常",
    "崩溃",
    "无法",
)


def _process_names_by_pid() -> dict[int, str]:
    names: dict[int, str] = {}
    try:
        import psutil

        for process in psutil.process_iter(["pid", "name"]):
            try:
                names[int(process.info["pid"])] = str(
                    process.info.get("name") or ""
                )
            except (psutil.Error, OSError, ValueError, TypeError):
                continue
    except Exception:  # noqa: BLE001
        pass
    return names


def _windows_text() -> str:
    """Every visible top-level window with child control texts (dialogs)."""
    if os.name != "nt":
        return "(not Windows)"
    try:
        from . import window_probe

        rows = window_probe.enumerate_windows(
            pids=None, visible_only=True, max_windows=400
        )
    except Exception as exc:  # noqa: BLE001
        return f"<window enumeration failed: {type(exc).__name__}: {exc}>"
    names = _process_names_by_pid()
    lines: list[str] = []
    for row in rows:
        item = dict(row)
        item["process"] = names.get(int(row.get("pid") or 0), "")
        lines.append(json.dumps(item, ensure_ascii=False, default=str))
    return "\n".join(lines) or "(no visible windows)"


def _capture_windows(stage: Path) -> list[str]:
    """Screenshot game windows and dialogs so empty-title popups are readable."""
    if os.name != "nt":
        return []
    try:
        from . import window_probe

        rows = window_probe.enumerate_windows(
            pids=None, visible_only=True, max_windows=400
        )
    except Exception as exc:  # noqa: BLE001
        _safe_write(
            stage / "windows" / "INDEX.txt",
            f"<window enumeration failed: {type(exc).__name__}: {exc}>",
        )
        return []
    names = _process_names_by_pid()
    lines: list[str] = []
    for row in rows:
        pid = int(row.get("pid") or 0)
        name = names.get(pid, "")
        title = str(row.get("title") or "")
        cls = str(row.get("class") or "")
        text = str(row.get("text") or "")
        haystack = f"{title} {text}".lower()
        interesting = (
            name.lower() in _GAME_WINDOW_PROCESSES
            or cls == "#32770"
            or any(hint in haystack for hint in _DIALOG_TITLE_HINTS)
        )
        if not interesting:
            continue
        raw_hwnd = str(row.get("hwnd") or "")
        try:
            hwnd = (
                int(raw_hwnd, 16)
                if raw_hwnd.lower().startswith("0x")
                else int(raw_hwnd)
            )
        except ValueError:
            continue
        rect = row.get("rect")
        box = (
            tuple(int(value) for value in rect)
            if isinstance(rect, (list, tuple)) and len(rect) == 4
            else None
        )
        filename = f"win-{pid}-{hwnd:x}.png"
        saved = window_probe.capture_window_png(
            hwnd, stage / "windows" / filename, rect=box
        )
        item = dict(row)
        item["process"] = name
        item["screenshot"] = filename if saved else ""
        lines.append(json.dumps(item, ensure_ascii=False, default=str))
    _safe_write(
        stage / "windows" / "INDEX.txt",
        "\n".join(lines) or "(no game or dialog windows)",
    )
    return lines


def _events_text() -> str:
    """Recent Windows Application events (game crashes / process exits)."""
    if os.name != "nt":
        return "(not Windows)"
    script = (
        "$since=(Get-Date).AddMinutes(-30);"
        "try {"
        "Get-WinEvent -FilterHashtable @{LogName='Application';StartTime=$since} "
        "-ErrorAction SilentlyContinue | "
        "Where-Object { (($_.Level -ge 1 -and $_.Level -le 3) -or "
        "$_.ProviderName -match 'Application Error|Application Hang|"
        "Windows Error Reporting') -and "
        "$_.ProviderName -ne 'VBScriptDeprecationAlert' -and "
        "$_.ProviderName -ne 'Microsoft-Windows-Security-SPP' } | "
        "Select-Object -First 100 TimeCreated,ProviderName,Id,"
        "LevelDisplayName,Message | Format-List"
        "} catch { $_ | Out-String }"
    )
    return _run(
        ["powershell", "-NoProfile", "-Command", script], timeout=25.0
    )


def _wwmi_text(app: Any | None) -> str:
    """WWMI layout + d3dx.ini switches, so a silent 3DMigoto is visible."""
    lines = ["WWMI layout:"]
    config = _attr(app, "config", None)
    wwmi = _attr(config, "wwmi_dir", "") or ""
    if not wwmi:
        return "\n".join(lines + ["  <wwmi_dir not configured>"])
    root = Path(wwmi)
    for name in (
        "d3d11.dll",
        "d3dx.ini",
        "d3dx_user.ini",
        "d3d11_log.txt",
        "WuWaSwapchainProxy.dll",
        "WuWaSwapchainProxy.log",
        "Core",
        "Core/WWMI",
        "reshade/d3d12.dll",
        "reshade/renodx-dlss5.addon64",
        "reshade/nvngx_dlssnr.dll",
        "Mods",
    ):
        path = root / name
        try:
            if path.is_file():
                stat = path.stat()
                lines.append(f"  {name}: file {stat.st_size} bytes mtime={stat.st_mtime:.0f}")
            elif path.is_dir():
                lines.append(f"  {name}: dir")
            else:
                lines.append(f"  {name}: MISSING")
        except OSError as exc:
            lines.append(f"  {name}: <{exc}>")
    ini = root / "d3dx.ini"
    try:
        text = ini.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        text = ""
    section = ""
    for line in text.splitlines()[:4000]:
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            section = stripped.strip("[]").lower()
            continue
        if section in {"logging", "loader", "include", "system"} and "=" in stripped:
            key, value = stripped.split("=", 1)
            if key.strip().lower() in {
                "log_level",
                "unbuffered",
                "crash",
                "loader",
                "dll_initialization_delay",
                "skip_early_includes_load",
            }:
                lines.append(f"  d3dx.ini[{section}] {key.strip()} = {value.strip()}")
    if config is not None:
        lines.append(
            "  launcher coexist: {} delay_ms={}".format(
                bool(getattr(config, "coexist", False)),
                getattr(config, "coexist_delay_ms", 150),
            )
        )
    try:
        from .mods import count_mods

        summary = count_mods(root / "Mods")
        lines.append(f"  mods: {summary.count}")
        for name in summary.names[:10]:
            lines.append(f"    - {name}")
    except Exception as exc:
        lines.append(f"  mods: <{type(exc).__name__}: {exc}>")
    return "\n".join(lines)


def _nvidia_app_state() -> list[str]:
    """Per-game DLSS override as recorded by the NVIDIA App itself.

    ``stateMaskFG`` is the frame-generation override; when it is 1 the App's
    “AI 插帧” is the DLSS-G override (DX12 only), not Smooth Motion.
    """
    base = (
        Path(os.environ.get("LOCALAPPDATA", ""))
        / "NVIDIA Corporation"
        / "NVIDIA App"
        / "NvBackend"
    )
    out = ["NVIDIA App per-game state:"]
    local_id = None
    try:
        data = json.loads((base / "ApplicationStorage.json").read_text(encoding="utf-8-sig"))
        for entry in data.get("Applications", []):
            app = entry.get("Application", {})
            names = f"{app.get('DisplayName', '')} {app.get('ShortName', '')}".lower()
            if "wuthering" not in names:
                continue
            local_id = entry.get("LocalId")
            out.append(f"  game: {app.get('DisplayName')} (localId={local_id})")
            out.append(f"  LaunchCmd: {app.get('LaunchCmd')}")
            out.append(f"  DriverProfile: {app.get('DriverProfile')}")
            out.append(f"  Disable_FG_Override: {app.get('Disable_FG_Override')}")
    except (OSError, json.JSONDecodeError) as exc:
        out.append(f"  <ApplicationStorage unreadable: {type(exc).__name__}>")
    if local_id is not None:
        try:
            state = json.loads((base / "ngxdlssoverridestate.json").read_text(encoding="utf-8-sig"))
            blob = state.get(str(local_id)) or {}
            out.append(
                "  stateMaskFG={} stateMaskSR={} stateMaskRR={}".format(
                    blob.get("stateMaskFG"), blob.get("stateMaskSR"), blob.get("stateMaskRR")
                )
            )
        except (OSError, json.JSONDecodeError):
            pass
    if len(out) == 1:
        out.append("  <Wuthering Waves not registered in NVIDIA App>")
    return out


def _nvidia_sm_text() -> str:
    """Record whether NVIDIA Smooth Motion sits inside the game process.

    A customer report of "no green text / mods gone" is otherwise
    indistinguishable from a broken injection: the modules are loaded and the
    add-on registered, but the driver's frame generator owns the swap chain.
    """
    lines = ["NVIDIA Smooth Motion (AI 插帧) probe:"]
    try:
        import winreg

        from .nvidia_smooth_motion import nvidia_environment

        for key, value in nvidia_environment().items():
            lines.append(f"{key}: {value}")
    except Exception as exc:
        lines.append(f"<environment unavailable: {type(exc).__name__}: {exc}>")
    try:
        lines.extend(_nvidia_app_state())
    except Exception as exc:
        lines.append(f"<app state unavailable: {type(exc).__name__}: {exc}>")
    try:
        import psutil

        from .nvidia_smooth_motion import probe_smooth_motion

        candidates = []
        for process in psutil.process_iter(["pid", "name"]):
            name = (process.info.get("name") or "").lower()
            if name in {"client-win64-shipping.exe", "wuthering waves.exe"}:
                candidates.append(int(process.info["pid"]))
        if not candidates:
            lines.append("game process: not running")
        for pid in candidates:
            status = probe_smooth_motion(pid)
            lines.append(
                f"pid={pid} active={status.active} modules={status.modules} "
                f"windows={status.windows} detail={status.detail or '-'}"
            )
    except Exception as exc:  # diagnostics must never fail on a probe
        lines.append(f"<probe unavailable: {type(exc).__name__}: {exc}>")
    return "\n".join(lines)


def _files_json(app: Any | None) -> str:
    lines: list[str] = []
    paths: list[Path] = []
    config = _attr(app, "config", None)
    if config is not None:
        game_root = _attr(config, "game_root", "") or ""
        wwmi_dir = _attr(config, "wwmi_dir", "") or ""
        xxmi_exe = _attr(config, "xxmi_exe", "") or ""
        if game_root:
            game_path = Path(game_root)
            paths.extend(
                [
                    game_path,
                    game_path / "Wuthering Waves.exe",
                    game_path / "launcherDownloadConfig.json",
                    game_path / "Client" / "Binaries" / "Win64",
                    game_path
                    / "Client"
                    / "Saved"
                    / "Config"
                    / "WindowsNoEditor"
                    / "Engine.ini",
                    game_path / "Client" / "Config" / "UserEngine.ini",
                    game_path / "Client" / "Saved" / "Logs",
                    game_path / "Client" / "Saved" / "Logs" / "cgsdk_.log",
                    game_path / "Client" / "Saved" / "Crashes",
                    game_path / "Client" / "Saved",
                    game_path / "Client" / "Saved" / "PatchTemp",
                    game_path / "Client" / "Saved" / "Resources",
                    game_path / "Client" / "Saved" / "LauncherBridge",
                    game_path / "Client" / "Saved" / "KRLauncherGameRestarting.lock",
                    game_path
                    / "Client"
                    / "Saved"
                    / "Config"
                    / "WindowsNoEditor"
                    / "GameUserSettings.ini",
                    game_path
                    / "Client"
                    / "Saved"
                    / "Config"
                    / "WindowsNoEditor"
                    / "Engine.ini",
                    game_path / "Client" / "Resources",
                    game_path / "Client" / "Binaries" / "Win64" / "reboot.bat",
                    game_path
                    / "Client"
                    / "Binaries"
                    / "Win64"
                    / "CrashSightLog",
                ]
            )
        if wwmi_dir:
            paths.extend(
                [
                    Path(wwmi_dir),
                    Path(wwmi_dir) / "d3dx.ini",
                    Path(wwmi_dir) / "d3d11.dll",
                    Path(wwmi_dir) / "reshade" / "d3d12.dll",
                    Path(wwmi_dir) / "Core" / "WWMI",
                    Path(wwmi_dir) / "Mods",
                ]
            )
        if xxmi_exe:
            paths.append(Path(xxmi_exe))
    portable = _attr(app, "portable", None)
    if portable is not None:
        paths.extend(
            [Path(_attr(portable, "payload", ".")), Path(_attr(portable, "data", "."))]
        )
    appdata = os.environ.get("APPDATA")
    if appdata:
        paths.extend(
            [
                Path(appdata) / "com.timbre.app" / "games" / "wuwa" / "config.json",
                Path(appdata) / "Overtone" / "settings.ini",
                Path(appdata) / "Overtone" / "payload.ini",
                Path(appdata) / "com.timbre.app" / "releases" / "kept.toml",
            ]
        )
    local = os.environ.get("LOCALAPPDATA")
    if local:
        paths.extend(
            [
                Path(local) / "Overtone",
                Path(local) / "Overtone" / "wuwa",
                Path(local) / "CrashReportClient" / "Saved" / "Logs",
            ]
        )
    for path in paths:
        lines.append(json.dumps(_file_info(path), ensure_ascii=False))
        try:
            if path.is_dir():
                entries: list[dict[str, object]] = []
                for child in sorted(path.iterdir())[:40]:
                    try:
                        stat = child.stat()
                        entries.append(
                            {
                                "name": child.name,
                                "is_dir": child.is_dir(),
                                "size": stat.st_size,
                                "mtime": datetime.fromtimestamp(
                                    stat.st_mtime
                                ).isoformat(timespec="seconds"),
                            }
                        )
                    except OSError as exc:
                        entries.append({"name": child.name, "error": str(exc)})
                lines.append(
                    json.dumps(
                        {"dir_listing": str(path), "entries": entries},
                        ensure_ascii=False,
                    )
                )
        except OSError:
            pass
    return "\n".join(lines)


def _readme(reason: str, sources: list[tuple[Path, str]]) -> str:
    return "\n".join(
        [
            "鸣潮启动器 诊断包",
            "",
            f"生成时间: {datetime.now().isoformat(timespec='seconds')}",
            f"触发原因: {reason or '手动导出'}",
            "",
            "包含:",
            "  summary.json   启动参数、配置、便携路径探测结果",
            "  python.txt     解释器、依赖、tkinter、环境变量（密钥类已脱敏）",
            "  probe.txt      系统/显卡/杀软探测与路径检查",
            "  system.txt     进程列表",
            "  processes.txt  进程父子关系、exe 与命令行（每行一个 JSON）",
            "  events.txt     Windows 应用程序事件日志（崩溃/进程退出）",
            "  files.json     关键文件存在性与大小",
            "  nvidia-sm.txt  英伟达 AI 插帧（Smooth Motion）是否进入游戏进程",
            "  wwmi.txt       WWMI 目录结构、d3dx.ini 关键开关、Mod 数量",
            "  logs/          所有日志、启动日志、崩溃记录、上次运行阶段",
            "  logs/game/     游戏 Client.log 已解密成可读文本（不再是乱码）",
            "  logs/INDEX.txt 每个已收集日志的来源/大小/原始路径",
            "  config/        启动器与 XXMI 配置副本",
            "",
            "如果双击后完全没有窗口，看这些文件（来源目录可能是 logs/app，",
            "也可能是 logs/startup，INDEX.txt 里有准确路径）：",
            "  */startup.log     —— 早期启动日志（进程第一行就写）",
            "  */crash-*.txt     —— 未捕获异常完整堆栈",
            "  */last-run.json   —— 崩溃前最后到达的阶段",
            "",
            f"已收集日志文件数: {len(sources)}",
            "把这个 zip 原样发回即可；不要删除 logs/ 里的空文件。",
        ]
    )


# ------------------------------------------------------------- overtone state
def _tree_totals(path: Path, max_files: int = 20000) -> tuple[int, int]:
    files = 0
    size = 0
    try:
        for root, _dirs, names in os.walk(path):
            for name in names:
                try:
                    size += (Path(root) / name).stat().st_size
                    files += 1
                except OSError:
                    continue
                if files >= max_files:
                    return files, size
    except OSError:
        pass
    return files, size


def _overtone_snapshot(app: Any | None, stage: Path) -> list[str]:
    """Write the state of Overtone's library/profile/vault/shadow into *stage*.

    The generic logs say what the launcher did, but not what each Mod looks
    like on disk (description present? id? DISABLED_? .overtone?) or what the
    vault and a possibly still-running shadow import hold.  This snapshot is
    computed at export time, so it is complete even when a log line was never
    flushed.
    """
    index: list[str] = []
    try:
        from .overtone_import import load_intake_state
        from .overtone_mods import (
            MOD_TOML,
            OvertoneModLibrary,
            iter_mod_roots,
            parse_profile_text,
            read_mod_meta,
            split_disabled,
        )
        from .overtone_vault import VAULT_DIR
    except Exception as exc:
        _safe_write(stage / "overtone-state.txt", f"<import failed: {exc}>")
        return index

    config = _attr(app, "config", None)
    paths = _attr(app, "paths", None)
    wwmi = _attr(config, "wwmi_dir", "") or ""
    explicit = _attr(config, "overtone_library", "") or None
    state: dict[str, object] = {
        "created": datetime.now().isoformat(timespec="seconds"),
        "wwmi_dir": wwmi,
        "overtone_library_config": explicit or "",
    }
    try:
        library = OvertoneModLibrary.discover(
            config, wwmi_dir=wwmi or None, explicit=explicit
        )
    except Exception as exc:
        library = None
        state["error"] = f"库发现失败: {exc}"
    if library is None:
        state.setdefault("error", "未找到 Overtone 库（settings.ini / WWMI\\Mods）")
        _safe_json(stage / "overtone-state.json", state)
        return index

    state["library"] = str(library.root)
    state["profile"] = str(library.profile)
    entries: list[dict[str, object]] = []
    for path in iter_mod_roots(library.root):
        try:
            relative = path.relative_to(library.root).as_posix()
        except ValueError:
            continue
        base_name, disabled = split_disabled(path.name)
        toml = path / MOD_TOML
        meta = read_mod_meta(toml) if toml.is_file() else {}
        try:
            inis = sorted(
                item.name
                for item in path.glob("*.ini")
                if item.is_file()
            )
        except OSError:
            inis = []
        has_meta = (path / ".overtone").is_dir()
        files, size = _tree_totals(path)
        try:
            mtime = datetime.fromtimestamp(
                path.stat().st_mtime
            ).isoformat(timespec="seconds")
        except OSError:
            mtime = ""
        entries.append(
            {
                "relative": relative,
                "folder": path.name,
                "name": base_name,
                "enabled": not disabled,
                "described": toml.is_file(),
                "id": meta.get("id", ""),
                "object": meta.get("object", ""),
                "toml_name": meta.get("name", ""),
                "inis": inis,
                "has_overtone_dir": has_meta,
                "files": files,
                "bytes": size,
                "mtime": mtime,
            }
        )
    state["mods"] = entries
    state["described"] = sum(1 for item in entries if item["described"])
    state["undescribed"] = [
        item["relative"] for item in entries if not item["described"]
    ]

    profile: dict[str, object] = {}
    if library.has_profile():
        try:
            text = library.profile.read_text(encoding="utf-8", errors="replace")
            doc = parse_profile_text(library.profile, text)
            profile = {
                "serial": doc.serial,
                "selected": [
                    {"id": item.get_str("id"), "was": item.get_str("was")}
                    for item in doc.entries
                ],
            }
        except Exception as exc:
            profile = {"error": str(exc)}
    state["profile_state"] = profile

    if paths is not None:
        base = Path(_attr(paths, "base", "") or "")
        if str(base):
            state["intake_state"] = load_intake_state(
                base / "overtone-intake.json"
            )
    cache = _attr(paths, "cache", None) if paths is not None else None
    vault_rows: list[dict[str, object]] = []
    shadow_rows: list[dict[str, object]] = []
    if cache is not None:
        vault_root = Path(cache) / VAULT_DIR
        if vault_root.is_dir():
            for entry in sorted(vault_root.iterdir()):
                if not entry.is_dir():
                    continue
                meta: dict[str, object] = {}
                meta_path = entry / "meta.json"
                try:
                    meta = json.loads(meta_path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    meta = {}
                toml = entry / MOD_TOML
                files, size = _tree_totals(entry)
                vault_rows.append(
                    {
                        "key": entry.name,
                        "relative": meta.get("relative", ""),
                        "toml": toml.is_file(),
                        "files": files,
                        "bytes": size,
                        "toml_size": meta.get("toml_size"),
                        "mod_ini": meta.get("mod_ini"),
                    }
                )
        state["vault"] = vault_rows
        shadow_root = Path(cache) / "overtone-shadow"
        if shadow_root.is_dir():
            shadow_dir = stage / "logs" / "shadow"
            shadow_dir.mkdir(parents=True, exist_ok=True)
            for work in sorted(shadow_root.glob("wuwa-overtone-shadow-*")):
                row: dict[str, object] = {"work": work.name}
                mods_dir = work / "Mods"
                try:
                    row["staged"] = sorted(
                        item.name for item in mods_dir.iterdir() if item.is_dir()
                    )
                except OSError:
                    row["staged"] = []
                row["tomls"] = [
                    item.relative_to(work).as_posix()
                    for item in sorted(mods_dir.rglob(MOD_TOML))
                ][:20]
                log = work / "localappdata" / "Overtone" / "timbre.log"
                if log.is_file():
                    target = shadow_dir / f"{work.name}-timbre.log"
                    try:
                        shutil.copy2(log, target)
                        index.append(f"{log.stat().st_size:>10} shadow   {log}")
                        row["timbre_log"] = str(target.relative_to(stage))
                        row["timbre_tail"] = _tail(log, 8192)
                    except OSError:
                        pass
                settings = work / "appdata" / "Overtone" / "settings.ini"
                if settings.is_file():
                    target = shadow_dir / f"{work.name}-settings.ini"
                    try:
                        shutil.copy2(settings, target)
                        index.append(f"{settings.stat().st_size:>10} shadow   {settings}")
                    except OSError:
                        pass
                shadow_rows.append(row)
        state["shadow"] = shadow_rows

    _safe_json(stage / "overtone-state.json", state)

    lines = [
        f"library  : {state.get('library')}",
        f"profile  : {state.get('profile')}",
        f"serial   : {profile.get('serial', '?')}  selected: "
        f"{len(profile.get('selected', []) or [])}",
        f"mods     : {len(entries)} (described {state.get('described')})",
        "",
        f"{'相对路径':<52} {'启用':<4} {'描述':<4} {'id':<22} {'object':<12} {'ini':<28} .overtone",
    ]
    for item in entries:
        lines.append(
            f"{str(item['relative'])[:50]:<52} "
            f"{'是' if item['enabled'] else '否':<4} "
            f"{'是' if item['described'] else '否':<4} "
            f"{str(item['id'])[:20]:<22} "
            f"{str(item['object'])[:10]:<12} "
            f"{','.join(item['inis'])[:26]:<28} "
            f"{'有' if item['has_overtone_dir'] else '无'}"
        )
    lines.append("")
    lines.append("profile selected:")
    for selected in profile.get("selected", []) or []:
        lines.append(f"  id={selected.get('id')} was={selected.get('was')}")
    _safe_write(stage / "mods-inventory.txt", "\n".join(lines))

    vault_lines = [f"{'key':<34} {'toml':<4} {'files':>7} {'MiB':>9}  relative"]
    for row in vault_rows:
        vault_lines.append(
            f"{str(row['key']):<34} "
            f"{'是' if row['toml'] else '否':<4} "
            f"{row['files']:>7} "
            f"{row['bytes'] / 1048576:>9.1f}  "
            f"{row.get('relative', '')}"
        )
    _safe_write(stage / "overtone-vault.txt", "\n".join(vault_lines))

    shadow_lines: list[str] = []
    for row in shadow_rows:
        shadow_lines.append(f"== {row['work']}")
        shadow_lines.append(f"   staged: {row.get('staged')}")
        shadow_lines.append(f"   tomls : {row.get('tomls')}")
        tail = row.get("timbre_tail")
        if tail:
            shadow_lines.append("   timbre.log:")
            for line in str(tail).splitlines()[-20:]:
                shadow_lines.append(f"     {line}")
    if shadow_lines:
        _safe_write(stage / "overtone-shadow.txt", "\n".join(shadow_lines))
    return index


# --------------------------------------------------------------------- build
def build_diagnostics(
    app: "Application | None" = None,
    reason: str = "",
    output_dir: Path | None = None,
) -> Path:
    """Collect diagnostics and return the zip path.

    ``app`` may be ``None``; that path is used when ``Application()`` itself
    failed.  On packaging failure the staging directory is kept and named in
    the raised exception instead of being silently deleted.
    """
    startup_log.mark_phase("diagnostics-build", reason=reason)
    out = _output_dir(app, output_dir)
    stamp = _stamp()
    stage = out / f"diagnostics-{stamp}"
    try:
        stage.mkdir(parents=True, exist_ok=True)
    except OSError:
        stage = Path(tempfile.mkdtemp(prefix=f"wuwa-diag-{stamp}-"))

    sources = _log_sources(app)

    _safe_json(stage / "summary.json", _summary(app, reason, stage))
    _safe_write(stage / "system.txt", _system_text())
    _safe_write(stage / "processes.txt", _processes_text())
    _safe_write(stage / "windows.txt", _windows_text())
    _capture_windows(stage)
    _safe_write(stage / "events.txt", _events_text())
    _safe_write(stage / "python.txt", _python_text())
    _safe_write(stage / "probe.txt", _probe_text(app))
    _safe_write(stage / "files.json", _files_json(app))
    _safe_write(stage / "nvidia-sm.txt", _nvidia_sm_text())
    _safe_write(stage / "wwmi.txt", _wwmi_text(app))
    shadow_index = _overtone_snapshot(app, stage)

    try:
        from .diagnostics import recent_log_text

        _safe_write(stage / "recent-log.txt", recent_log_text())
    except Exception:
        pass

    config_dir = stage / "config"
    config_entries: list[tuple[Path, str]] = []
    paths = _attr(app, "paths", None)
    config_path = _attr(paths, "config", None)
    if config_path is not None:
        config_entries.append((Path(config_path), "launcher-config.json"))
    xxmi = _attr(_attr(app, "config", None), "xxmi_exe", "") or ""
    if xxmi:
        config_entries.append(
            (
                Path(xxmi).parent.parent.parent / "XXMI Launcher Config.json",
                "XXMI Launcher Config.json",
            )
        )
    if paths is not None:
        base = _attr(paths, "base", None)
        if base is not None:
            config_entries.append(
                (Path(base) / "overtone-intake.json", "overtone-intake.json")
            )
    appdata = os.environ.get("APPDATA")
    if appdata:
        config_entries.extend(
            [
                (Path(appdata) / "Overtone" / "settings.ini", "Overtone-settings.ini"),
                (Path(appdata) / "Overtone" / "payload.ini", "Overtone-payload.ini"),
                (
                    Path(appdata) / "com.timbre.app" / "games" / "wuwa" / "config.json",
                    "Timbre-wuwa-config.json",
                ),
                (
                    Path(appdata) / "com.timbre.app" / "releases" / "kept.toml",
                    "Overtone-kept.toml",
                ),
            ]
        )
    game_root = _attr(_attr(app, "config", None), "game_root", "") or ""
    if game_root:
        config_entries.extend(
            [
                (
                    Path(game_root) / "Client" / "Config" / "UserEngine.ini",
                    "UserEngine.ini",
                ),
                (
                    Path(game_root)
                    / "Client"
                    / "Saved"
                    / "Config"
                    / "WindowsNoEditor"
                    / "GameUserSettings.ini",
                    "GameUserSettings.ini",
                ),
                (
                    Path(game_root)
                    / "Client"
                    / "Saved"
                    / "Config"
                    / "WindowsNoEditor"
                    / "Engine.ini",
                    "Engine.ini",
                ),
                (
                    Path(game_root) / "launcherDownloadConfig.json",
                    "launcherDownloadConfig.json",
                ),
                (
                    Path(game_root)
                    / "Client"
                    / "Binaries"
                    / "Win64"
                    / "ThirdParty"
                    / "KrPcSdk_Mainland"
                    / "Config.txt",
                    "KrPcSdk-Config.txt",
                ),
            ]
        )
    local_appdata = os.environ.get("LOCALAPPDATA")
    if local_appdata:
        config_entries.append(
            (
                Path(local_appdata) / "JASM" / "ApplicationData_WuWa" / "LocalSettings.json",
                "JASM-settings.json",
            )
        )
    wwmi_dir = _attr(_attr(app, "config", None), "wwmi_dir", "") or ""
    if wwmi_dir:
        mods = Path(wwmi_dir) / "Mods"
        config_entries.append(
            (mods / "overtone.profile.toml", "Overtone-profile.toml")
        )
        config_entries.append(
            (mods / ".overtone" / "library.toml", "Overtone-library.toml")
        )
    for source, name in config_entries:
        try:
            if source.is_file():
                config_dir.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, config_dir / name)
        except OSError:
            continue

    portable = _attr(app, "portable", None)
    manifest_path = _attr(portable, "manifest", None)
    if manifest_path is not None and Path(manifest_path).is_file():
        try:
            shutil.copy2(Path(manifest_path), stage / "payload-manifest.json")
        except OSError:
            pass

    index: list[str] = []
    for source, origin in sources:
        try:
            target = stage / "logs" / origin / source.name
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists():
                target = target.with_name(f"{target.stem}-{abs(hash(str(source))) % 10000}{target.suffix}")
            if source.stat().st_size == 0:
                target.write_text(
                    f"(0 bytes at export)\nsource={source}\n", encoding="utf-8"
                )
            elif is_kuro_game_log(source.name):
                # 原始字节是逐字节混淆的，解出来才是可读的 UE4 日志；解码
                # 逐字节无状态，所以大文件直接读尾部再解，不用整个进内存。
                limit = _tail_limit(source.name)
                size_now = source.stat().st_size
                if limit is not None and size_now > limit:
                    with source.open("rb") as handle:
                        handle.seek(-limit, os.SEEK_END)
                        raw = handle.read()
                    header = (
                        f"----- decoded tail {limit} of {size_now} bytes -----\n"
                    )
                    payload = header.encode("ascii") + decode_kuro_log(raw)
                else:
                    payload = (
                        "----- decoded from the game's obfuscated log -----\n".encode(
                            "ascii"
                        )
                        + decode_kuro_log(source.read_bytes())
                    )
                target.write_bytes(payload)
            else:
                size_now = source.stat().st_size
                limit = _tail_limit(source.name)
                if limit is not None and size_now > limit:
                    with source.open("rb") as handle:
                        handle.seek(-limit, os.SEEK_END)
                        tail = handle.read()
                    target.write_bytes(
                        f"----- tail {limit} of {size_now} bytes -----\n".encode("ascii")
                        + tail
                    )
                else:
                    shutil.copy2(source, target)
            size = source.stat().st_size
            index.append(f"{size:>10} {origin:8} {source}")
        except OSError as exc:
            index.append(f"       ERR {origin:8} {source}: {exc}")
    index.extend(shadow_index)
    _safe_write(
        stage / "logs" / "INDEX.txt",
        "\n".join(index) or "(no log files found)",
    )
    _safe_write(stage / "README.txt", _readme(reason, sources))

    archive = out / f"WuWaDiagnostics-{platform.node()}-{stamp}.zip"
    try:
        with zipfile.ZipFile(
            archive, "w", zipfile.ZIP_DEFLATED, compresslevel=6
        ) as zf:
            for path in sorted(stage.rglob("*")):
                if path.is_file():
                    zf.write(path, path.relative_to(stage).as_posix())
    except BaseException as exc:
        raise RuntimeError(
            f"诊断包打包失败，原始文件保留在 {stage}：{exc}"
        ) from exc

    shutil.rmtree(stage, ignore_errors=True)
    try:
        (out / "last-diagnostics.txt").write_text(
            f"{datetime.now().isoformat(timespec='seconds')} {archive}\n",
            encoding="utf-8",
        )
    except OSError:
        pass
    startup_log.mark_phase("diagnostics-done", archive=str(archive))
    return archive


def emergency_diagnostics(
    reason: str = "",
    app: "Application | None" = None,
    output_dir: Path | None = None,
) -> Path | None:
    """Never-raising wrapper used from crash paths and ``--diagnose``."""
    try:
        return build_diagnostics(app, reason=reason, output_dir=output_dir)
    except BaseException as exc:
        startup_log.log_exception(exc, "生成诊断包失败")
        try:
            return _minimal_zip(reason, output_dir)
        except BaseException as exc2:
            startup_log.log_exception(exc2, "最小诊断包也失败")
            return None


def _minimal_zip(
    reason: str, output_dir: Path | None = None
) -> Path | None:
    out = _output_dir(None, output_dir)
    stamp = _stamp()
    archive = out / f"WuWaDiagnostics-minimal-{stamp}.zip"
    files: list[Path] = []
    for directory in startup_log.candidate_dirs():
        for name in ("startup.log", "startup.log.1", "last-run.json"):
            path = directory / name
            if path.is_file():
                files.append(path)
        try:
            files.extend(sorted(directory.glob("crash-*.txt"))[-5:])
        except OSError:
            continue
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in files:
            zf.write(path, f"logs/{path.parent.name}/{path.name}")
        zf.writestr(
            "README.txt",
            f"最小诊断包 (完整收集失败)\nreason={reason}\n"
            f"session={startup_log.SESSION}\n"
            f"startup_log={startup_log.log_path()}\n",
        )
    return archive
