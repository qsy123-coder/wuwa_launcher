"""Describe newly installed Mods without restarting the game.

Timbre always takes in the library Overtone draws, and its intake prunes the
drawn profile for every Mod it cannot see.  Giving it the live library while
the game holds those files made the 0.4.6 hot path prune selections and time
out.  This module runs the bundled Timbre with a throw-away ``APPDATA`` and
``LOCALAPPDATA`` against a hardlinked copy of only the new Mods:

* Timbre reads and writes the staged copy, never the live library;
* the generated ``overtone.mod.toml`` and ``.overtone`` metadata are copied
  back into the live Mod;
* the launcher's profile sync then lists the Mod and Overtone hot-reloads.

The live Mod files are only read (hardlinked), so a running game is not
disturbed.  If the staging or Timbre run fails, nothing is copied back.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import startup_log
from .overtone_mods import (
    DISABLED_PREFIX,
    MIN_DESCRIPTION_FORMAT,
    MOD_TOML,
    STATE_DIR,
    description_file_format,
    description_file_is_current,
    official_mode,
    quarantine_newer_metadata,
    recover_quarantined_descriptions,
    split_disabled,
    strip_newer_metadata,
)

TIMBRE_PROCESS = "timbre.exe"
PAYLOAD_DIR = "payload"
PAYLOAD_INI = "payload.ini"


@dataclass
class ShadowIntakeReport:
    described: list[str] = field(default_factory=list)
    attempted: list[str] = field(default_factory=list)
    error: str = ""
    waited_ms: int = 0
    log: str = ""
    # ``intake  took N drops in`` from Timbre.  0 means it never accepted the
    # staged folders as new Mods (no root ini, or the library was not loaded).
    drops: int | None = None
    # The format Timbre wrote and what the deployed runtime reads.  A mismatch
    # is a version-pairing failure, not a slow import.
    written_format: int | None = None
    expected_format: int | None = None
    # False when hiding the game window cannot help (e.g. JASM renamed the
    # target during the import and the staged path no longer resolves).
    retryable: bool = True

    def to_dict(self) -> dict[str, object]:
        return {
            "described": self.described,
            "attempted": self.attempted,
            "error": self.error,
            "waited_ms": self.waited_ms,
            "log": self.log,
            "drops": self.drops,
            "written_format": self.written_format,
            "expected_format": self.expected_format,
            "retryable": self.retryable,
        }

    def summary(self) -> str:
        if self.error:
            return f"热导入失败：{self.error}"
        return f"热导入完成：{len(self.described)} 个 Mod 已描述（无需重启游戏）"


Runner = Callable[[Path, dict[str, str], float], tuple[bool, str]]


def _unique_name(taken: set[str], name: str) -> str:
    candidate = name
    counter = 1
    while candidate.lower() in taken:
        candidate = f"{name}~{counter}"
        counter += 1
    taken.add(candidate.lower())
    return candidate


def _copy_not_link(relative: Path) -> bool:
    """Overtone writes its per-Mod state; a hardlink would leak those writes.

    Timbre refuses a Mod that "changed while it was imported".  A Mod the
    player is wearing gets `.overtone/state.toml` / `base/export.toml` writes
    from the running Overtone; hardlinked into the staging tree, those writes
    reach Timbre mid-import.  Copying the small description/state files keeps
    the stage stable while the big meshes/textures stay hardlinked.
    """
    parts = {part.lower() for part in relative.parts}
    return ".overtone" in parts or relative.name.lower() == MOD_TOML


def _link_tree(source: Path, destination: Path) -> tuple[int, int]:
    """Hardlink files (same volume) or copy them; returns (linked, copied)."""
    linked = copied = 0
    destination.mkdir(parents=True, exist_ok=True)
    for root, dirs, files in os.walk(source):
        relative = Path(root).relative_to(source)
        target_dir = destination / relative
        target_dir.mkdir(parents=True, exist_ok=True)
        for name in dirs:
            (target_dir / name).mkdir(exist_ok=True)
        for name in files:
            origin = Path(root) / name
            target = target_dir / name
            if _copy_not_link(relative / name):
                try:
                    shutil.copy2(origin, target)
                    copied += 1
                except OSError:
                    continue
                continue
            try:
                os.link(origin, target)
                linked += 1
            except OSError:
                try:
                    shutil.copy2(origin, target)
                    copied += 1
                except OSError:
                    continue
    return linked, copied


def _stage_mods(
    mods: list[Path], stage_root: Path
) -> tuple[dict[Path, Path], int, int]:
    """Copy each live Mod into the staging library; returns live->staged."""
    stage_root.mkdir(parents=True, exist_ok=True)
    taken: set[str] = set()
    mapping: dict[Path, Path] = {}
    linked = copied = 0
    for mod in mods:
        name = _unique_name(taken, mod.name)
        staged = stage_root / name
        mod_linked, mod_copied = _link_tree(mod, staged)
        linked += mod_linked
        copied += mod_copied
        mapping[mod] = staged
    return mapping, linked, copied


_INTAKE_DROPS_RE = re.compile(r"intake\s+took\s+(\d+)\s+drops")


def intake_drops(text: str) -> int | None:
    """The ``N`` in Timbre's ``intake  took N drops in`` completion line."""
    match = _INTAKE_DROPS_RE.search(text or "")
    return int(match.group(1)) if match else None


def _zero_drops_reason() -> str:
    return (
        "Timbre 没有把 Mod 当作新入库项（intake took 0 drops）；"
        "检查 Mod 根目录是否有 mod.ini / 其他 *.ini，"
        "或 Timbre 是否已经载入该库"
    )


def _jasm_id(path: Path) -> str:
    try:
        data = json.loads(
            (path / ".JASM_ModConfig.json").read_text(
                encoding="utf-8", errors="replace"
            )
        )
        value = data.get("Id") if isinstance(data, dict) else None
        return str(value or "")
    except (OSError, ValueError):
        return ""


def _resolve_live_mod(live: Path, staged: Path) -> Path:
    """Follow a Mod JASM renamed while Timbre was describing it.

    JASM toggles a Mod by renaming its folder (``xxx`` <-> ``DISABLED_xxx``).
    The staged Mod keeps the name it had when the import started, so the
    copy-back path can disappear mid-import (WinError 3).  Prefer the exact
    path, then the other prefix, then the same ``.JASM_ModConfig.json`` id
    among the siblings.
    """
    if live.is_dir():
        return live
    parent = live.parent
    clean, disabled = split_disabled(live.name)
    candidates: list[Path] = []
    if disabled:
        candidates.append(parent / clean)
    else:
        candidates.append(parent / (DISABLED_PREFIX + live.name))
        candidates.append(parent / ("DISABLED" + live.name))
    for candidate in candidates:
        try:
            if candidate.is_dir():
                return candidate
        except OSError:
            continue
    wanted = _jasm_id(staged)
    if wanted:
        try:
            for child in parent.iterdir():
                try:
                    if child.is_dir() and _jasm_id(child) == wanted:
                        return child
                except OSError:
                    continue
        except OSError:
            pass
    return live


def _same_file(first: Path, second: Path) -> bool:
    try:
        if first.stat().st_size != second.stat().st_size:
            return False
        return first.read_bytes() == second.read_bytes()
    except OSError:
        return False


def _stage_appdata(real_overtone: Path, appdata_root: Path) -> None:
    """Give the isolated Timbre the pinned payload it needs offline."""
    target = appdata_root / "Overtone"
    target.mkdir(parents=True, exist_ok=True)
    ini = real_overtone / PAYLOAD_INI
    if ini.is_file():
        shutil.copy2(ini, target / PAYLOAD_INI)
    payload = real_overtone / PAYLOAD_DIR
    if payload.is_dir():
        _link_tree(payload, target / PAYLOAD_DIR)


def _write_settings(appdata_root: Path, library: Path, install: Path) -> None:
    settings = appdata_root / "Overtone" / "settings.ini"
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text(
        "[Overtone]\nSettings=2\nDefaults=2\n\n"
        "[Game.wuwa]\n"
        f"Library={library}\n"
        f"Install={install}\n"
        "Organize=0\n\n"
        "[Runtime.wuwa]\n",
        encoding="utf-8",
    )


def _start_timbre(exe: Path, env: dict[str, str]) -> subprocess.Popen:
    from .timbre_window import hide_timbre_windows, isolated_webview_folder

    startupinfo = subprocess.STARTUPINFO()
    startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startupinfo.wShowWindow = 0  # SW_HIDE
    flags = 0
    if hasattr(subprocess, "DETACHED_PROCESS"):
        flags |= subprocess.DETACHED_PROCESS
    if hasattr(subprocess, "CREATE_NEW_PROCESS_GROUP"):
        flags |= subprocess.CREATE_NEW_PROCESS_GROUP
    child_env = dict(env)
    extra = (
        "--disable-background-timer-throttling "
        "--disable-renderer-backgrounding "
        "--disable-backgrounding-occluded-windows"
    )
    existing = child_env.get("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", "")
    child_env["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = (
        f"{existing} {extra}".strip()
    )
    child_env["WEBVIEW2_USER_DATA_FOLDER"] = str(
        isolated_webview_folder(
            env.get("LOCALAPPDATA"), "timbre-shadow-webview"
        )
    )
    process = subprocess.Popen(
        [str(exe)],
        cwd=str(exe.parent),
        close_fds=True,
        startupinfo=startupinfo,
        creationflags=flags,
        env=child_env,
    )
    # The shadow intake runs while the game is up; without this the Timbre
    # window appears over the game for the length of the description.
    hide_timbre_windows(process.pid)
    return process


def _run_timbre(
    exe: Path, work: Path, env: dict[str, str], timeout: float
) -> tuple[bool, str]:
    """Default runner: start the staged Timbre and wait for its intake line."""
    from .overtone_import import _stop_timbre

    log = Path(env["LOCALAPPDATA"]) / "Overtone" / "timbre.log"
    started = time.monotonic()
    try:
        process = _start_timbre(exe, env)
    except OSError as exc:
        return False, f"启动 Timbre 失败：{exc}"
    startup_log.log(
        f"overtone-shadow: Timbre 已启动 pid={process.pid} exe={exe} log={log}"
    )
    text = ""
    saw_intake = False
    run_seen_at = 0.0
    last_change = time.monotonic()
    last_note = started
    exited_at: float | None = None
    try:
        while time.monotonic() - started < timeout:
            time.sleep(0.5)
            changed = False
            try:
                if log.is_file():
                    latest = log.read_text(encoding="utf-8", errors="replace")
                    if latest != text:
                        text = latest
                        changed = True
            except OSError:
                pass
            now = time.monotonic()
            if changed:
                last_change = now
            if "run started" in text and not run_seen_at:
                run_seen_at = now
            if "intake" in text:
                saw_intake = True
            # The install line also says "took the library"; only the intake
            # result line "intake  took N drops in: ..." is completion.
            completed = re.search(r"intake\s+took", text) is not None
            if saw_intake and completed:
                startup_log.log(
                    f"overtone-shadow: Timbre 完成 intake（{int((now - started) * 1000)} ms）"
                )
                return True, text
            if now - last_note >= 10.0:
                last_note = now
                tail = (
                    text.strip().splitlines()[-1]
                    if text.strip()
                    else "(还没有输出)"
                )
                startup_log.log(
                    "overtone-shadow: 等待 Timbre "
                    f"{int(now - started)}s，最后一行: {tail[-200:]}"
                )
            # Timbre may relaunch itself (UAC) and exit; a child can keep
            # writing the log.  Only give up after the log has been quiet.
            if process.poll() is not None and exited_at is None:
                exited_at = now
            if exited_at is not None and now - last_change > 5.0:
                return completed, text
            if run_seen_at and not saw_intake and now - run_seen_at > 60.0:
                return False, text
    finally:
        _stop_timbre(exe=exe)
    return False, text


def shadow_intake(
    config,
    mods: list[Path],
    timbre_exe: Path,
    cache_root: Path,
    game_root: Path,
    *,
    overtone_appdata: Path | None = None,
    timeout: float = 180.0,
    on_status: Callable[[str], None] | None = None,
    runner: Runner | None = None,
) -> ShadowIntakeReport:
    """Describe *mods* in a shadow library and copy the metadata back."""
    report = ShadowIntakeReport(attempted=[str(path) for path in mods])
    if not mods:
        report.error = "没有需要导入的 Mod"
        return report
    if not timbre_exe.is_file():
        report.error = f"找不到 Timbre：{timbre_exe}"
        return report

    from .overtone_import import _INTAKE_LOCK, timbre_running

    if timbre_running():
        report.error = "Timbre 正在运行；请先退出 Timbre，或关闭游戏后用启动器导入"
        return report
    if not _INTAKE_LOCK.acquire(blocking=False):
        report.error = "另一个 Timbre 导入正在进行"
        return report

    real_overtone = (
        Path(overtone_appdata)
        if overtone_appdata is not None
        else Path(os.environ.get("APPDATA", "")) / "Overtone"
    )
    cache_root = Path(cache_root)
    cache_root.mkdir(parents=True, exist_ok=True)
    work = Path(
        tempfile.mkdtemp(prefix="wuwa-overtone-shadow-", dir=str(cache_root))
    )
    stage_mods = work / "Mods"
    appdata = work / "appdata"
    localappdata = work / "localappdata"
    try:
        localappdata.mkdir(parents=True, exist_ok=True)
        # A description an older build quarantined as ``*.newer-*.bak`` may be
        # readable again under the current runtime.  Restore it in the live
        # Mod before staging so Timbre sees a native (``model.glb``, no ini)
        # Mod as a drop instead of skipping it silently.
        for live in mods:
            for recovered in recover_quarantined_descriptions(live):
                startup_log.log(
                    f"overtone-shadow: 已恢复旧版移开的描述 {recovered}"
                )
        stage_started = time.monotonic()
        mapping, linked, copied = _stage_mods(mods, stage_mods)
        # A newer build left newer ``format`` descriptions and ``derive``
        # import state inside the Mods.  This build cannot read them and
        # Timbre refuses to overwrite them, so drop them from the throw-away
        # stage: Timbre then describes the Mods from scratch at format 98.
        stripped = strip_newer_metadata(stage_mods)
        startup_log.log(
            "overtone-shadow: 影子库已准备 "
            f"mods={len(mapping)} linked={linked} copied={copied} "
            f"newer-stripped={stripped} "
            f"用时={int((time.monotonic() - stage_started) * 1000)}ms work={work}"
        )
        _stage_appdata(real_overtone, appdata)
        _write_settings(appdata, stage_mods, game_root)
        startup_log.log(
            "overtone-shadow: 隔离配置 "
            f"APPDATA={appdata} LOCALAPPDATA={localappdata} "
            f"Library={stage_mods} Install={game_root}"
        )

        env = dict(os.environ)
        env["APPDATA"] = str(appdata)
        env["LOCALAPPDATA"] = str(localappdata)
        if on_status:
            on_status(
                f"正在热导入 {len(mods)} 个新 Mod（不重启游戏，首次可能需要几十秒）..."
            )
        started = time.monotonic()
        run = runner or (
            lambda w, e, t: _run_timbre(timbre_exe, w, e, t)
        )
        startup_log.log(
            f"overtone-shadow: 开始 Timbre timeout={int(timeout)}s mods="
            + ", ".join(path.name for path in mods[:8])
        )
        ok, text = run(work, env, timeout)
        report.waited_ms = int((time.monotonic() - started) * 1000)
        report.log = text[-2000:]
        report.drops = intake_drops(text)
        report.expected_format = (
            None if official_mode() else MIN_DESCRIPTION_FORMAT
        )
        startup_log.log(
            "overtone-shadow: Timbre 返回 "
            f"ok={ok} drops={report.drops} 用时={report.waited_ms}ms "
            f"log={report.log[-500:]!r}"
        )
        if not ok:
            tail = text.strip().splitlines()[-1] if text.strip() else "无"
            if report.drops == 0:
                report.error = (
                    f"Timbre 没有完成导入（{report.waited_ms} ms）："
                    + _zero_drops_reason()
                )
            else:
                report.error = (
                    f"Timbre 没有完成导入（{report.waited_ms} ms）；日志：{tail}"
                )
            return report

        for live, staged in mapping.items():
            # Timbre writes the description beside the folder it took in.
            # A nested installer (``<Mod>/Mods/<char>/``) keeps that relative
            # path, so copy the file back to where Timbre put it instead of
            # always assuming the Mod root.  ``.overtone/base`` holds a copy
            # Overtone maintains, not Timbre's output.
            candidates = [
                path
                for path in staged.rglob(MOD_TOML)
                if STATE_DIR.lower()
                not in {part.lower() for part in path.relative_to(staged).parts}
            ]
            if not candidates:
                continue
            candidates.sort(
                key=lambda path: (
                    len(path.relative_to(staged).parts),
                    str(path).lower(),
                )
            )
            toml = candidates[0]
            relative = toml.relative_to(staged)
            target_live = _resolve_live_mod(live, staged)
            if target_live != live:
                startup_log.log(
                    f"overtone-shadow: 目标已改名 {live} -> {target_live}"
                )
            target = target_live / relative
            # A description from another Timbre generation is worse than no
            # description: the profile would name an id the runtime refuses,
            # and the whole library can drop to "0 mods drawn".  Quarantine it
            # instead of copying it in.
            if not description_file_is_current(toml):
                report.written_format = description_file_format(toml)
                report.error = (
                    f"Timbre 写出的描述是 format {report.written_format}，"
                    f"当前 Overtone 运行时只读 "
                    f"{report.expected_format or MIN_DESCRIPTION_FORMAT}；"
                    "请使用启动器自带的 Timbre，或打开「跟随官方」模式"
                )
                startup_log.log(
                    "overtone-shadow: 描述格式不匹配 "
                    f"{toml} format={report.written_format} "
                    f"expected={report.expected_format}；未写回 live",
                    "WARNING",
                )
                continue
            # The live Mod may still carry a newer build's description and
            # import state; Timbre cannot overwrite that and the runtime
            # cannot read it.  Move it aside before the fresh copy lands.
            moved = quarantine_newer_metadata(target_live)
            if moved:
                startup_log.log(
                    "overtone-shadow: 移开新版描述/状态 "
                    f"{target_live}: "
                    + ", ".join(str(path) for path, _ in moved[:4])
                )
            last_error: OSError | None = None
            if target.is_file() and _same_file(toml, target):
                # The vault or an earlier pass already put the same
                # description there; a rewrite only risks a sharing error.
                copied = True
            else:
                copied = False
                for delay in (0.0, 0.15, 0.4, 0.8):
                    if delay:
                        time.sleep(delay)
                    try:
                        shutil.copy2(toml, target)
                        copied = True
                        break
                    except OSError as exc:
                        last_error = exc
                if not copied and target.is_file():
                    # A running Overtone can hold the live file open.  The
                    # description is present, which is what the profile needs.
                    startup_log.log(
                        "overtone-shadow: 保留现有描述 "
                        f"{target}（{last_error}）",
                        "WARNING",
                    )
                    copied = True
            if not copied:
                startup_log.log(
                    f"overtone-shadow: 写回 {target_live} 失败: {last_error}", "WARNING"
                )
                # The target was deleted or is locked; hiding the game window
                # cannot change either, so do not make the caller try it.
                report.retryable = False
                continue
            staged_meta = toml.parent / STATE_DIR
            if staged_meta.is_dir():
                try:
                    shutil.copytree(
                        staged_meta, target.parent / STATE_DIR, dirs_exist_ok=True
                    )
                except OSError as exc:
                    startup_log.log(
                        f"overtone-shadow: 复制 {target_live}\\.overtone 失败: {exc}",
                        "WARNING",
                    )
            report.described.append(str(target_live))
            startup_log.log(f"overtone-shadow: 已写回 {target_live}")
        if not report.described and not report.error:
            if report.drops == 0:
                report.error = _zero_drops_reason()
            elif report.drops:
                report.error = (
                    f"Timbre 收了 {report.drops} 个新入库项，"
                    "但没有生成 overtone.mod.toml"
                )
            else:
                report.error = "Timbre 没有生成 overtone.mod.toml"
        startup_log.log(
            f"overtone-shadow: 写回完成 described={len(report.described)} "
            f"attempted={len(report.attempted)}"
        )
        return report
    finally:
        # Keep the isolated Timbre log in the launcher's log folder before the
        # shadow tree is deleted; otherwise a hot import that hangs or fails
        # leaves no evidence in the diagnostics bundle.
        try:
            shadow_log = localappdata / "Overtone" / "timbre.log"
            log_dir = startup_log.log_dir()
            if shadow_log.is_file() and log_dir is not None:
                log_dir.mkdir(parents=True, exist_ok=True)
                target = log_dir / (
                    "shadow-timbre-"
                    + time.strftime("%Y%m%d-%H%M%S")
                    + f"-{os.getpid()}.log"
                )
                shutil.copy2(shadow_log, target)
                startup_log.log(f"overtone-shadow: Timbre 日志已保存 {target}")
        except OSError as exc:
            startup_log.log(f"overtone-shadow: 保存 Timbre 日志失败: {exc}", "WARNING")
        try:
            shutil.rmtree(work, ignore_errors=True)
        except OSError:
            pass
        _INTAKE_LOCK.release()
