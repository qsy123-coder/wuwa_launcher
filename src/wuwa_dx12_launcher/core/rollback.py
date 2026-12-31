"""First-open snapshot and a one-click rollback of everything the launcher writes.

The launcher touches files outside its own folder in three places:

* the game: ``Win64`` injected DLLs / ReShade / Overtone / WWMI-DX12 assets and
  ``Engine.ini`` / ``UserEngine.ini``;
* the chosen XXMI: its launcher config, ``WWMI`` runtime files, ``d3dx``
  configs, ReShade files and the ReShade/DLSS5 runtime it installed;
* ``%APPDATA%\\Overtone\\settings.ini`` (created/updated when Overtone mode is
  used).

Before the first prepare modifies any of them, :func:`capture_first_run`
copies the current files (or records that they did not exist) into
``data\\rollback\\first-run``.  :func:`restore_first_run` puts that state back
and removes what did not exist, so the game/XXMI look like they did before the
launcher was ever opened, no matter which launch mode was used.

Files the launcher moved aside on its first pass (``data\\backups\\*dxgi-
conflict*``) and the frozen DX11 baseline (``data\\modes\\baseline``) are also
accepted as the original for upgrades that predate this feature.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import startup_log
from .conflict_cleaner import (
    ADDON_GLOBS,
    CONFIG_FILES,
    CONFLICT_DIRS,
    PROXY_DLLS,
)
from .errors import AppError, ErrorCode
from .mode_assets import BASELINE_FILES, copy_file_atomic, remove_path
from .overtone_import import TIMBRE_PROCESS
from .overtone_mode import OVERTONE_WIN64_FILES
from .process_guard import DEFAULT_NAMES, ProcessGuard
from .reshade_filters import CHAIN_PROXY_NAME, D3D12_CHAIN_PROXY_NAME

SNAPSHOT_DIR = Path("rollback") / "first-run"
BACKUP_PREFIX = "before-rollback"
MANIFEST_NAME = "manifest.json"
SCHEMA = 1

# Names the frozen DX11 baseline keeps for the very first state.
_BASELINE_NAMES = set(BASELINE_FILES) | {
    "Engine.ini",
    "UserEngine.ini",
    "XXMI Launcher Config.json",
    "d3dx.ini",
    "d3dx_user.ini",
}


@dataclass
class SnapshotEntry:
    path: str
    kind: str  # "file" | "dir" | "missing" | "unavailable"
    snapshot: str = ""
    size: int = 0

    def to_dict(self) -> dict[str, object]:
        return {
            "path": self.path,
            "kind": self.kind,
            "snapshot": self.snapshot,
            "size": self.size,
        }


@dataclass
class RollbackReport:
    backup: str = ""
    stopped: list[int] = field(default_factory=list)
    restored: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)

    def summary(self) -> str:
        if self.failed:
            return (
                f"回退完成，但有 {len(self.failed)} 项失败："
                + "；".join(self.failed[:3])
            )
        return (
            f"已回到首次打开启动器前的状态：还原 {len(self.restored)} 个文件，"
            f"删除 {len(self.removed)} 个新增文件；回退前状态备份在 {self.backup or '-'}"
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "backup": self.backup,
            "stopped": self.stopped,
            "restored": self.restored,
            "removed": self.removed,
            "failed": self.failed,
        }


# --------------------------------------------------------------------------- targets
def _unique(paths: list[Path]) -> list[Path]:
    seen: dict[str, Path] = {}
    for path in paths:
        seen.setdefault(str(path).lower(), path)
    return [seen[key] for key in sorted(seen)]


def rollback_targets(
    game=None,
    xxmi_root: Path | str | None = None,
) -> list[Path]:
    """Every path the launcher can create, replace or move outside its folder."""
    targets: list[Path] = []
    if game is not None:
        win64 = Path(game.win64)
        names = (
            set(PROXY_DLLS)
            | set(CONFIG_FILES)
            | set(CONFLICT_DIRS)
            | set(BASELINE_FILES)
            | set(OVERTONE_WIN64_FILES)
            | {
                "wwmi_dx12.addon64",
                "wwmi_dx12.ini",
                "wwmi_dx12.ini.seed",
                "wwmi_dx12_README.md",
                "wwmi_dx12",
                "licenses",
                CHAIN_PROXY_NAME,
                D3D12_CHAIN_PROXY_NAME,
            }
        )
        targets.extend(win64 / name for name in sorted(names))
        for pattern in ADDON_GLOBS:
            targets.extend(sorted(win64.glob(pattern)))
        targets.extend([Path(game.engine_ini), Path(game.user_engine_ini)])

    if xxmi_root:
        root = Path(xxmi_root)
        wwmi = root / "WWMI"
        targets.extend(
            [
                root / "XXMI Launcher Config.json",
                root / "Resources" / "Bin" / "XXMI Launcher.exe",
                wwmi / "d3dx.ini",
                wwmi / "d3dx_user.ini",
                wwmi / "d3d11.dll",
                wwmi / "Mods" / "overtone.profile.toml",
                wwmi / "d3dcompiler_47.dll",
                wwmi / "WuWaSwapchainProxy.dll",
                wwmi / "reshade" / "d3d12.dll",
                wwmi / "reshade" / "nvngx_dlssnr.dll",
                wwmi / "reshade" / "ReShade.ini",
                wwmi / "reshade" / "renodx-dlss5.addon64",
                wwmi / "reshade" / "reshade-shaders" / "Shaders" / "DLSS5_Feed.fx",
            ]
        )
        # Only the directories whose *absence* has to be undone; existing ones
        # are handled file by file (a full reshade copy would duplicate 300 MB
        # runtimes for no benefit).
        for directory in (wwmi / "reshade", wwmi / "reshade" / "reshade-shaders" / "Shaders"):
            if not directory.is_dir():
                targets.append(directory)

    appdata = os.environ.get("APPDATA")
    if appdata:
        targets.append(Path(appdata) / "Overtone" / "settings.ini")

    return _unique(targets)


def _key(path: Path) -> str:
    return hashlib.sha1(str(path).lower().encode("utf-8")).hexdigest()[:16]


def _write_manifest(path: Path, payload: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # The bridge process initializes an Application too; a fixed temp name
    # would let two processes truncate each other's write.
    temp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temp.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    os.replace(temp, path)


def _read_manifest(path: Path) -> dict[str, object] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    if not isinstance(data, dict) or data.get("schema") != SCHEMA:
        return None
    entries = data.get("entries")
    if not isinstance(entries, list):
        return None
    return data


# --------------------------------------------------------------------------- snapshot
class FirstRunSnapshot:
    def __init__(self, data_dir: Path | str) -> None:
        self.data_dir = Path(data_dir)
        self.root = self.data_dir / SNAPSHOT_DIR
        self.manifest_path = self.root / MANIFEST_NAME

    # ------------------------------------------------------------ originals
    @staticmethod
    def _baseline_allowed(target: Path) -> bool:
        """The baseline is keyed by name; two targets can share one name.

        ``d3dx.ini`` exists both in ``Win64`` (rare foreign loader) and in
        ``WWMI``; the frozen baseline belongs to the latter.  Likewise
        ``Engine.ini`` only means the game's config.
        """
        name = target.name
        lowered = target.as_posix().lower()
        if name in {"d3dx.ini", "d3dx_user.ini"}:
            return target.parent.name.lower() == "wwmi"
        if name == "Engine.ini":
            return "/client/saved/config/windowsnoeditor/engine.ini" in lowered
        if name == "UserEngine.ini":
            return "/client/config/userengine.ini" in lowered
        return name in _BASELINE_NAMES

    @staticmethod
    def _backup_labels(target: Path) -> tuple[str, ...]:
        """Conflict backups label their origin; never cross Win64 and reshade."""
        parts = {part.lower() for part in target.parts}
        if "win64" in parts:
            return (f"Win64__{target.name}",)
        if "reshade" in parts:
            return (f"reshade__{target.name}",)
        return ()

    def _baseline_or_backup(self, target: Path) -> Path | None:
        """The pre-launcher file for upgrades, when a record already exists."""
        if self._baseline_allowed(target):
            candidate = self.data_dir / "modes" / "baseline" / target.name
            if candidate.is_file():
                return candidate
        labels = self._backup_labels(target)
        if not labels:
            return None
        backups = self.data_dir / "backups"
        if not backups.is_dir():
            return None
        for folder in sorted(backups.glob("*dxgi-conflict*")):
            for label in labels:
                candidate = folder / label
                if candidate.is_file() or candidate.is_dir():
                    return candidate
        return None

    # ------------------------------------------------------------ capture
    def captured(self) -> bool:
        return _read_manifest(self.manifest_path) is not None

    def capture(self, targets: list[Path]) -> int:
        """Snapshot targets once; later calls only add unrecorded paths."""
        manifest = _read_manifest(self.manifest_path) or {
            "schema": SCHEMA,
            "created": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "entries": [],
        }
        entries: list[dict[str, object]] = list(manifest["entries"])  # type: ignore[arg-type]
        known = {str(item.get("path", "")).lower() for item in entries}
        added = 0
        files_root = self.root / "files"
        for target in targets:
            if str(target).lower() in known:
                continue
            known.add(str(target).lower())
            key = _key(target)
            source = self._baseline_or_backup(target)
            if source is None and target.exists():
                source = target
            entry = SnapshotEntry(path=str(target), kind="missing")
            if source is not None and source.exists():
                try:
                    if source.is_dir():
                        dest = files_root / key
                        shutil.copytree(source, dest, dirs_exist_ok=True)
                        entry = SnapshotEntry(
                            path=str(target), kind="dir", snapshot=str(dest)
                        )
                    else:
                        dest = files_root / key / source.name
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(source, dest)
                        entry = SnapshotEntry(
                            path=str(target),
                            kind="file",
                            snapshot=str(dest),
                            size=source.stat().st_size,
                        )
                except OSError as exc:
                    startup_log.log(
                        f"rollback: 首次快照失败 {target}: {exc}", "WARNING"
                    )
                    # Do not turn a failed copy into "did not exist": rollback
                    # would delete the user's file instead of restoring it.
                    entry = SnapshotEntry(path=str(target), kind="unavailable")
            entries.append(entry.to_dict())
            added += 1
        if added:
            manifest["entries"] = entries
            _write_manifest(self.manifest_path, manifest)
            startup_log.log(
                f"rollback: 首次快照 +{added} 项 → {self.manifest_path}"
            )
        return added

    # ------------------------------------------------------------ restore
    def restore(
        self, on_status=None, stop_processes: bool = True
    ) -> RollbackReport:
        manifest = _read_manifest(self.manifest_path)
        if manifest is None:
            raise AppError(
                ErrorCode.ROLLBACK_FAILED,
                "还没有首次快照，无法回退",
                hint="先用这一版启动器正常启动一次，快照会自动建立",
            )
        report = RollbackReport()
        entries: list[dict[str, object]] = list(manifest["entries"])  # type: ignore[arg-type]
        if not entries:
            raise AppError(
                ErrorCode.ROLLBACK_FAILED,
                "首次快照是空的",
                hint="删除 data\\rollback 后重新启动一次，让快照重建",
            )

        if stop_processes:
            try:
                report.stopped = ProcessGuard(
                    DEFAULT_NAMES + (TIMBRE_PROCESS,)
                ).stop()
            except AppError:
                raise
            if report.stopped:
                startup_log.log(f"rollback: 已结束进程 {report.stopped}")
                # The Overtone bridge exits once the game process is gone;
                # give it a moment so it cannot write while files move.
                time.sleep(1.0)

        report.backup = self._backup_current(entries)
        if on_status:
            on_status("正在还原到首次打开启动器前的状态 ...")

        missing: list[Path] = []
        for item in entries:
            raw = str(item.get("path") or "")
            if not raw:
                continue
            target = Path(raw)
            kind = str(item.get("kind") or "missing")
            snapshot = str(item.get("snapshot") or "")
            if kind == "unavailable":
                report.failed.append(f"{target.name}: 首次快照缺失，未改动")
                continue
            if kind == "missing":
                missing.append(target)
                continue
            source = Path(snapshot)
            try:
                if kind == "dir":
                    if not source.is_dir():
                        raise OSError(f"快照目录不存在：{source}")
                    remove_path(target)
                    shutil.copytree(source, target, dirs_exist_ok=True)
                    report.restored.append(str(target))
                else:
                    if not source.is_file():
                        raise OSError(f"快照文件不存在：{source}")
                    copy_file_atomic(source, target)
                    report.restored.append(str(target))
            except OSError as exc:
                startup_log.log(f"rollback: 还原失败 {target}: {exc}", "WARNING")
                report.failed.append(f"{target.name}: {exc}")

        for target in missing:
            try:
                if target.exists():
                    remove_path(target)
                    report.removed.append(str(target))
            except OSError as exc:
                startup_log.log(f"rollback: 删除失败 {target}: {exc}", "WARNING")
                report.failed.append(f"{target.name}: {exc}")

        startup_log.log(f"rollback: {report.summary()}")
        return report

    # ------------------------------------------------------------ backup
    def _backup_current(self, entries: list[dict[str, object]]) -> str:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        backup = self.data_dir / "backups" / f"{BACKUP_PREFIX}-{stamp}"
        backup.mkdir(parents=True, exist_ok=True)
        files_root = backup / "files"
        records: list[dict[str, object]] = []
        for item in entries:
            raw = str(item.get("path") or "")
            if not raw:
                continue
            target = Path(raw)
            entry = SnapshotEntry(path=str(target), kind="missing")
            if target.exists() or target.is_symlink():
                dest = files_root / _key(target)
                try:
                    if target.is_dir():
                        _hardlink_tree(target, dest)
                        entry = SnapshotEntry(
                            path=str(target), kind="dir", snapshot=str(dest)
                        )
                    else:
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        _link_or_copy(target, dest)
                        entry = SnapshotEntry(
                            path=str(target),
                            kind="file",
                            snapshot=str(dest),
                            size=target.stat().st_size,
                        )
                except OSError as exc:
                    startup_log.log(
                        f"rollback: 回退前备份失败 {target}: {exc}", "WARNING"
                    )
                    entry = SnapshotEntry(path=str(target), kind="missing")
            records.append(entry.to_dict())
        _write_manifest(
            backup / MANIFEST_NAME,
            {
                "schema": SCHEMA,
                "created": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "entries": records,
            },
        )
        return str(backup)


def _link_or_copy(source: Path, target: Path) -> None:
    try:
        os.link(source, target)
        return
    except OSError:
        pass
    shutil.copy2(source, target)


def _hardlink_tree(source: Path, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    for root, _dirs, files in os.walk(source):
        relative = Path(root).relative_to(source)
        target_dir = destination / relative
        target_dir.mkdir(parents=True, exist_ok=True)
        for name in files:
            _link_or_copy(Path(root) / name, target_dir / name)


# --------------------------------------------------------------------------- API
def capture_first_run(
    data_dir: Path | str, game, xxmi_root: Path | str | None = None
) -> int:
    """Snapshot the pre-launcher state once.  Never raises on capture errors."""
    try:
        snapshot = FirstRunSnapshot(data_dir)
        if snapshot.captured():
            if game is not None or xxmi_root is not None:
                # A game/XXMI learned after the first call (bootstrap detection
                # or a WWMI picked in the advanced settings): add the paths
                # that were not recorded yet, before anything writes to them.
                return snapshot.capture(rollback_targets(game, xxmi_root))
            return 0
        return snapshot.capture(rollback_targets(game, xxmi_root))
    except Exception as exc:  # snapshotting must never block a launch
        startup_log.log(f"rollback: 首次快照跳过: {exc}", "WARNING")
        return 0


def capture_xxmi_before_repair(
    data_dir: Path | str, game, xxmi_root: Path | str
) -> int:
    """Record a user-picked XXMI before ``repair_xxmi`` writes into it."""
    return capture_first_run(data_dir, game, xxmi_root)


def restore_first_run(
    data_dir: Path | str, on_status=None
) -> RollbackReport:
    return FirstRunSnapshot(data_dir).restore(on_status=on_status)


def snapshot_status(data_dir: Path | str) -> dict[str, object]:
    snapshot = FirstRunSnapshot(data_dir)
    manifest = _read_manifest(snapshot.manifest_path)
    if manifest is None:
        return {"captured": False, "path": str(snapshot.root), "entries": 0}
    entries = manifest.get("entries") or []
    return {
        "captured": True,
        "path": str(snapshot.root),
        "created": manifest.get("created", ""),
        "entries": len(entries) if isinstance(entries, list) else 0,
    }
