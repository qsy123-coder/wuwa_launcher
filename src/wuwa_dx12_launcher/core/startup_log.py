"""Early, dependency-free startup logging and crash capture.

This module must be importable before anything else in the launcher.  It only
uses the standard library, never imports the rest of the package, and never
raises: every failure degrades to the next fallback directory.

Why it exists
-------------
The portable build is a windowed Nuitka executable (``--windows-console-mode
=disable``), so ``stderr`` is ``None`` and any exception raised before
``setup_logging`` is completely silent.  On a fresh cloud desktop the usual
failure is an import error (missing ``_tkinter.pyd`` / tcl data / a dependency
DLL) long before the normal log file is opened.
"""

from __future__ import annotations

import atexit
import faulthandler
import json
import os
import platform
import sys
import threading
import traceback
from datetime import datetime
from pathlib import Path

SESSION = datetime.now().strftime("%Y%m%d-%H%M%S")
_STARTED = datetime.now()

_lock = threading.RLock()
_log_path: Path | None = None
_log_file = None
_crash_dir: Path | None = None
_installed = False
_crashed = False
_original_excepthook = sys.excepthook
_original_thread_hook = getattr(threading, "excepthook", None)
_original_unraisable = getattr(sys, "unraisablehook", None)

MAX_LOG_BYTES = 4 * 1024 * 1024


# --------------------------------------------------------------------- paths
def _try_path(raw: str | os.PathLike[str] | None) -> Path | None:
    if not raw:
        return None
    try:
        return Path(raw).resolve()
    except (OSError, ValueError):
        return None


def _portable_roots() -> list[Path]:
    """Directories that could be the shipped portable folder."""
    roots: list[Path] = []
    candidates = [
        _try_path(sys.executable).parent if _try_path(sys.executable) else None,
        _try_path(sys.argv[0]).parent if sys.argv and _try_path(sys.argv[0]) else None,
        _try_path(os.getcwd()),
    ]
    # The package lives at <root>/src/wuwa_dx12_launcher/core/startup_log.py.
    try:
        project = Path(__file__).resolve().parents[3]
        if (project / "src").is_dir():
            candidates.append(project)
    except (OSError, IndexError, ValueError):
        pass
    for root in candidates:
        if root is None or root in roots:
            continue
        if (root / "payload").is_dir() or (root / "src").is_dir():
            roots.append(root)
        elif getattr(sys, "frozen", False):
            roots.append(root)
    return roots


def candidate_dirs() -> list[Path]:
    """All directories diagnostics should look in, in priority order."""
    dirs: list[Path] = []
    env = _try_path(os.environ.get("WUWA_LOG_DIR"))
    if env is not None:
        dirs.append(env)
    for root in _portable_roots():
        dirs.append(root / "data" / "logs")
    appdata = _try_path(os.environ.get("APPDATA"))
    if appdata is not None:
        dirs.append(appdata / "WuWaDX12Launcher" / "logs")
    local = _try_path(os.environ.get("LOCALAPPDATA"))
    if local is not None:
        dirs.append(local / "WuWaDX12Launcher" / "logs")
    temp = _try_path(os.environ.get("TEMP")) or _try_path(os.environ.get("TMP"))
    if temp is not None:
        dirs.append(temp / "WuWaLauncher-logs")
    seen: set[str] = set()
    unique: list[Path] = []
    for directory in dirs:
        key = str(directory).lower()
        if key not in seen:
            seen.add(key)
            unique.append(directory)
    return unique


def _writable(directory: Path) -> bool:
    try:
        directory.mkdir(parents=True, exist_ok=True)
        probe = directory / f".write-test-{os.getpid()}"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return True
    except OSError:
        return False


def _rotate(path: Path) -> None:
    try:
        if path.is_file() and path.stat().st_size > MAX_LOG_BYTES:
            backup = path.with_suffix(path.suffix + ".1")
            try:
                backup.unlink()
            except OSError:
                pass
            path.replace(backup)
    except OSError:
        pass


# ------------------------------------------------------------------ bootstrap
def bootstrap(console_hint: bool = True) -> Path | None:
    """Open ``startup.log`` as early as possible and install crash hooks.

    Returns the log path, or ``None`` when no directory is writable.
    Safe to call more than once; the first successful call wins.
    """
    global _log_path, _log_file, _crash_dir
    with _lock:
        if _log_file is not None:
            return _log_path
        for directory in candidate_dirs():
            if not _writable(directory):
                continue
            path = directory / "startup.log"
            try:
                _rotate(path)
                handle = open(
                    path,
                    "a",
                    encoding="utf-8",
                    errors="backslashreplace",
                    buffering=1,
                )
            except OSError:
                continue
            _log_path = path
            _crash_dir = directory
            _log_file = handle
            try:
                faulthandler.enable(file=handle, all_threads=True)
            except (OSError, ValueError, RuntimeError):
                pass
            _write_header(console_hint)
            install_hooks()
            atexit.register(close)
            return _log_path
    return None


def _write_header(console_hint: bool) -> None:
    lines = [
        "",
        "=" * 78,
        f"session={SESSION} pid={os.getpid()}",
        f"time={_STARTED.isoformat(timespec='seconds')}",
        f"argv={sys.argv!r}",
        f"cwd={_safe_cwd()}",
        f"executable={sys.executable}",
        f"frozen={bool(getattr(sys, 'frozen', False))}",
        f"compiled={hasattr(sys, 'compiled') or bool(getattr(sys, '_nuitka_binary_dir', None))}",
        f"python={sys.version.replace(chr(10), ' ')}",
        f"platform={platform.platform()}",
        f"machine={platform.machine()} arch={platform.architecture()[0]}",
        f"user={os.environ.get('USERNAME', '')} computer={platform.node()}",
        f"console={console_hint} stderr={sys.stderr is not None}",
        "dirs="
        + json.dumps(
            [str(d) for d in candidate_dirs()], ensure_ascii=False
        ),
        "=" * 78,
    ]
    _raw_write("\n".join(lines) + "\n")


def _safe_cwd() -> str:
    try:
        return os.getcwd()
    except OSError:
        return "<unavailable>"


def _raw_write(text: str) -> None:
    with _lock:
        if _log_file is None:
            return
        try:
            _log_file.write(text)
            _log_file.flush()
        except (OSError, ValueError):
            pass


# ------------------------------------------------------------------- logging
def log(message: str, level: str = "INFO") -> None:
    """Append one timestamped line to the startup log (never raises)."""
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
    text = str(message).rstrip()
    _raw_write(f"{stamp} {level:<5} [pid {os.getpid()}] {text}\n")


def log_exception(exc: BaseException, context: str = "") -> None:
    try:
        text = "".join(
            traceback.format_exception(type(exc), exc, exc.__traceback__)
        )
    except Exception:
        text = f"{type(exc).__name__}: {exc}"
    prefix = f"{context}: " if context else ""
    log(prefix + "异常\n" + text, "ERROR")
    _write_crash_file(text)


def _write_crash_file(text: str) -> Path | None:
    global _crash_dir, _crashed
    _crashed = True
    if _crash_dir is None:
        return None
    target = _crash_dir / f"crash-{SESSION}-{os.getpid()}.txt"
    try:
        header = (
            f"time={datetime.now().isoformat(timespec='seconds')}\n"
            f"session={SESSION} pid={os.getpid()}\n"
            f"argv={sys.argv!r}\n"
            f"cwd={_safe_cwd()}\n"
            f"executable={sys.executable}\n"
            f"frozen={bool(getattr(sys, 'frozen', False))}\n"
            f"python={sys.version.replace(chr(10), ' ')}\n"
            f"platform={platform.platform()}\n"
        )
        body = header + "-" * 70 + "\n" + text + "\n"
        target.write_text(body, encoding="utf-8", errors="backslashreplace")
        return target
    except OSError:
        return None


def mark_phase(name: str, **extra: object) -> None:
    """Persist the current startup phase next to the log.

    Survives a hard crash: the file shows the last phase that was reached.
    """
    if _crash_dir is None:
        return
    payload: dict[str, object] = {
        "session": SESSION,
        "pid": os.getpid(),
        "phase": name,
        "updated": datetime.now().isoformat(timespec="seconds"),
        "elapsed_s": round((datetime.now() - _STARTED).total_seconds(), 3),
        "argv": list(sys.argv),
        "cwd": _safe_cwd(),
        "executable": sys.executable,
    }
    payload.update(extra)
    target = _crash_dir / "last-run.json"
    tmp = target.with_suffix(".json.tmp")
    try:
        tmp.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )
        os.replace(tmp, target)
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            pass
    log(f"phase={name}" + (f" {extra}" if extra else ""))


def log_path() -> Path | None:
    return _log_path


def log_dir() -> Path | None:
    return _crash_dir


def get_log_file():
    """Shared text stream used to mirror the normal logger, if open."""
    return _log_file


# ---------------------------------------------------------------- crash hooks
def _show_dialog_enabled() -> bool:
    if os.environ.get("WUWA_NO_MSGBOX") == "1":
        return False
    # A windowed build has no stderr; that is when a modal box is the only
    # way the user can learn where the log went.
    return sys.stderr is None


def show_fatal_box(title: str, text: str) -> None:
    if not _show_dialog_enabled():
        return
    try:
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, text, title, 0x10)
    except Exception:
        pass


def _excepthook(exc_type, exc_value, exc_tb) -> None:
    try:
        text = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
        log("未捕获异常:\n" + text, "FATAL")
        crash = _write_crash_file(text)
        where = log_path()
        if _show_dialog_enabled():
            show_fatal_box(
                "启动器发生错误",
                f"{exc_type.__name__}: {exc_value}\n\n"
                f"日志: {where}\n崩溃记录: {crash}",
            )
        else:
            _original_excepthook(exc_type, exc_value, exc_tb)
    except Exception:
        pass


def _thread_excepthook(args) -> None:
    try:
        exc_type = getattr(args, "exc_type", None) or Exception
        exc_value = getattr(args, "exc_value", None) or Exception("unknown")
        exc_tb = getattr(args, "exc_traceback", None)
        text = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
        thread = getattr(args, "thread", None)
        where = getattr(thread, "name", "?")
        log(f"线程 {where} 未捕获异常:\n" + text, "FATAL")
        _write_crash_file(f"thread={where}\n{text}")
    except Exception:
        pass


def _unraisable_hook(unraisable) -> None:
    try:
        exc_value = getattr(unraisable, "exc_value", None)
        text = "".join(
            traceback.format_exception(
                type(exc_value), exc_value, getattr(exc_value, "__traceback__", None)
            )
        )
        log(f"未处理的对象销毁异常 ({unraisable.object!r}):\n" + text, "ERROR")
        _write_crash_file(text)
    except Exception:
        pass


def install_hooks() -> None:
    global _installed
    with _lock:
        if _installed:
            return
        sys.excepthook = _excepthook
        if _original_thread_hook is not None:
            threading.excepthook = _thread_excepthook
        if _original_unraisable is not None:
            sys.unraisablehook = _unraisable_hook
        _installed = True


def close() -> None:
    global _log_file
    with _lock:
        if _log_file is None:
            return
        try:
            stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            marker = "进程退出（有崩溃记录）" if _crashed else "进程退出"
            _log_file.write(f"{stamp} INFO  [pid {os.getpid()}] {marker}\n")
            _log_file.flush()
        except (OSError, ValueError):
            pass
        try:
            _log_file.close()
        except (OSError, ValueError):
            pass
        _log_file = None


def reset_for_tests() -> None:
    """Close the open log and forget state so a test can bootstrap again."""
    global _log_path, _crash_dir, _installed, _log_file, _crashed
    close()
    with _lock:
        _log_path = None
        _crash_dir = None
        _installed = False
        _log_file = None
        _crashed = False
