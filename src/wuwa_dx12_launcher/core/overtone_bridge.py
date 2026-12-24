"""Background bridge: JASM's mod folder edits -> Overtone's live profile.

Overtone draws only the ids listed in ``overtone.profile.toml`` and re-reads
that file (and the library tree) whenever it changes, so a running game needs
no key press: write the profile and the Home panel follows.  This module keeps
that write happening after the launcher window is gone.

It runs as a detached ``--overtone-bridge`` child launched by
``OvertoneLauncher.launch``:

* every ~0.4 s it snapshots the Mod roots (folder name, ``overtone.mod.toml``,
  directory mtimes);
* a settled change rewrites ``[drawn] selected`` from the ``DISABLED_``
  prefixes (JASM's toggle/delete), which Overtone hot-reloads;
* a settled *new* Mod without a description is described by the patched
  Timbre runner in :mod:`timbre_guard` against a hardlinked shadow library,
  then the generated ``overtone.mod.toml``/``.overtone`` is copied back.

It exits when the game exits, or after a long idle period.
"""

from __future__ import annotations

import ctypes
import hashlib
import os
import subprocess
import sys
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass, field
from pathlib import Path

import psutil

from . import startup_log
from .overtone_import import (
    find_timbre,
    mark_intake_result,
    mod_fingerprint,
    undescribed_mods,
)
from .overtone_mods import (
    MOD_TOML,
    OvertoneModLibrary,
    description_is_current,
    iter_mod_roots,
    recover_quarantined_descriptions,
    set_official_mode,
)
from .timbre_guard import TimbreGuardRunner

_GAME_PROCESSES = ("client-win64-shipping.exe", "wuthering waves.exe")
_LOCK = threading.Lock()
_LOG_NAME = "overtone-bridge.log"


@dataclass
class BridgeOptions:
    library: Path
    game_pid: int = 0
    game_root: str = ""
    state_path: Path | None = None
    cache_root: Path | None = None
    timbre_dir: Path | None = None
    timbre_exe: Path | None = None
    interval_ms: int = 400
    intake_timeout: float = 180.0
    idle_hours: float = 12.0
    shadow_intake: bool = True
    official: bool = False

    def interval(self) -> float:
        return max(0.2, min(2.0, self.interval_ms / 1000.0))


@dataclass
class ChangeReport:
    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)
    described: list[str] = field(default_factory=list)
    queued: list[str] = field(default_factory=list)
    intake_error: str = ""
    profile_written: bool = False
    serial_before: int = 0
    serial_after: int = 0
    drops: int | None = None
    written_format: int | None = None
    runtime_reload: str = ""
    elapsed_ms: int = 0

    def summary(self) -> str:
        parts = []
        if self.added:
            parts.append(f"+{len(self.added)}")
        if self.removed:
            parts.append(f"-{len(self.removed)}")
        if self.changed:
            parts.append(f"~{len(self.changed)}")
        text = " ".join(parts) or "无变化"
        if self.described:
            text += f"，导入 {len(self.described)} 个"
        if self.queued:
            text += f"，排队导入 {len(self.queued)} 个"
        if self.drops is not None:
            text += f"，drops={self.drops}"
        if self.written_format is not None:
            text += f"，描述格式={self.written_format}"
        if self.intake_error:
            text += f"，导入失败：{self.intake_error}"
        if self.profile_written:
            text += f"，profile {self.serial_before}->{self.serial_after}"
        if self.runtime_reload:
            text += f"，运行时={self.runtime_reload}"
        return f"热更新 {text}（{self.elapsed_ms} ms）"

    def to_dict(self) -> dict[str, object]:
        return {
            "added": self.added,
            "removed": self.removed,
            "changed": self.changed,
            "described": self.described,
            "intake_error": self.intake_error,
            "profile_written": self.profile_written,
            "serial_before": self.serial_before,
            "serial_after": self.serial_after,
            "drops": self.drops,
            "written_format": self.written_format,
            "runtime_reload": self.runtime_reload,
            "elapsed_ms": self.elapsed_ms,
        }


# --------------------------------------------------------------------------- log
def _log(message: str, level: str = "INFO") -> None:
    try:
        startup_log.log(f"overtone-bridge: {message}", level)
    except Exception:
        pass
    try:
        directory = startup_log.log_dir()
        if directory is None:
            return
        target = Path(directory) / _LOG_NAME
        with _LOCK:
            with target.open("a", encoding="utf-8", errors="replace") as handle:
                handle.write(
                    f"{time.strftime('%Y-%m-%d %H:%M:%S')} {level:<7} {message}\n"
                )
    except OSError:
        pass


# --------------------------------------------------------------------------- snapshot
# (path lower, path, folder name, has a description this build reads,
#  dir mtime, meta mtime)
SnapshotItem = tuple[str, str, str, bool, int, int]


def snapshot(library: OvertoneModLibrary) -> dict[str, SnapshotItem] | None:
    try:
        if not library.root.is_dir():
            return None
        roots = iter_mod_roots(library.root)
    except OSError:
        return None
    items: dict[str, SnapshotItem] = {}
    for path in roots:
        try:
            mtime = path.stat().st_mtime_ns
        except OSError:
            mtime = 0
        meta = path / ".overtone"
        try:
            meta_mtime = meta.stat().st_mtime_ns if meta.is_dir() else 0
        except OSError:
            meta_mtime = 0
        key = str(path).lower()
        items[key] = (
            key,
            str(path),
            path.name,
            # "has a description the deployed runtime can read", not merely a
            # file: an old format (43/63/66/82) is refused by the
            # pinned host and must go through Timbre again.
            description_is_current(path),
            mtime,
            meta_mtime,
        )
    return items


def diff(
    previous: dict[str, SnapshotItem] | None, current: dict[str, SnapshotItem]
) -> tuple[list[str], list[str], list[str]]:
    if previous is None:
        return [item[2] for item in current.values()], [], []
    added = [current[key][2] for key in current.keys() - previous.keys()]
    removed = [previous[key][2] for key in previous.keys() - current.keys()]
    changed = [
        current[key][2]
        for key in current.keys() & previous.keys()
        if current[key] != previous[key]
    ]
    return sorted(added), sorted(removed), sorted(changed)


# --------------------------------------------------------------------------- vault
def vault_pass(cache_root: Path, library: OvertoneModLibrary) -> int:
    """Save descriptions and restore the ones JASM wiped while re-extracting."""
    from .overtone_vault import prune_vault, restore_description, save_description

    restored = 0
    try:
        roots = iter_mod_roots(library.root)
    except OSError:
        return 0
    relatives: list[str] = []
    for path in roots:
        try:
            relative = path.relative_to(library.root).as_posix()
        except ValueError:
            continue
        relatives.append(relative)
        try:
            # Keep whatever description is on disk: JASM can wipe it while
            # re-extracting, and a restored old-format copy is still better than none
            # (the intake then rewrites or quarantines it).
            if (path / MOD_TOML).is_file():
                save_description(cache_root, path, relative)
            elif not (path / MOD_TOML).is_file() and restore_description(
                cache_root, path, relative
            ):
                restored += 1
                _log(f"描述仓库恢复 {relative}")
        except OSError as exc:
            _log(f"描述仓库处理 {relative} 失败: {exc}", "WARNING")
    if relatives:
        try:
            prune_vault(cache_root, relatives)
        except OSError:
            pass
    return restored


# --------------------------------------------------------------------------- intake
def _stage_root(library: OvertoneModLibrary) -> Path:
    """Staging on the library's volume keeps shadow staging as hardlinks."""
    try:
        return library.root.parent / ".wuwa-overtone-stage"
    except OSError:
        return Path(os.environ.get("TEMP", ".")) / "wuwa-overtone-stage"


def _pending_from_snapshot(
    library: OvertoneModLibrary,
    current: dict[str, SnapshotItem],
    previous: dict[str, SnapshotItem] | None,
    state_path: Path | None,
) -> list[Path]:
    from .overtone_import import load_intake_state

    tried = load_intake_state(state_path)
    pending: list[Path] = []
    for key, item in current.items():
        if item[3]:
            continue
        # Describe a JASM-disabled Mod too.  It stays out of the profile, so
        # Overtone does not draw it, but it reaches the library (Home) and
        # enabling it later is instant instead of needing another Timbre run.
        if previous is not None and previous.get(key) == item:
            continue
        path = Path(item[1])
        # The vault pass above may have just restored the description; the
        # snapshot was taken before it ran, so trust the filesystem.  A
        # description an older release quarantined as ``*.newer-*.bak`` may be
        # readable under this build again (e.g. 92 -> 97): put it back first so
        # Timbre treats an ini-less native Mod as a drop.
        if not description_is_current(path) and recover_quarantined_descriptions(path):
            _log(f"已恢复旧版移开的描述 {item[2]}")
        # A description from another Timbre generation (e.g. 43, 63, 66, 82) is unreadable
        # for this runtime and counts as missing: Timbre must rewrite it.
        if description_is_current(path):
            continue
        try:
            relative = path.relative_to(library.root).as_posix()
        except ValueError:
            continue
        if tried.get(relative) == mod_fingerprint(path):
            continue
        pending.append(path)
    return pending


def describe_new_mods(
    library: OvertoneModLibrary,
    mods: list[Path],
    options: BridgeOptions,
    game_root: str,
    runner: TimbreGuardRunner | None = None,
) -> tuple[list[str], str, object | None]:
    """Run Timbre in a shadow library; returns (described, error, report)."""
    if not mods:
        return [], "", None
    exe = find_timbre(
        str(options.timbre_exe) if options.timbre_exe else None,
        str(options.timbre_dir) if options.timbre_dir else None,
    )
    if exe is None:
        return [], "找不到 timbre.exe（payload\\timbre 或设置里的路径）", None
    appdata = Path(os.environ.get("APPDATA", "")) / "Overtone"
    try:
        from .overtone_shadow import shadow_intake

        def _attempt():
            return shadow_intake(
                None,
                mods,
                exe,
                _stage_root(library),
                Path(game_root) if game_root else library.root,
                overtone_appdata=appdata if appdata.is_dir() else None,
                timeout=options.intake_timeout,
                runner=runner,
            )

        report = _attempt()
        # Hiding the game window is the old WebView2-occlusion workaround and
        # it makes the taskbar icon disappear for the length of the import.
        # The medium-integrity worker no longer needs it, so only fall back to
        # it when the first attempt really failed to describe anything (a
        # structural "0 drops" or a busy Timbre is not helped by hiding).
        if (
            runner is not None
            and getattr(runner, "game_pid", 0)
            and not getattr(runner, "hide_game", True)
            and not report.described
            and report.drops != 0
            and not getattr(report, "written_format", None)
            and getattr(report, "retryable", True)
            and "Timbre 正在运行" not in report.error
        ):
            _log("首次热导入没有描述出 Mod，隐藏游戏窗口重试一次")
            runner.hide_game = True
            report = _attempt()
    except Exception as exc:  # a failed import must never stop the bridge
        return [], f"{type(exc).__name__}: {exc}", None
    if report.error:
        _log(f"影子导入失败: {report.error}", "WARNING")
    return report.described, report.error, report


class IntakeWorker:
    """Describe new Mods off the watch loop so toggles stay responsive."""

    def __init__(
        self,
        library: OvertoneModLibrary,
        options: BridgeOptions,
        state_path: Path | None,
        game_root: str,
    ) -> None:
        self.library = library
        self.options = options
        self.state_path = state_path
        self.game_root = game_root
        self._lock = threading.Lock()
        self._batch: list[Path] = []
        self._queued: set[str] = set()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._runner: TimbreGuardRunner | None = None
        self._dirty = False
        self._outcome: tuple[int | None, int | None, str, list[str]] | None = None

    def submit(self, paths: list[Path]) -> None:
        with self._lock:
            for path in paths:
                key = str(path).lower()
                if key in self._queued:
                    continue
                self._queued.add(key)
                self._batch.append(path)
            if not self._batch:
                return
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(
                    target=self._run, name="overtone-intake", daemon=True
                )
                self._thread.start()

    def consume_dirty(self) -> bool:
        with self._lock:
            dirty, self._dirty = self._dirty, False
            return dirty

    def consume_outcome(
        self,
    ) -> tuple[int | None, int | None, str, list[str]] | None:
        """The last finished attempt's (drops, format, error, described)."""
        with self._lock:
            outcome, self._outcome = self._outcome, None
            return outcome

    def stop(self) -> None:
        self._stop.set()
        runner = self._runner
        if runner is not None:
            try:
                runner.cancel()
            except Exception:
                pass
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=3.0)

    def _run(self) -> None:
        while not self._stop.is_set():
            with self._lock:
                batch, self._batch = self._batch, []
            if not batch:
                return
            _log("后台导入开始: " + ", ".join(path.name for path in batch[:8]))
            exe = find_timbre(
                str(self.options.timbre_exe) if self.options.timbre_exe else None,
                str(self.options.timbre_dir) if self.options.timbre_dir else None,
            )
            if exe is None:
                _log("后台导入跳过：找不到 timbre.exe", "WARNING")
                continue
            runner = TimbreGuardRunner(
                exe, game_pid=self.options.game_pid, hide_game=False
            )
            self._runner = runner
            intake = None
            try:
                described, error, intake = describe_new_mods(
                    self.library,
                    batch,
                    self.options,
                    self.game_root,
                    runner=runner,
                )
            except Exception as exc:
                described, error = [], f"{type(exc).__name__}: {exc}"
            finally:
                self._runner = None
            if error:
                # A transient failure (network, patch miss) must not be
                # remembered as "Timbre cannot describe this Mod".
                _log(f"后台导入失败: {error}", "WARNING")
            else:
                try:
                    # Only the queued batch went through Timbre.  Another
                    # undescribed Mod (one that appeared after the snapshot,
                    # a helper folder that is not a batch entry) was never
                    # attempted and must stay pending for the next import.
                    mark_intake_result(
                        self.library.root,
                        self.state_path,
                        undescribed_mods(self.library.root),
                        attempted=batch,
                    )
                except Exception as exc:
                    _log(f"记录导入状态失败: {exc}", "WARNING")
                _log(
                    "后台导入完成: "
                    + (", ".join(Path(path).name for path in described[:8]) or "无新增描述")
                )
            with self._lock:
                for path in batch:
                    self._queued.discard(str(path).lower())
                self._outcome = (
                    getattr(intake, "drops", None),
                    getattr(intake, "written_format", None),
                    error,
                    list(described),
                )
                self._dirty = True


# --------------------------------------------------------------------------- lifecycle
def bridge_mutex_name(library: Path) -> str:
    # Local\, not Global\: a standard user may not create a Global object, and
    # the bridge and the game share one session anyway.
    digest = hashlib.sha256(str(library).lower().encode("utf-8")).hexdigest()[:16]
    return f"Local\\WuWaOvertoneBridge.{digest}"


def bridge_is_running(library: Path) -> bool:
    from .win32 import SingleInstance

    instance = SingleInstance(bridge_mutex_name(library))
    running = instance.already_running
    instance.close()
    return running


class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", ctypes.c_wchar * 260),
    ]


def _toolhelp_processes() -> dict[int, str]:
    """pid -> executable name without opening the target.

    The bridge may run unelevated while the game runs elevated; opening the
    game to read its name then fails with access denied, but Toolhelp's
    process snapshot carries the name without any handle to the process.
    """
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    k32.Process32FirstW.argtypes = [
        wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)
    ]
    k32.Process32NextW.argtypes = [
        wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)
    ]
    snapshot = k32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
    if snapshot == wintypes.HANDLE(-1).value:
        return {}
    entry = _PROCESSENTRY32W()
    entry.dwSize = ctypes.sizeof(entry)
    found: dict[int, str] = {}
    try:
        ok = k32.Process32FirstW(snapshot, ctypes.byref(entry))
        while ok:
            found[int(entry.th32ProcessID)] = entry.szExeFile
            ok = k32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        k32.CloseHandle(snapshot)
    return found


def _find_game_pid() -> int:
    """The running client's pid, or 0.  Prefers the client over the wrapper."""
    processes = _toolhelp_processes()
    by_name: dict[str, int] = {}
    for pid, name in processes.items():
        by_name.setdefault(name.lower(), pid)
    client = by_name.get(_GAME_PROCESSES[0])
    if client:
        return client
    wrapper = by_name.get(_GAME_PROCESSES[1])
    if wrapper:
        return wrapper
    # Fallback for exotic cases where Toolhelp is filtered.
    try:
        for process in psutil.process_iter(["name", "pid"]):
            try:
                if (process.info.get("name") or "").lower() in _GAME_PROCESSES:
                    return int(process.info.get("pid") or 0)
            except (psutil.Error, OSError, TypeError, ValueError):
                continue
    except (psutil.Error, OSError):
        pass
    return 0


def _game_running(game_pid: int) -> bool:
    if game_pid:
        try:
            if game_pid in _toolhelp_processes():
                return True
        except OSError:
            pass
        try:
            return bool(psutil.pid_exists(game_pid))
        except (psutil.Error, OSError):
            return False
    return bool(_find_game_pid())


def _wait_stable(
    library: OvertoneModLibrary,
    current: dict[str, SnapshotItem],
    interval: float,
    settle: float = 0.8,
    timeout: float = 5.0,
) -> dict[str, SnapshotItem]:
    """Wait until the tree has not moved for *settle* seconds.

    JASM extracts an archive before it appears as a Mod root, but a slow copy
    can still be running when the first snapshot lands; describing a half
    copied Mod would vault a wrong description.  Toggles are two renames in
    quick succession and settle into one profile write here too.
    """
    deadline = time.monotonic() + timeout
    last = current
    stable_since = time.monotonic()
    settle = max(0.2, float(settle))
    while time.monotonic() < deadline:
        time.sleep(interval)
        latest = snapshot(library)
        now = time.monotonic()
        if latest is None:
            return last
        if latest == last:
            if now - stable_since >= settle:
                return latest
            continue
        last = latest
        stable_since = now
    return last


def run_bridge(options: BridgeOptions) -> int:
    from .win32 import SingleInstance

    set_official_mode(options.official)
    library = OvertoneModLibrary(options.library)
    _log(
        f"启动 library={library.root} pid={options.game_pid} "
        f"interval={options.interval():.2f}s"
    )
    mutex = bridge_mutex_name(library.root)
    instance = SingleInstance(mutex)
    if instance.already_running:
        # A crashed game's bridge needs a moment to notice the exit; give it
        # one rather than leaving the fresh session without a bridge.
        instance.close()
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            time.sleep(0.5)
            instance = SingleInstance(mutex)
            if not instance.already_running:
                break
            instance.close()
        else:
            _log("同一库已有桥接进程，退出")
            return 0

    interval = options.interval()
    state_path = options.state_path
    if state_path is None:
        state_path = _stage_root(library) / "overtone-intake.json"
    vault_root = options.cache_root or (_stage_root(library) / "vault")
    try:
        vault_root.mkdir(parents=True, exist_ok=True)
    except OSError:
        vault_root = Path(os.environ.get("TEMP", ".")) / "wuwa-overtone-vault"

    # A bridge started with the launcher (not with the game) waits for the
    # game to appear.  Latch the pid once found so the watch loop is cheap and
    # a game started by any route is covered.
    game_pid = int(options.game_pid or 0)
    wait_deadline = time.monotonic() + max(3600.0, options.idle_hours * 3600.0)
    while True:
        if game_pid and _game_running(game_pid):
            break
        found = _find_game_pid()
        if found:
            game_pid = found
            break
        if time.monotonic() >= wait_deadline:
            _log("长时间没有检测到游戏进程，桥接退出", "WARNING")
            instance.close()
            return 0
        time.sleep(2.0)
    # The intake worker minimizes this process's window and runs Frida
    # against Timbre, so it needs the pid that was actually latched.
    options.game_pid = game_pid
    _log(f"游戏进程已在运行 pid={game_pid}")

    # Treat the first snapshot as a change: Mods already installed when the
    # bridge starts still need their profile sync (and a description if the
    # launch-time intake could not finish).
    previous = None
    last_activity = time.monotonic()
    idle_seconds = max(900.0, options.idle_hours * 3600.0)
    ticks = 0
    worker = (
        IntakeWorker(library, options, state_path, options.game_root)
        if options.shadow_intake
        else None
    )
    try:
        while True:
            if not _game_running(game_pid):
                _log("游戏已退出，做最后一次同步")
                _process(
                    library,
                    snapshot(library),
                    previous,
                    options,
                    state_path,
                    vault_root,
                    options.game_root,
                    allow_intake=False,
                )
                return 0
            time.sleep(interval)
            ticks += 1
            current = snapshot(library)
            dirty = bool(worker and worker.consume_dirty())
            if current is None:
                continue
            if previous is not None and current == previous and not dirty:
                if ticks % 10 == 1:
                    try:
                        vault_pass(vault_root, library)
                    except Exception as exc:
                        _log(f"描述仓库检查失败: {exc}", "WARNING")
                if time.monotonic() - last_activity > idle_seconds:
                    _log("长时间无变更，桥接退出")
                    return 0
                continue
            stable = _wait_stable(library, current, interval)
            if stable == previous and not dirty:
                continue
            _process(
                library,
                stable,
                previous,
                options,
                state_path,
                vault_root,
                options.game_root,
                worker=worker,
                verify_reload=True,
            )
            # Do NOT absorb the post-process snapshot here: the user may have
            # renamed another Mod while this change was being written, and
            # swallowing that state would delay it until some later event.
            # Intake writes cost one extra idempotent tick instead.
            previous = stable
            last_activity = time.monotonic()
    finally:
        if worker is not None:
            worker.stop()
        instance.close()
        _log("桥接结束")


def _overtone_log_size() -> int:
    """Where the runtime log ends now, or -1 when it is not there."""
    try:
        from .overtone_mode import overtone_log_path

        path = overtone_log_path()
        if path is None or not path.is_file():
            return -1
        return path.stat().st_size
    except OSError:
        return -1


def _wait_for_load(offset: int, serial: int, timeout: float = 1.2) -> bool:
    """Wait for the host to log ``event=load serial=N`` after *offset*."""
    if offset < 0:
        return False
    try:
        from .overtone_mode import overtone_log_path, read_new_log
    except ImportError:
        return False
    path = overtone_log_path()
    if path is None:
        return False
    needle = f"event=load serial={serial}"
    deadline = time.monotonic() + timeout
    while True:
        text, _ = read_new_log(path, offset)
        if needle in text:
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.1)


def _verify_reload(
    library: OvertoneModLibrary, serial: int, offset: int, timeout: float = 1.2
) -> str:
    """Confirm the running host actually read the profile we just wrote.

    ``overtone.log`` is the only observable: the host logs ``event=load
    serial=N`` when it swaps the library in.  A missing line means the write
    did not reach the host (coalesced with its own save, profile lock, ...);
    one extra serial is enough to ask again.
    """
    if offset < 0:
        return "unavailable"
    if _wait_for_load(offset, serial, timeout):
        return "seen"
    touched = library.touch_serial()
    if touched is not None:
        _log(
            f"运行时 {timeout:.1f}s 内没读到 serial={serial}，"
            f"重写 profile serial={touched[1]}"
        )
        if _wait_for_load(offset, touched[1], timeout):
            return "seen_after_touch"
    return "not_reloaded"


def _process(
    library: OvertoneModLibrary,
    current: dict[str, SnapshotItem] | None,
    previous: dict[str, SnapshotItem] | None,
    options: BridgeOptions,
    state_path: Path | None,
    vault_root: Path,
    game_root: str,
    worker: IntakeWorker | None = None,
    allow_intake: bool = True,
    verify_reload: bool = False,
) -> ChangeReport:
    started = time.monotonic()
    report = ChangeReport()
    if current is None:
        return report
    if worker is not None:
        outcome = worker.consume_outcome()
        if outcome is not None:
            drops, written_format, error, described = outcome
            report.drops = drops
            report.written_format = written_format
            if error:
                report.intake_error = error
            if described:
                report.described = described
    added, removed, changed = diff(previous, current)
    report.added, report.removed, report.changed = added, removed, changed
    _log(f"检测到变化 +{len(added)} -{len(removed)} ~{len(changed)}")

    try:
        vault_pass(vault_root, library)
    except Exception as exc:
        _log(f"描述仓库处理失败: {exc}", "WARNING")

    # Overtone writes per-Mod state (``.overtone/state.toml``,
    # ``.overtone/base/export.toml``) when the Home wardrobe switches a part.
    # Those mtime-only changes must not queue intake or rewrite the profile
    # from the DISABLED_ prefixes: that disabled a Mod the moment it was worn.
    # item[3] is "has a description this build reads"; a new/changed Mod or a
    # description appearing (or a newer-format one being rewritten) is an
    # identity change and still syncs.
    identity_changed = previous is None or {
        (item[0], item[3]) for item in current.values()
    } != {(item[0], item[3]) for item in previous.values()}

    if options.shadow_intake and allow_intake and identity_changed:
        pending = _pending_from_snapshot(library, current, previous, state_path)
        if pending:
            _log(
                "新增/变化的未描述 Mod: " + ", ".join(path.name for path in pending[:8])
            )
            if worker is not None:
                # Timbre can take many seconds; keep this loop free so a
                # toggle during the import still lands within two seconds.
                worker.submit(pending)
                report.queued = [path.name for path in pending]
            else:
                described, error, intake = describe_new_mods(
                    library, pending, options, game_root
                )
                report.described = described
                report.intake_error = error
                if intake is not None:
                    report.drops = getattr(intake, "drops", None)
                    report.written_format = getattr(intake, "written_format", None)
                if described:
                    _log("影子导入写回: " + ", ".join(Path(p).name for p in described[:8]))
                if not error:
                    try:
                        mark_intake_result(
                            library.root,
                            state_path,
                            undescribed_mods(library.root),
                            attempted=pending,
                        )
                    except Exception as exc:
                        _log(f"记录导入状态失败: {exc}", "WARNING")

    if identity_changed:
        log_offset = _overtone_log_size() if verify_reload else -1
        try:
            sync = library.sync_from_prefix()
            report.profile_written = sync.written
            report.serial_before = sync.serial_before
            report.serial_after = sync.serial_after
            unreadable = getattr(sync, "unreadable", [])
            if unreadable and not report.intake_error:
                report.intake_error = (
                    f"{len(unreadable)} 个 Mod 的描述当前运行时读不了："
                    + ", ".join(unreadable[:4])
                )
            if (
                verify_reload
                and sync.written
                and sync.serial_after > sync.serial_before
            ):
                report.runtime_reload = _verify_reload(
                    library, sync.serial_after, log_offset
                )
        except Exception as exc:
            _log(f"profile 同步失败: {exc}", "WARNING")
            report.intake_error = report.intake_error or str(exc)

    report.elapsed_ms = int((time.monotonic() - started) * 1000)
    _log(report.summary())
    return report


# --------------------------------------------------------------------------- spawn
def _self_command() -> list[str]:
    # Nuitka standalone reports sys.executable as the bundled python.exe while
    # sys.argv[0] stays the launcher exe.  Trust argv[0] when it is a real
    # .exe: spawning python.exe would start an interpreter with no script.
    if sys.argv and sys.argv[0]:
        argv0 = Path(sys.argv[0])
        try:
            resolved = argv0.resolve()
        except OSError:
            resolved = argv0
        if (
            resolved.suffix.lower() == ".exe"
            and resolved.name.lower() not in ("python.exe", "pythonw.exe")
            and resolved.is_file()
        ):
            return [str(resolved)]
    executable = str(sys.executable)
    name = Path(executable).name.lower()
    interpreter = name in ("python.exe", "pythonw.exe")
    compiled = bool(
        not interpreter
        or globals().get("__compiled__")
        or getattr(sys, "frozen", False)
        or getattr(sys, "_nuitka_binary_dir", None)
        or hasattr(sys, "compiled")
    )
    if compiled:
        return [executable]
    root = Path(__file__).resolve().parents[2]
    return [executable, str(root / "run.py")]


def bridge_command(
    library: Path,
    game_pid: int,
    game_root: str,
    state_path: Path | None,
    cache_root: Path | None,
    timbre_dir: Path | None,
    interval_ms: int,
    intake_timeout: float,
    idle_hours: float,
    shadow_intake: bool = True,
    official: bool = False,
) -> list[str]:
    command = _self_command() + [
        "--overtone-bridge",
        "--bridge-library",
        str(library),
        "--bridge-game-pid",
        str(game_pid),
        "--bridge-game-root",
        game_root,
        "--bridge-interval-ms",
        str(interval_ms),
        "--bridge-intake-timeout",
        str(intake_timeout),
        "--bridge-idle-hours",
        str(idle_hours),
    ]
    if state_path is not None:
        command += ["--bridge-state", str(state_path)]
    if cache_root is not None:
        command += ["--bridge-cache", str(cache_root)]
    if timbre_dir is not None:
        command += ["--bridge-timbre", str(timbre_dir)]
    if not shadow_intake:
        # Follow-official: the Frida guard's RVAs are located on the pinned
        # Timbre build; a newer official Timbre needs a new reverse-engineering
        # pass.  Keep the profile hot-sync, drop only the shadow intake.
        command += ["--no-bridge-intake"]
    if official:
        command += ["--bridge-official"]
    return command


def spawn_bridge(
    library: Path,
    game_pid: int,
    game_root: str,
    state_path: Path | None = None,
    cache_root: Path | None = None,
    timbre_dir: Path | None = None,
    interval_ms: int = 400,
    intake_timeout: float = 180.0,
    idle_hours: float = 12.0,
    shadow_intake: bool = True,
    official: bool = False,
) -> int | None:
    """Start the detached bridge; returns its PID or ``None``."""
    command = bridge_command(
        library,
        game_pid,
        game_root,
        state_path,
        cache_root,
        timbre_dir,
        interval_ms,
        intake_timeout,
        idle_hours,
        shadow_intake,
        official,
    )
    flags = 0
    for name in ("DETACHED_PROCESS", "CREATE_NEW_PROCESS_GROUP", "CREATE_NO_WINDOW"):
        flags |= int(getattr(subprocess, name, 0))
    try:
        process = subprocess.Popen(
            command,
            cwd=str(Path(command[0]).parent),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            creationflags=flags,
        )
    except OSError as exc:
        _log(f"启动桥接进程失败: {exc}", "WARNING")
        return None
    _log(f"桥接进程已启动 pid={process.pid}")
    return process.pid
