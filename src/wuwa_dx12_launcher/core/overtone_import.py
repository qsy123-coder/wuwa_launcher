"""Trigger Timbre's library intake after JASM/XXMI installs new mods.

Overtone's runtime only draws mods that Timbre has *described* (the converted
``overtone.mod.toml`` plus ``.overtone/`` metadata).  JASM installs a mod by
copying its folder into the same ``Mods`` directory Overtone uses as its
library, but it never runs Timbre's importer, so the Home/Wardrobe list does not
change until Timbre starts and takes the files in:

    intake  taking in F:\\XXMI\\WWMI\\Mods (organizing: true)
    intake  took 11 drops in: 3 described, ...

Timbre has no CLI flag for this in the installed build, so this module starts
its GUI (minimized) and waits for the new ``intake ... took`` line, optionally
restarting an already running Timbre because intake runs at startup only.

Mods Timbre cannot describe (RabbitFX/UID helpers, no mesh/object description)
stay "nothing describes it"; Overtone will never list them and the two mod
counts can never be equal.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

import psutil

from .overtone_mods import JASM_CONFIG, MOD_TOML, OvertoneModLibrary, iter_mod_roots

TIMBRE_PROCESS = "timbre.exe"
TIMBRE_LOG = ("Overtone", "timbre.log")


# --------------------------------------------------------------------------- discovery
def timbre_log_path() -> Path | None:
    local = os.environ.get("LOCALAPPDATA")
    if not local:
        return None
    return Path(local) / TIMBRE_LOG[0] / TIMBRE_LOG[1]


def find_timbre(explicit: Path | str | None = None) -> Path | None:
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit))
    if os.environ.get("LOCALAPPDATA"):
        candidates.append(
            Path(os.environ["LOCALAPPDATA"]) / "Programs" / "Timbre" / "timbre.exe"
        )
    for variable in ("PROGRAMFILES", "PROGRAMFILES(X86)"):
        root = os.environ.get(variable)
        if root:
            candidates.append(Path(root) / "Timbre" / "timbre.exe")
    candidates.append(Path.home() / "Timbre" / "timbre.exe")
    candidates.append(Path(r"F:\Timbre\timbre.exe"))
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
    own ``data\XXMI`` copy, this is a different tree, so new JASM installs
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


def undescribed_mods(root: Path | str) -> list[Path]:
    """Mod folders Overtone has no description for yet."""
    result: list[Path] = []
    for path in iter_mod_roots(Path(root)):
        if (path / MOD_TOML).is_file():
            continue
        if (path / JASM_CONFIG).is_file() or (path / "mod.ini").is_file():
            result.append(path)
    return result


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
            text += f"；仍有 {len(self.after_undescribed)} 个无法描述"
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
    startupinfo = subprocess.STARTUPINFO()
    startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startupinfo.wShowWindow = 6  # SW_MINIMIZE
    flags = 0
    if hasattr(subprocess, "DETACHED_PROCESS"):
        flags |= subprocess.DETACHED_PROCESS
    if hasattr(subprocess, "CREATE_NEW_PROCESS_GROUP"):
        flags |= subprocess.CREATE_NEW_PROCESS_GROUP
    return subprocess.Popen(
        [str(exe)],
        cwd=str(exe.parent),
        close_fds=True,
        startupinfo=startupinfo,
        creationflags=flags,
    )


def _stop_timbre(wait_seconds: float = 5.0) -> None:
    processes = timbre_processes()
    if not processes:
        return
    try:
        subprocess.run(
            ["taskkill", "/IM", TIMBRE_PROCESS],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        pass
    deadline = time.monotonic() + wait_seconds
    while time.monotonic() < deadline:
        if not timbre_processes():
            return
        time.sleep(0.3)
    try:
        subprocess.run(
            ["taskkill", "/F", "/IM", TIMBRE_PROCESS],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        pass


def _converted(library: OvertoneModLibrary) -> list[Path]:
    return [
        path
        for path in iter_mod_roots(library.root)
        if (path / MOD_TOML).is_file()
    ]


def run_intake(
    config=None,
    *,
    restart: bool = False,
    timeout: float = 120.0,
) -> IntakeReport:
    """Start/restart Timbre, wait for its intake line, and recount the library."""
    report = IntakeReport()
    wwmi_dir = getattr(config, "wwmi_dir", "") if config is not None else ""
    library = OvertoneModLibrary.discover(config, wwmi_dir=wwmi_dir or None)
    if library is None:
        report.error = "未找到 Overtone 库目录"
        return report
    explicit = getattr(config, "timbre_exe", "") if config is not None else ""
    exe = find_timbre(explicit or None)
    if exe is None:
        report.error = (
            "未找到 timbre.exe；在设置里指定路径，或把 Timbre 装到 "
            "F:\\Timbre\\timbre.exe"
        )
        return report
    report.timbre = str(exe)
    log = timbre_log_path()
    report.log = str(log) if log else ""
    report.before_undescribed = [
        str(path.relative_to(library.root))
        for path in undescribed_mods(library.root)
    ]
    report.before_converted = len(_converted(library))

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
        _stop_timbre()
        report.restarted = True
    try:
        _start_timbre(exe)
    except OSError as exc:
        report.error = f"启动 Timbre 失败：{exc}"
        return report
    report.started = True

    started_at = time.monotonic()
    deadline = started_at + max(15.0, float(timeout))
    saw_run = False
    saw_intake = False
    run_seen_at = 0.0
    last_growth = time.monotonic()
    previous_size = offset
    while time.monotonic() < deadline:
        time.sleep(0.8)
        size = _log_size(log)
        if size > previous_size:
            chunk = _log_since(log, previous_size)
            previous_size = size
            last_growth = time.monotonic()
            if "run started" in chunk:
                saw_run = True
                run_seen_at = time.monotonic()
            if "intake" in chunk:
                saw_intake = True
            if saw_intake and "took" in chunk:
                # Let the post-intake writes settle briefly.
                time.sleep(1.0)
                break
        elif saw_intake and time.monotonic() - last_growth > 3.0:
            break
        elif saw_run and not saw_intake and time.monotonic() - run_seen_at > 15.0:
            # A session that logged no intake at all; do not sit for minutes.
            break

    report.waited_ms = int((time.monotonic() - started_at) * 1000)
    after = undescribed_mods(library.root)
    report.after_undescribed = [
        str(path.relative_to(library.root)) for path in after
    ]
    report.after_converted = len(_converted(library))
    before_set = set(report.before_undescribed)
    report.newly_described = sorted(before_set - set(report.after_undescribed))
    if report.timed_out and not report.newly_described:
        report.error = (
            f"等待 Timbre intake 超时（{report.waited_ms} ms）；"
            f"查看 {report.log}"
        )
    return report
