"""Move away pre-existing ReShade / DLSS5 installations before installing.

Users often arrive with a standalone ReShade proxy, a WWMI ``scripts`` tree or
an older RenoDX DLSS add-on.  When the launcher injects through XXMI those
copies fight the bundled chain: two ReShade instances, two NGX hooks, duplicate
add-ons in the same folder, or a v10.8 ``[RenoDX.DLSS5]`` section that the
v7.x add-on cannot parse.  Everything found is copied to
``data/backups/<stamp>-conflicts`` and only then removed, so the operation is
reversible.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import startup_log
from .dlss5_config import needs_seed, seed_dlss5_config
from .mode_assets import sha256_file
from .models import GamePaths
from .win32 import set_readonly

PROXY_DLLS = (
    "dxgi.dll",
    "d3d12.dll",
    "d3d11.dll",
    "d3d9.dll",
    "winmm.dll",
    "version.dll",
    "dinput8.dll",
    "dsound.dll",
    "dbghelp.dll",
    "opengl32.dll",
    "ReShade.dll",
    "ReShade64.dll",
    "ReShade32.dll",
    "nvngx_dlssnr.dll",
    "nvngx_dlss.dll",
    "nvngx_dlssd.dll",
    "nvngx_dlssg.dll",
    "sl.interposer.dll",
    "sl.common.dll",
    "sl.dlss_nr.dll",
    "sl.dlss.dll",
    "sl.dlss_g.dll",
    "sl.dlss_d.dll",
    "sl.reflex.dll",
    "sl.nis.dll",
    "sl.pcl.dll",
    "sl.deepdvc.dll",
)

CONFIG_FILES = (
    "ReShade.ini",
    "ReShadePreset.ini",
    "d3dx.ini",
    "d3dx_user.ini",
    "OptiScaler.ini",
    "dlss5-feed.ini",
)

CONFLICT_DIRS = (
    "reshade-shaders",
    "scripts",
    "OptiScaler",
    "dlss5-feed",
    "DLSS5-Feeder",
)

ADDON_GLOBS = ("*.addon", "*.addon64")
FOREIGN_ADDON_PREFIXES = (
    "renodx-dlss",
    "dlss5-feed",
    "dlss5-nr",
    "033-nr",
    "optiscaler",
)
MANAGED_ADDONS = {"renodx-dlss5.addon64", "reshadeeffectshadertoggler.addon64"}


@dataclass
class CleanReport:
    backup: Path | None = None
    moved: list[str] = field(default_factory=list)
    installed: list[str] = field(default_factory=list)
    seeded: bool = False
    skipped: list[str] = field(default_factory=list)


def _safe_label(value: str) -> str:
    return re.sub(r"[^0-9A-Za-z._\-一-鿿]+", "_", value).strip("_") or "item"


class _Backup:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.directory: Path | None = None
        self.entries: list[dict[str, str]] = []

    def _ensure(self) -> Path:
        if self.directory is None:
            self.root.mkdir(parents=True, exist_ok=True)
            stamp = time.strftime("%Y%m%d-%H%M%S")
            candidate = self.root / f"{stamp}-conflicts"
            counter = 1
            while candidate.exists():
                candidate = self.root / f"{stamp}-conflicts-{counter}"
                counter += 1
            candidate.mkdir(parents=True)
            self.directory = candidate
        return self.directory

    def take(self, path: Path, label: str) -> bool:
        if not path.exists():
            return False
        destination = self._ensure() / _safe_label(label)
        counter = 1
        while destination.exists():
            destination = self._ensure() / f"{_safe_label(label)}-{counter}"
            counter += 1
        try:
            if path.is_dir():
                shutil.copytree(
                    path, destination, ignore=shutil.ignore_patterns("cache")
                )
            else:
                shutil.copy2(path, destination)
        except OSError as exc:
            startup_log.log(f"cleanup: 备份失败 {path}: {exc}", "WARNING")
            return False
        self.entries.append({"source": str(path), "backup": destination.name})
        return True

    def finish(self) -> Path | None:
        if not self.entries:
            if self.directory is not None:
                try:
                    self.directory.rmdir()
                except OSError:
                    pass
            return None
        try:
            (self.directory / "manifest.json").write_text(
                json.dumps(
                    {"created": time.strftime("%Y-%m-%dT%H:%M:%S"), "tag": "conflicts", "entries": self.entries},
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
        except OSError:
            pass
        return self.directory


def _remove(path: Path) -> None:
    try:
        if path.is_dir():
            shutil.rmtree(path)
        else:
            set_readonly(path, False)
            path.unlink()
    except OSError as exc:
        startup_log.log(f"cleanup: 删除失败 {path}: {exc}", "WARNING")


def _same_file(left: Path, right: Path) -> bool:
    try:
        return left.is_file() and right.is_file() and sha256_file(left) == sha256_file(right)
    except OSError:
        return False


def clean_conflicts(
    game: GamePaths,
    xxmi_root: Path | str,
    package_root: Path | str,
    backup_root: Path | str,
    managed_root: Path | str | None = None,
    runtime_source: Path | str | None = None,
) -> CleanReport:
    """Back up and remove foreign ReShade/DLSS5 files, then install ours.

    ``package_root`` is the payload's ``XXMI`` folder (the source of the one
    add-on we keep).  Safe to call repeatedly: only differing files are moved.
    """
    report = CleanReport()
    backup = _Backup(Path(backup_root))
    win64 = Path(game.win64)
    reshade = Path(xxmi_root) / "WWMI" / "reshade"
    source = Path(package_root) / "WWMI" / "reshade"

    def move(path: Path, label: str) -> None:
        if not path.exists():
            return
        if backup.take(path, label):
            _remove(path)
            report.moved.append(str(path))

    managed = Path(managed_root) if managed_root else None
    if win64.is_dir():
        for name in PROXY_DLLS + CONFIG_FILES:
            path = win64 / name
            # dxgi.dll / d3d12.dll installed by the launcher itself are not a
            # conflict; removing them every start would force a reinstall.
            if (
                name in {"dxgi.dll", "d3d12.dll"}
                and managed is not None
                and _same_file(path, managed / name)
            ):
                continue
            if name == "version.dll":
                from .overtone_mode import is_overtone_file

                if is_overtone_file("overtone-start.dll", path):
                    continue
            move(path, f"Win64__{name}")
        for name in CONFLICT_DIRS:
            move(win64 / name, f"Win64__{name}")
        seen: set[str] = set()
        for pattern in ADDON_GLOBS:
            for path in win64.glob(pattern):
                key = str(path).lower()
                if key in seen:
                    continue
                seen.add(key)
                move(path, f"Win64__{path.name}")

    if reshade.is_dir():
        for name in (*ADDON_GLOBS, "dlss5-feed*", "OptiScaler*"):
            for path in reshade.glob(name):
                lowered = path.name.lower()
                if lowered in MANAGED_ADDONS:
                    continue
                if not lowered.startswith(FOREIGN_ADDON_PREFIXES) and "optiscaler" not in lowered and "dlss5-feed" not in lowered:
                    continue
                move(path, f"reshade__{path.name}")
        feed_shader = reshade / "reshade-shaders" / "Shaders" / "DLSS5_Feed.fx"
        move(feed_shader, "reshade__DLSS5_Feed.fx")

    # Install exactly one add-on + its runtime from the payload.
    src_addon = source / "renodx-dlss5.addon64"
    dst_addon = reshade / "renodx-dlss5.addon64"
    if src_addon.is_file() and reshade.is_dir():
        if not _same_file(src_addon, dst_addon):
            if dst_addon.exists():
                move(dst_addon, "reshade__renodx-dlss5.addon64")
            try:
                shutil.copy2(src_addon, dst_addon)
                report.installed.append(str(dst_addon))
            except OSError as exc:
                startup_log.log(f"cleanup: 安装 DLSS5 插件失败: {exc}", "WARNING")

    dst_nr = reshade / "nvngx_dlssnr.dll"
    selected = Path(runtime_source) if runtime_source else None
    if reshade.is_dir():
        if selected is not None and selected.is_file():
            if not _same_file(selected, dst_nr):
                if dst_nr.exists():
                    move(dst_nr, "reshade__nvngx_dlssnr.dll")
                try:
                    shutil.copy2(selected, dst_nr)
                    report.installed.append(str(dst_nr))
                except OSError as exc:
                    startup_log.log(f"cleanup: 安装 DLSS5 运行库失败: {exc}", "WARNING")
        elif not dst_nr.exists():
            # No GPU match: only fill a missing runtime with the payload default.
            default = source / "nvngx_dlssnr.dll"
            if default.is_file():
                try:
                    shutil.copy2(default, dst_nr)
                    report.installed.append(str(dst_nr))
                except OSError as exc:
                    startup_log.log(f"cleanup: 安装 DLSS5 运行库失败: {exc}", "WARNING")

    ini = reshade / "ReShade.ini"
    if reshade.is_dir() and needs_seed(ini):
        if ini.exists():
            if backup.take(ini, "reshade__ReShade.ini"):
                report.moved.append(str(ini))
        try:
            set_readonly(ini, False)
        except OSError:
            pass
        try:
            if seed_dlss5_config(ini):
                report.seeded = True
        except OSError as exc:
            startup_log.log(f"cleanup: 写入 DLSS5 配置失败: {exc}", "WARNING")

    report.backup = backup.finish()
    return report


def ensure_managed_reshade(
    wwmi_dir: Path | str,
    payload_root: Path | str,
    runtime_source: Path | str | None = None,
) -> list[str]:
    """Copy the launcher's add-on (and NR runtime) back when they are missing.

    ``clean_conflicts`` only runs from bootstrap / the once-per-version
    marker, so a tree that is re-copied or has the add-on removed after the
    first prepare stays without ``renodx-dlss5.addon64``; the next DX11
    launch then waits 60 s and fails with E033.  This check is cheap and only
    fills gaps: existing files are never overwritten or moved.
    """
    wwmi = Path(wwmi_dir)
    reshade = wwmi / "reshade"
    installed: list[str] = []
    if not reshade.is_dir():
        return installed
    source = Path(payload_root) / "XXMI" / "WWMI" / "reshade"
    pairs: list[tuple[Path, Path]] = [
        (source / "renodx-dlss5.addon64", reshade / "renodx-dlss5.addon64"),
    ]
    if runtime_source is not None:
        pairs.append((Path(runtime_source), reshade / "nvngx_dlssnr.dll"))
    for origin, destination in pairs:
        try:
            if not origin.is_file() or destination.exists():
                continue
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(origin, destination)
            installed.append(str(destination))
        except OSError as exc:
            startup_log.log(f"cleanup: 启动前补齐失败 {destination}: {exc}", "WARNING")
    if installed:
        startup_log.log("cleanup: 启动前补齐受管文件: " + ", ".join(installed))
    return installed
