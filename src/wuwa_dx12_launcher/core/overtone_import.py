"""Trigger Timbre's library intake after JASM/XXMI installs new mods.

Overtone's runtime only draws mods that Timbre has *described* (the converted
``overtone.mod.toml`` plus ``.overtone/`` metadata).  JASM installs a mod by
copying its folder into the same ``Mods`` directory Overtone uses as its
library, but it never runs Timbre's importer, so the Home/Wardrobe list does not
change until Timbre starts and takes the files in:

    intake  taking in F:\\XXMI\\WWMI\\Mods (organizing: true)
    intake  took 11 drops in: 3 described, ...

Timbre has no CLI flag for this in the installed build, so this module starts
its GUI hidden and waits for the new ``intake ... took`` line, optionally
restarting an already running Timbre because intake runs at startup only.

Mods Timbre cannot describe (RabbitFX/UID helpers, no mesh/object description)
stay "nothing describes it"; Overtone will never list them and the two mod
counts can never be equal.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import psutil

from . import startup_log
from .overtone_mods import (
    MIN_DESCRIPTION_FORMAT,
    MOD_TOML,
    OvertoneModLibrary,
    iter_mod_roots,
    normalize_library_marker,
    official_mode,
    quarantine_newer_metadata,
    recover_quarantined_descriptions,
    restore_quarantined,
)

TIMBRE_PROCESS = "timbre.exe"
TIMBRE_LOG = ("Overtone", "timbre.log")


# --------------------------------------------------------------------------- discovery
def timbre_log_path() -> Path | None:
    local = os.environ.get("LOCALAPPDATA")
    if not local:
        return None
    return Path(local) / TIMBRE_LOG[0] / TIMBRE_LOG[1]


def _timbre_exe(value: Path | str | None) -> Path | None:
    """Accept a folder or the exe itself; return the exe candidate."""
    if not value:
        return None
    path = Path(value)
    if path.is_dir():
        path = path / TIMBRE_PROCESS
    return path


def find_timbre(
    explicit: Path | str | None = None,
    bundled: Path | str | None = None,
) -> Path | None:
    """Locate timbre.exe, preferring the copy shipped beside the launcher.

    The portable release stages Timbre in ``payload\\timbre``; checking it here
    makes the normal one-click flow work on a clean PC with no Timbre install
    and no manual path setting.
    """
    candidates: list[Path] = []
    for value in (explicit, bundled):
        path = _timbre_exe(value)
        if path is not None:
            candidates.append(path)
    # The launcher executable sits next to payload\ (portable layout).  This
    # fallback covers callers that do not pass ``bundled`` explicitly, such as
    # the CLI and the Mod window's manual import.
    for program in (sys.executable, sys.argv[0] if sys.argv else ""):
        if not program:
            continue
        try:
            base = Path(program).resolve().parent
        except OSError:
            continue
        candidates.append(base / "payload" / "timbre" / TIMBRE_PROCESS)
    if os.environ.get("LOCALAPPDATA"):
        candidates.append(
            Path(os.environ["LOCALAPPDATA"]) / "Programs" / "Timbre" / TIMBRE_PROCESS
        )
    for variable in ("PROGRAMFILES", "PROGRAMFILES(X86)"):
        root = os.environ.get(variable)
        if root:
            candidates.append(Path(root) / "Timbre" / TIMBRE_PROCESS)
    candidates.append(Path.home() / "Timbre" / TIMBRE_PROCESS)
    candidates.append(Path(r"F:\Timbre") / TIMBRE_PROCESS)
    for candidate in candidates:
        try:
            if candidate.is_file():
                return candidate
        except OSError:
            continue
    return None


def jasm_settings_file() -> Path | None:
    local = os.environ.get("LOCALAPPDATA")
    if not local:
        return None
    for relative in (
        ("JASM", "ApplicationData_WuWa", "LocalSettings.json"),
        ("JASM", "ApplicationData", "LocalSettings.json"),
    ):
        candidate = Path(local).joinpath(*relative)
        if candidate.is_file():
            return candidate
    return None


def jasm_mods_dir() -> Path | None:
    """JASM's configured WWMI Mods folder, if JASM is installed here.

    JASM stores its mod-manager options as a JSON string inside
    ``LocalSettings.json``; ``ModsFolderPath`` is the folder its floating
    window installs into.  On a machine where the portable launcher uses its
    own ``data\\XXMI`` copy, this is a different tree, so new JASM installs
    never reached Overtone's library.
    """
    path = jasm_settings_file()
    if path is None:
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    raw = data.get("ModManagerOptions")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return None
    if not isinstance(raw, dict):
        return None
    value = raw.get("ModsFolderPath") or raw.get("ModsFolder") or ""
    if not value:
        return None
    folder = Path(os.path.expandvars(str(value)))
    return folder if folder.is_dir() else None


def timbre_is_pinned(path: Path | str | None) -> bool:
    """True when *timbre.exe* carries the launcher's updater-disable patch.

    ``tools/build_payload.py`` replaces the official release repository
    (``tonewright/overtone-releases``) with a 404 stub so the bundled Timbre
    cannot self-update away from 26.1224.0.  Follow-official must not run
    that copy: it would refuse the newer library instead of keeping it.
    """
    if path is None:
        return False
    target = Path(path)
    found_disabled = False
    found_live = False
    tail = b""
    try:
        with target.open("rb") as handle:
            while True:
                chunk = handle.read(4 * 1024 * 1024)
                if not chunk:
                    break
                data = tail + chunk
                if b"overtone-disabled" in data:
                    found_disabled = True
                if b"overtone-releases" in data:
                    found_live = True
                if found_disabled and found_live:
                    break
                tail = data[-64:]
    except OSError:
        return False
    return found_disabled and not found_live


def timbre_processes() -> list[psutil.Process]:
    found: list[psutil.Process] = []
    for proc in psutil.process_iter(["name"]):
        try:
            if (proc.info.get("name") or "").lower() == TIMBRE_PROCESS:
                found.append(proc)
        except (psutil.Error, OSError):
            continue
    return found


def timbre_running() -> bool:
    return bool(timbre_processes())


# The bundled Timbre 26.1224.0 writes description format 98 / export 35 and
# Overtone 26.1224.0 reads it.  A library written by an older Timbre (43/63/66/82)
# is refused by the runtime ("older than this build reads"), so an old-format
# description counts as undescribed and the launcher asks Timbre to rewrite it.
# MIN_DESCRIPTION_FORMAT lives in overtone_mods (the profile writer also needs
# it to lower a newer build's read-only library marker).


def description_format(path: Path) -> int | None:
    """The ``format = N`` a Mod's overtone.mod.toml declares, if any."""
    try:
        with (path / MOD_TOML).open("r", encoding="utf-8", errors="replace") as handle:
            head = handle.read(2048)
    except OSError:
        return None
    match = re.search(r"^\s*format\s*=\s*(\d+)", head, re.MULTILINE)
    return int(match.group(1)) if match else None


def description_is_current(path: Path) -> bool:
    """Only format 98 is written by the bundled Timbre 26.1224.0.

    Older descriptions (e.g. 43/63/66/82) are refused as "older than this
    build reads" and a newer build's as "a newer build wrote this".
    Counting them as undescribed makes the launcher hand them back to
    Timbre, which then rewrites them at 98.

    In follow-official mode the runtime is the official build itself, so any
    description the official Timbre wrote is readable.
    """
    if official_mode():
        return (path / MOD_TOML).is_file()
    return description_format(path) == MIN_DESCRIPTION_FORMAT


def undescribed_mods(root: Path | str) -> list[Path]:
    """Mod folders Overtone cannot draw from their current description.

    Every root returned by :func:`iter_mod_roots` is a real mod folder (it has
    a ``mod.ini``/custom ``*.ini``, a JASM config or a description), so a root
    without ``overtone.mod.toml`` needs Timbre's intake.  Requiring ``mod.ini``
    here used to skip folders whose ini has another name, which left them
    invisible to both Overtone and the auto-intake.  A description older than
    the runtime's format counts too: replacing the runtime does not rewrite
    the library, and only Timbre can.
    """
    return [
        path
        for path in iter_mod_roots(Path(root))
        if not description_is_current(path)
    ]


def mod_fingerprint(path: Path) -> str:
    """Cheap change key for a Mod folder (no hashing of large textures).

    Timbre cannot describe helper/UI folders.  Remembering their fingerprint
    stops the launcher from starting Timbre for them on every game launch,
    while a reinstall or update (new mtimes/file count) still triggers a retry.
    """
    try:
        latest = path.stat().st_mtime_ns
        count = 0
        for item in path.rglob("*"):
            try:
                if item.is_file():
                    count += 1
                    latest = max(latest, item.stat().st_mtime_ns)
            except OSError:
                continue
        return f"{latest}:{count}"
    except OSError:
        return "0:0"


# Version 2 drops legacy verdicts on DISABLED_ Mods: a build before the
# shadow-batch fix wrote every undescribed Mod into the state, including the
# ones the run never staged, so those folders look "Timbre tried and failed"
# without ever being attempted.  Forgetting them once gives each its first
# real intake; the save that follows stores the version, so a genuine failure
# is not retried again.
STATE_VERSION = 2


def load_intake_state(path: Path | None) -> dict[str, str]:
    if path is None:
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return {}
    if not isinstance(data, dict):
        return {}
    tried = data.get("tried")
    if not isinstance(tried, dict):
        return {}
    entries = {
        str(name): str(value)
        for name, value in tried.items()
        if isinstance(name, str) and isinstance(value, str)
    }
    if data.get("version") != STATE_VERSION:
        entries = {
            name: value
            for name, value in entries.items()
            if not Path(name).name.upper().startswith("DISABLED")
        }
    return entries


def save_intake_state(path: Path | None, tried: dict[str, str]) -> None:
    if path is None:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(
                {"version": STATE_VERSION, "tried": tried},
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
    except OSError:
        return


def _state_key(root: Path, path: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return str(path)


def pending_undescribed(root: Path | str, state_path: Path | None) -> list[Path]:
    """Undescribed Mods Timbre has not already been tried on, unchanged."""
    tried = load_intake_state(state_path)
    root_path = Path(root)
    # A description an older build quarantined as ``*.newer-*.bak`` may be
    # readable now (e.g. format 92 under 26.1224.0).  Put it back first: an
    # ini-less native Mod without its description is invisible to Timbre.
    recovered = recover_quarantined_descriptions(root_path)
    if recovered:
        startup_log.log(
            "overtone: 已恢复 "
            f"{len(recovered)} 个旧版移开的描述（当前运行时可读）: "
            + ", ".join(str(path) for path in recovered[:6])
        )
    pending: list[Path] = []
    for path in undescribed_mods(root_path):
        if tried.get(_state_key(root_path, path)) != mod_fingerprint(path):
            pending.append(path)
    return pending


def mark_intake_result(
    root: Path | str,
    state_path: Path | None,
    after: list[Path],
    attempted: list[Path] | None = None,
) -> None:
    """Remember the folders Timbre still cannot describe, at this revision.

    ``attempted`` restricts the record to the Mods this run actually handed to
    Timbre.  The shadow import stages only a batch, so every other undescribed
    Mod in the live library (one added after the snapshot, a helper folder) was
    never tried; recording those as tried suppressed the next live import and
    the "带 DISABLED_ 前缀，请在 Mod 管理里启用" hint.
    """
    if state_path is None:
        return
    root_path = Path(root)
    after_keys = {_state_key(root_path, path) for path in after}
    if attempted is None:
        tried = {
            _state_key(root_path, path): mod_fingerprint(path) for path in after
        }
    else:
        # Keep earlier verdicts for Mods this run did not touch (still
        # undescribed, so still present in ``after``); refresh only the ones
        # that went through Timbre.  Dropping the rest also prunes deleted and
        # renamed Mods.
        tried = {
            key: value
            for key, value in load_intake_state(state_path).items()
            if key in after_keys
        }
        attempted_keys = {_state_key(root_path, path) for path in attempted}
        for path in after:
            key = _state_key(root_path, path)
            if key in attempted_keys:
                tried[key] = mod_fingerprint(path)
    save_intake_state(state_path, tried)


# --------------------------------------------------------------------------- report
@dataclass
class IntakeReport:
    timbre: str = ""
    log: str = ""
    started: bool = False
    restarted: bool = False
    already_running: bool = False
    before_converted: int = 0
    after_converted: int = 0
    before_undescribed: list[str] = field(default_factory=list)
    after_undescribed: list[str] = field(default_factory=list)
    newly_described: list[str] = field(default_factory=list)
    quarantined: list[str] = field(default_factory=list)
    waited_ms: int = 0
    timed_out: bool = False
    error: str = ""

    def summary(self) -> str:
        if self.error:
            return f"Timbre 导入：{self.error}"
        if self.newly_described:
            text = (
                f"Timbre 已导入 {len(self.newly_described)} 个 Mod"
                f"（库内 {self.before_converted} → {self.after_converted}）"
            )
        else:
            text = (
                f"Timbre 没有新增可描述的 Mod"
                f"（库内仍 {self.after_converted} 个）"
            )
        if self.after_undescribed:
            text += f"；仍有 {len(self.after_undescribed)} 个 Timbre 未描述"
        return text

    def to_dict(self) -> dict[str, object]:
        return {
            "timbre": self.timbre,
            "log": self.log,
            "started": self.started,
            "restarted": self.restarted,
            "already_running": self.already_running,
            "before_converted": self.before_converted,
            "after_converted": self.after_converted,
            "before_undescribed": self.before_undescribed,
            "after_undescribed": self.after_undescribed,
            "newly_described": self.newly_described,
            "quarantined": self.quarantined,
            "waited_ms": self.waited_ms,
            "timed_out": self.timed_out,
            "error": self.error,
        }


# --------------------------------------------------------------------------- control
def _log_size(path: Path | None) -> int:
    try:
        return path.stat().st_size if path is not None else 0
    except OSError:
        return 0


def intake_log_markers(chunk: str) -> tuple[bool, bool, bool]:
    """``(taking in, intake result, describe summary)`` in one Timbre chunk.

    The install line ("install wuwa: took the library Overtone draws") also
    contains "took".  Treating any "took" after an "intake" line as completion
    stopped Timbre about a second after intake began, so a fresh library got
    only a handful of descriptions.  Only the ``intake  took N drops in: ...``
    line is the result, and the ``describe N described ...`` summary that
    follows is the end of the pass.
    """
    return (
        re.search(r"intake\s+taking", chunk) is not None,
        re.search(r"intake\s+took", chunk) is not None,
        re.search(r"describe\s+\d+\s+described", chunk) is not None,
    )


def _log_since(path: Path | None, offset: int) -> str:
    if path is None:
        return ""
    try:
        size = path.stat().st_size
        start = offset if size >= offset else 0
        with path.open("r", encoding="utf-8", errors="ignore") as handle:
            handle.seek(start)
            return handle.read()
    except OSError:
        return ""


def _start_timbre(exe: Path) -> subprocess.Popen:
    from .timbre_window import hide_timbre_windows, isolated_webview_folder

    startupinfo = subprocess.STARTUPINFO()
    startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startupinfo.wShowWindow = 0  # SW_HIDE
    flags = 0
    if hasattr(subprocess, "DETACHED_PROCESS"):
        flags |= subprocess.DETACHED_PROCESS
    if hasattr(subprocess, "CREATE_NEW_PROCESS_GROUP"):
        flags |= subprocess.CREATE_NEW_PROCESS_GROUP
    env = dict(os.environ)
    env["WEBVIEW2_USER_DATA_FOLDER"] = str(
        isolated_webview_folder(
            env.get("LOCALAPPDATA"), "timbre-import-webview"
        )
    )
    # The window stays hidden for the whole intake now; keep WebView2 timers
    # running so hiding it does not slow the description down.
    extra = (
        "--disable-background-timer-throttling "
        "--disable-renderer-backgrounding "
        "--disable-backgrounding-occluded-windows"
    )
    existing = env.get("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", "")
    env["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = f"{existing} {extra}".strip()
    process = subprocess.Popen(
        [str(exe)],
        cwd=str(exe.parent),
        close_fds=True,
        startupinfo=startupinfo,
        creationflags=flags,
        env=env,
    )
    # A GUI framework can create its window after Popen returns, and it can
    # ignore SW_HIDE — the old six-second hider missed everything that appears
    # later (WebView2's first paint, update prompts).  The guard follows this
    # process (and children) until it exits.
    hide_timbre_windows(process.pid)
    return process


def _timbre_matching(exe: Path | str | None) -> list:
    if exe is None:
        return []
    try:
        target = os.path.normcase(str(Path(exe).resolve()))
    except OSError:
        target = os.path.normcase(str(exe))
    matched = []
    for proc in timbre_processes():
        try:
            image = os.path.normcase(str(Path(proc.exe()).resolve()))
        except Exception:
            continue
        if image == target:
            matched.append(proc)
    return matched


def _stop_timbre(
    wait_seconds: float = 5.0, exe: Path | str | None = None
) -> None:
    """Stop only the bundled/selected Timbre, never an official install."""
    targets = _timbre_matching(exe)
    if not targets:
        return
    for proc in targets:
        try:
            proc.terminate()
        except Exception:
            pass
    deadline = time.monotonic() + wait_seconds
    while time.monotonic() < deadline:
        if not _timbre_matching(exe):
            return
        time.sleep(0.3)
    for proc in _timbre_matching(exe):
        try:
            proc.kill()
        except Exception:
            pass
    # Let the force-kill settle so the caller does not report Timbre as
    # running (and the hidden window thread does not re-hide a dead PID).
    settle = time.monotonic() + 2.0
    while time.monotonic() < settle:
        if not _timbre_matching(exe):
            return
        time.sleep(0.2)


def _converted(library: OvertoneModLibrary) -> list[Path]:
    return [
        path
        for path in iter_mod_roots(library.root)
        if (path / MOD_TOML).is_file()
    ]


# One Timbre intake at a time: the pre-launch hook and the folder watcher can
# both notice a new Mod (for example a drag-install right as the game starts).
_INTAKE_LOCK = threading.Lock()


def run_intake(
    config=None,
    *,
    restart: bool = False,
    timeout: float = 120.0,
    bundled: Path | str | None = None,
    state_path: Path | str | None = None,
    close_after: bool = False,
    wait: float = 0.0,
) -> IntakeReport:
    """Start Timbre unless another intake already owns it.

    ``wait`` lets the launch path block (up to that many seconds) instead of
    skipping when another intake is in flight; the watcher passes 0.
    """
    acquired = _INTAKE_LOCK.acquire(blocking=False)
    if not acquired and wait > 0:
        acquired = _INTAKE_LOCK.acquire(timeout=wait)
    if not acquired:
        report = IntakeReport()
        report.error = "另一个 Timbre 导入正在进行，本次跳过"
        return report
    try:
        return _run_intake_locked(
            config,
            restart=restart,
            timeout=timeout,
            bundled=bundled,
            state_path=state_path,
            close_after=close_after,
        )
    finally:
        _INTAKE_LOCK.release()


def _run_intake_locked(
    config=None,
    *,
    restart: bool = False,
    timeout: float = 120.0,
    bundled: Path | str | None = None,
    state_path: Path | str | None = None,
    close_after: bool = False,
) -> IntakeReport:
    """Start/restart Timbre, wait for its intake line, and recount the library."""
    report = IntakeReport()
    wwmi_dir = getattr(config, "wwmi_dir", "") if config is not None else ""
    library = OvertoneModLibrary.discover(config, wwmi_dir=wwmi_dir or None)
    if library is None:
        report.error = "未找到 Overtone 库目录"
        return report
    try:
        from .overtone_mods import upgrade_legacy_descriptions

        upgrade_legacy_descriptions(library.root)
    except Exception as exc:  # noqa: BLE001
        startup_log.log(f"overtone: 升级旧格式描述失败: {exc}", "WARNING")
    explicit = getattr(config, "timbre_exe", "") if config is not None else ""
    exe = find_timbre(explicit or None, bundled)
    if exe is None:
        report.error = (
            "未找到 timbre.exe；便携包应自带 payload\\timbre，或把 Timbre 装到 "
            "F:\\Timbre\\timbre.exe"
        )
        return report
    report.timbre = str(exe)
    log = timbre_log_path()
    report.log = str(log) if log else ""

    running = timbre_running()
    report.already_running = running
    if running and not restart:
        report.error = (
            "Timbre 已在运行；它只在启动时做 intake，请退出 Timbre 后重试"
            "（界面会询问是否重启）"
        )
        return report

    offset = _log_size(log)
    if running and restart:
        # Stop the old Timbre before touching the library: a running instance
        # may hold a description open, and a failed rename would leave a
        # newer-format file that blocks this pass.
        _stop_timbre(exe=exe)
        report.restarted = True
        # Timbre is a single-instance app; give the old process a moment to
        # release its mutex or the new one exits before logging anything.
        time.sleep(0.5)

    # A self-updated Timbre/Overtone rewrites the library to a newer
    # ``format`` / ``derive`` than this build reads.  This build (98/506) then
    # refuses the whole library ("this build leaves the library alone: a newer
    # build wrote this library") and Timbre will not overwrite a newer
    # description ("a newer build wrote this; this build reads format 98").
    # Renaming the newer metadata aside lets the intake rebuild it at 97; the
    # old bytes stay on disk as ``*.newer-*.bak`` for a manual rollback.
    official = bool(
        getattr(config, "overtone_official", False)
        if config is not None
        else official_mode()
    )
    if official and timbre_is_pinned(exe):
        report.error = (
            "官方托管模式需要带自更新的官方 Timbre；当前选中的是便携包自带/"
            "已锁更新的 26.1224.0。请在 data\\config.json 里把 timbre_exe "
            "指向官方 timbre.exe，或直接运行官方 Timbre 完成导入"
        )
        return report
    if not official:
        recovered = recover_quarantined_descriptions(library.root)
        if recovered:
            startup_log.log(
                "overtone: 已恢复 "
                f"{len(recovered)} 个旧版移开的描述（当前运行时可读）: "
                + ", ".join(str(path) for path in recovered[:6])
            )
    quarantined = [] if official else quarantine_newer_metadata(library.root)
    if quarantined:
        report.quarantined = [str(path) for path, _ in quarantined]
        startup_log.log(
            "overtone: 移开 "
            f"{len(quarantined)} 个新版描述/状态文件，让 Timbre 重写为 "
            f"format {MIN_DESCRIPTION_FORMAT}: "
            + ", ".join(str(path) for path, _ in quarantined[:6])
        )
        lowered = normalize_library_marker(library.root)
        if lowered:
            startup_log.log(f"overtone: 库标记已降回本版本（{lowered}）")

    before = undescribed_mods(library.root)
    report.before_undescribed = [
        str(path.relative_to(library.root)) for path in before
    ]
    report.before_converted = len(_converted(library))

    try:
        process = _start_timbre(exe)
    except OSError as exc:
        # Nothing can rebuild the renamed metadata now; put it back so the
        # library is no worse than before this attempt.
        restore_quarantined(quarantined)
        report.error = f"启动 Timbre 失败：{exc}"
        return report
    report.started = True

    started_at = time.monotonic()
    deadline = started_at + max(15.0, float(timeout))
    saw_run = False
    saw_intake = False
    saw_result = False
    saw_describe = False
    completed = False
    exited_at: float | None = None
    run_seen_at = 0.0
    last_growth = time.monotonic()
    previous_size = offset
    while time.monotonic() < deadline:
        time.sleep(0.8)
        now = time.monotonic()
        size = _log_size(log)
        if size > previous_size:
            chunk = _log_since(log, previous_size)
            previous_size = size
            last_growth = now
            if "run started" in chunk:
                saw_run = True
                run_seen_at = now
            taking, took, described = intake_log_markers(chunk)
            saw_intake = saw_intake or taking
            saw_result = saw_result or took
            saw_describe = saw_describe or described
            if saw_result and saw_describe:
                # The describe summary is the last line of the pass; let the
                # toml writes settle before Timbre is stopped.
                time.sleep(0.5)
                completed = True
                break
        if process.poll() is not None:
            # Timbre can relaunch itself (UAC) and exit while a child keeps
            # writing; only treat it as finished once the log is quiet.
            if exited_at is None:
                exited_at = now
            if now - last_growth > 3.0:
                completed = saw_result
                break
        elif saw_result and now - last_growth > 2.5:
            # No describe summary in this build/session; the intake result
            # line is the end of the pass.
            completed = True
            break
        if saw_run and not saw_intake and now - run_seen_at > 45.0:
            # A session that logged no intake at all; do not sit for minutes.
            # The bundled Timbre may initialize its game data on a clean PC
            # before it prints the intake line, so allow longer than before.
            break

    report.waited_ms = int((time.monotonic() - started_at) * 1000)
    after = undescribed_mods(library.root)
    report.after_undescribed = [
        str(path.relative_to(library.root)) for path in after
    ]
    report.after_converted = len(_converted(library))
    before_set = set(report.before_undescribed)
    report.newly_described = sorted(before_set - set(report.after_undescribed))
    report.timed_out = not completed and not report.newly_described
    if report.timed_out:
        report.error = (
            f"等待 Timbre intake 超时（{report.waited_ms} ms）；"
            f"查看 {report.log}"
        )
    if completed:
        # Helper/UI folders Timbre cannot describe stay undescribed; remember
        # them so the next launch does not start Timbre for the same files.
        mark_intake_result(
            library.root,
            Path(state_path) if state_path else None,
            after,
            attempted=before,
        )
    if close_after and report.started:
        # The automatic path must not leave a Timbre window on the user's
        # desktop; the manual Mod-window import leaves it open on purpose.
        _stop_timbre(exe=exe)
    return report
