"""Keep Timbre's windows off the user's desktop for the whole run.

Timbre has no headless intake: it is a GUI app, and a single ``SW_HIDE`` at
launch does not cover the main window once WebView2 finishes loading, an
update prompt opens, or a helper process creates its own window.  The old
hider ran for six seconds and only on one of the three launch paths, so a
window could appear mid-intake (notably while a running game was being
described) and sit in the taskbar.

:class:`TimbreWindowGuard` installs an out-of-context WinEvent hook for
``EVENT_OBJECT_CREATE`` / ``EVENT_OBJECT_SHOW`` and hides the window in the
callback — before it can paint or reach the taskbar — and also sweeps the
process's top-level windows about twenty times a second as a backstop.  It
covers the root process, its children, and anything running the same exe
(a self-relaunched helper), and stops when the process is gone.
"""

from __future__ import annotations

import ctypes
import os
import threading
import time
from ctypes import wintypes
from pathlib import Path

SW_HIDE = 0
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_HIDEWINDOW = 0x0080

EVENT_OBJECT_CREATE = 0x8000
EVENT_OBJECT_SHOW = 0x8002
WINEVENT_OUTOFCONTEXT = 0x0000
PM_REMOVE = 0x0001

WINEVENTPROC = ctypes.WINFUNCTYPE(
    None,
    wintypes.HANDLE,
    wintypes.DWORD,
    wintypes.HWND,
    wintypes.LONG,
    wintypes.LONG,
    wintypes.DWORD,
    wintypes.DWORD,
)
ENUM_PROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def isolated_webview_folder(
    localappdata: str | os.PathLike[str] | None = None,
    name: str = "timbre-webview",
) -> Path:
    r"""Private WebView2 user-data folder for the launcher's bundled Timbre.

    The bundled hidden backend and an installed official Timbre otherwise
    share ``%LOCALAPPDATA%\com.timbre.app\EBWebView``.  WebView2 allows
    one browser process per user-data folder, so the second timbre.exe
    panics with 0x8007139F before it can show a window.  Setting
    ``WEBVIEW2_USER_DATA_FOLDER`` for our own process lets both run.
    """
    raw = str(localappdata or os.environ.get("LOCALAPPDATA") or "").strip()
    base = Path(raw) if raw else Path.home() / "AppData" / "Local"
    target = base / "WuWaLauncher" / name
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return target


def hidden_exstyle(style: int) -> int:
    """The style a Timbre window keeps while hidden from taskbar and Alt-Tab."""
    return (style | WS_EX_TOOLWINDOW) & ~WS_EX_APPWINDOW


def _same_exe_pids(exe_path: str) -> set[int]:
    """Processes running the same timbre.exe (e.g. a self-relaunched helper)."""
    pids: set[int] = set()
    if not exe_path:
        return pids
    try:
        import psutil
    except Exception:
        return pids
    try:
        for proc in psutil.process_iter(["pid", "exe"]):
            try:
                path = str(proc.info.get("exe") or "")
            except (psutil.Error, OSError):
                continue
            if path and path.lower() == exe_path.lower():
                pids.add(int(proc.info["pid"]))
    except (psutil.Error, OSError):
        pass
    return pids


def _all_timbre_pids() -> set[int]:
    """Every process named ``timbre.exe`` (including an installed manager)."""
    pids: set[int] = set()
    try:
        import psutil
    except Exception:
        return pids
    try:
        for proc in psutil.process_iter(["pid", "name"]):
            try:
                name = str(proc.info.get("name") or "").lower()
            except (psutil.Error, OSError):
                continue
            if name == "timbre.exe":
                pids.add(int(proc.info["pid"]))
    except (psutil.Error, OSError):
        pass
    return pids


_K32_API = None


def _k32_api():
    global _K32_API
    if _K32_API is None:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        open_process = k32.OpenProcess
        open_process.restype = wintypes.HANDLE
        open_process.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        query_name = k32.QueryFullProcessImageNameW
        query_name.restype = wintypes.BOOL
        query_name.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.LPWSTR,
            ctypes.POINTER(wintypes.DWORD),
        ]
        close_handle = k32.CloseHandle
        close_handle.restype = wintypes.BOOL
        close_handle.argtypes = [wintypes.HANDLE]
        _K32_API = (open_process, query_name, close_handle)
    return _K32_API


def process_name(pid: int) -> str | None:
    """Process image name, or ``None`` while it cannot be queried yet."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return None
    if pid <= 0:
        return None
    try:
        open_process, query_name, close_handle = _k32_api()
        handle = open_process(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
        if handle:
            try:
                buffer = ctypes.create_unicode_buffer(1024)
                size = wintypes.DWORD(len(buffer))
                if query_name(handle, 0, buffer, ctypes.byref(size)):
                    return buffer.value.replace("/", "\\").rsplit("\\", 1)[-1].lower()
            finally:
                close_handle(handle)
    except Exception:
        pass
    try:
        import psutil

        return str(psutil.Process(pid).name()).lower()
    except Exception:
        return None


def pid_is_timbre(pid: int) -> bool:
    return process_name(pid) == "timbre.exe"


def target_pids(
    root_pid: int,
    exe_path: str = "",
    *,
    include_same_exe: bool = True,
    any_timbre: bool = False,
) -> set[int]:
    """The root process, its descendants, and anything running the same exe."""
    pids: set[int] = set()
    if any_timbre:
        pids |= _all_timbre_pids()
    if int(root_pid) <= 0:
        # pid 0 is the System Idle Process on Windows; it has no windows and
        # psutil reports every idle thread as a "child".
        return pids
    try:
        import psutil

        root = psutil.Process(int(root_pid))
        if not exe_path:
            try:
                exe_path = root.exe()
            except (psutil.Error, OSError):
                exe_path = ""
        pids.add(int(root_pid))
        for child in root.children(recursive=True):
            pids.add(int(child.pid))
    except Exception:
        if int(root_pid) > 0:
            pids.add(int(root_pid))
    if include_same_exe:
        pids |= _same_exe_pids(exe_path)
    return pids


class _Hider:
    """One set of user32 calls shared by the hook and the sweep."""

    def __init__(self) -> None:
        self.user32 = ctypes.windll.user32
        self.get_style = getattr(
            self.user32, "GetWindowLongPtrW", self.user32.GetWindowLongW
        )
        self.set_style = getattr(
            self.user32, "SetWindowLongPtrW", self.user32.SetWindowLongW
        )

    def hide(self, hwnd) -> None:
        try:
            style = self.get_style(hwnd, GWL_EXSTYLE)
            self.set_style(hwnd, GWL_EXSTYLE, hidden_exstyle(int(style)))
        except Exception:
            pass
        try:
            self.user32.ShowWindow(hwnd, SW_HIDE)
        except Exception:
            pass
        try:
            self.user32.SetWindowPos(
                hwnd,
                0,
                0,
                0,
                0,
                0,
                SWP_NOSIZE
                | SWP_NOMOVE
                | SWP_NOZORDER
                | SWP_NOACTIVATE
                | SWP_HIDEWINDOW,
            )
        except Exception:
            pass

    def hide_timbre_windows_fast(
        self,
        cache: dict[int, tuple[bool, float]],
        exclude_pids: set[int] | None = None,
    ) -> None:
        """Hide visible windows of any timbre.exe process (2 ms update sweep)."""
        user32 = self.user32

        def callback(hwnd, _lparam):
            try:
                if not user32.IsWindowVisible(hwnd):
                    return True
                pid = wintypes.DWORD()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                pid_value = int(pid.value)
                if exclude_pids and pid_value in exclude_pids:
                    return True
                now = time.monotonic()
                entry = cache.get(pid_value)
                if entry is not None and entry[1] > now:
                    is_timbre = entry[0]
                else:
                    name = process_name(pid_value)
                    if name is None:
                        return True
                    is_timbre = name == "timbre.exe"
                    if len(cache) > 1024:
                        cache.clear()
                    cache[pid_value] = (is_timbre, now + 0.5)
                if is_timbre:
                    self.hide(hwnd)
            except Exception:
                pass
            return True

        try:
            user32.EnumWindows(ENUM_PROC(callback), 0)
        except Exception:
            pass

    def hide_all(self, pids: set[int]) -> None:
        if not pids:
            return
        user32 = self.user32

        def callback(hwnd, _lparam):
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value in pids:
                self.hide(hwnd)
            return True

        try:
            user32.EnumWindows(ENUM_PROC(callback), 0)
        except Exception:
            pass


class TimbreWindowGuard:
    """Hide every window Timbre (or a child of it) creates until it exits."""

    _SWEEP_INTERVAL = 0.004
    _PID_REFRESH = 1.0

    def __init__(
        self,
        root_pid: int,
        *,
        max_seconds: float = 900.0,
        include_same_exe: bool = True,
        any_timbre: bool = False,
        exclude_pids: set[int] | None = None,
    ) -> None:
        self.root_pid = int(root_pid)
        self.max_seconds = max_seconds
        self.include_same_exe = include_same_exe
        self.any_timbre = bool(any_timbre)
        self.exclude_pids = {int(pid) for pid in (exclude_pids or ())}
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @classmethod
    def all_timbre(
        cls,
        *,
        max_seconds: float = 900.0,
        exclude_pids: set[int] | None = None,
    ) -> "TimbreWindowGuard":
        """Hide every window of every timbre.exe, including an updater-launched one."""
        return cls(
            0,
            max_seconds=max_seconds,
            any_timbre=True,
            exclude_pids=exclude_pids,
        )

    # ------------------------------------------------------------------ api
    def start(self) -> "TimbreWindowGuard":
        if (self.root_pid <= 0 and not self.any_timbre) or self._thread is not None:
            return self
        # One synchronous pass before the thread exists so a window that is
        # already up (a fast splash) does not survive the hand-off.
        try:
            _Hider().hide_all(self._pids())
        except Exception:
            pass
        self._thread = threading.Thread(
            target=self._loop, name="timbre-window-guard", daemon=True
        )
        self._thread.start()
        return self

    def stop(self, wait: float = 1.0) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=wait)

    # --------------------------------------------------------------- helpers
    def _pids(self) -> set[int]:
        return target_pids(
            self.root_pid,
            include_same_exe=self.include_same_exe,
            any_timbre=self.any_timbre,
        )

    # --------------------------------------------------------------- thread
    def _loop(self) -> None:
        try:
            hider = _Hider()
            user32 = hider.user32
        except Exception:
            return
        pids: set[int] = set()
        refreshed_at = 0.0
        deadline = time.monotonic() + max(1.0, float(self.max_seconds))
        stop = self._stop

        def on_event(_hook, _event, hwnd, _id, _child, _thread, _time):
            if not hwnd:
                return
            try:
                pid = wintypes.DWORD()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                pid_value = int(pid.value)
                if pid_value in self.exclude_pids:
                    return
                if pid_value in pids or (
                    self.any_timbre and pid_is_timbre(pid_value)
                ):
                    hider.hide(hwnd)
            except Exception:
                pass

        callback = WINEVENTPROC(on_event)
        try:
            user32.SetWinEventHook.restype = ctypes.c_void_p
            user32.UnhookWinEvent.argtypes = [ctypes.c_void_p]
        except Exception:
            pass
        hooks = []
        for event in (EVENT_OBJECT_CREATE, EVENT_OBJECT_SHOW):
            try:
                hook = user32.SetWinEventHook(
                    event,
                    event,
                    None,
                    callback,
                    0,
                    0,
                    WINEVENT_OUTOFCONTEXT,
                )
                if hook:
                    hooks.append(hook)
            except Exception:
                pass

        msg = wintypes.MSG()
        any_cache: dict[int, tuple[bool, float]] = {}
        try:
            while not stop.is_set() and time.monotonic() < deadline:
                # Dispatch the WinEvent callbacks queued on this thread.
                while user32.PeekMessageW(
                    ctypes.byref(msg), None, 0, 0, PM_REMOVE
                ):
                    user32.TranslateMessage(ctypes.byref(msg))
                    user32.DispatchMessageW(ctypes.byref(msg))
                if self.any_timbre:
                    hider.hide_timbre_windows_fast(
                        any_cache, self.exclude_pids
                    )
                    try:
                        user32.MsgWaitForMultipleObjects(
                            0, None, False, 1, 0x1FFF
                        )
                    except Exception:
                        stop.wait(0.001)
                    continue
                now = time.monotonic()
                if now - refreshed_at >= self._PID_REFRESH or not pids:
                    refreshed_at = now
                    pids = self._pids()
                    if not pids:
                        break
                if pids:
                    hider.hide_all(pids)
                # Sleep until a hook message arrives (a window was created or
                # shown) or the sweep interval passes, so the event callback
                # runs within a millisecond instead of after a full sleep.
                try:
                    user32.MsgWaitForMultipleObjects(
                        0, None, False, int(self._SWEEP_INTERVAL * 1000), 0x1FFF
                    )
                except Exception:
                    stop.wait(self._SWEEP_INTERVAL)
        finally:
            for hook in hooks:
                try:
                    user32.UnhookWinEvent(hook)
                except Exception:
                    pass


def hide_timbre_windows(root_pid: int, *, max_seconds: float = 900.0) -> TimbreWindowGuard:
    """Start a guard for one launched Timbre and return it."""
    return TimbreWindowGuard(root_pid, max_seconds=max_seconds).start()
