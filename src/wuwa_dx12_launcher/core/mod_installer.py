"""Install Mods dragged onto the launcher (folder / zip / exe archives).

Extracted trees are reduced to Mod roots with the same rules Timbre/Overtone
use (``mod.ini`` / any root ``*.ini`` / ``overtone.mod.toml`` / ``model.glb``).
Archive extraction (zip/rar/7z and self-extracting ``.exe`` packages) lives
in :mod:`archive_extract`; encrypted community packages are always opened
with the built-in password there (never a UI prompt, never logged).
"""

from __future__ import annotations

import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import startup_log
from .archive_extract import (
    ARCHIVE_PASSWORD,
    ArchiveExtractionError,
    cleanup_work_dir,
    create_work_dir,
    extract_archive,
    find_7z,
    redact_command,
)

_ARCHIVE_SUFFIXES = {".zip", ".rar", ".7z"}
_EXE_SUFFIXES = {".exe"}


@dataclass
class InstallReport:
    installed: list[str] = field(default_factory=list)
    replaced: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    described: dict[str, object] = field(default_factory=dict)
    hot_sync: dict[str, object] = field(default_factory=dict)

    def summary(self) -> str:
        parts: list[str] = []
        if self.installed:
            parts.append(f"已安装 {len(self.installed)} 个 Mod")
        if self.replaced:
            parts.append(f"覆盖更新 {len(self.replaced)} 个")
        if self.skipped:
            parts.append(f"跳过 {len(self.skipped)} 个")
        if self.errors:
            parts.append(f"失败 {len(self.errors)} 个")
        return "；".join(parts) or "没有可安装的 Mod"

    def to_dict(self) -> dict[str, object]:
        return {
            "installed": self.installed,
            "replaced": self.replaced,
            "skipped": self.skipped,
            "errors": self.errors,
            "described": self.described,
            "hot_sync": self.hot_sync,
            "summary": self.summary(),
        }


def _is_mod_dir(path: Path) -> bool:
    try:
        if not path.is_dir():
            return False
        if (
            (path / "overtone.mod.toml").is_file()
            or (path / "model.glb").is_file()
            or (path / ".JASM_ModConfig.json").is_file()
        ):
            return True
        for ini in path.glob("*.ini"):
            if ini.is_file() and ini.name.lower() not in {
                "d3dx.ini",
                "d3dx_user.ini",
                "desktop.ini",
            }:
                return True
    except OSError:
        return False
    return False


def _normalized_relative(parts: tuple[str, ...]) -> tuple[str, ...]:
    """Drop a leading wrapper + ``Mods`` folder from an archive path."""
    lowered = [part.lower() for part in parts]
    if "mods" in lowered:
        index = lowered.index("mods")
        parts = parts[index + 1 :]
    cleaned = tuple(part for part in parts if part not in ("", "."))
    return cleaned


def _single_wrapper_target(root: Path, mod_root: Path) -> Path | None:
    """If *mod_root* sits under a pure single-child wrapper chain, collapse it.

    ``Archive/Pack/Inner/mod.ini`` would otherwise install as
    ``Pack/Inner``; JASM strips the wrapper and puts the Mod root directly
    under the package name.  Only collapse plain single-child wrappers (not a
    ``Mods`` tree, which has its own normalisation rules above).
    """
    try:
        rel = mod_root.relative_to(root)
    except ValueError:
        return None
    parts = rel.parts
    if len(parts) <= 1:
        return None
    if "mods" in [part.lower() for part in parts]:
        return None
    current = root
    for index in range(len(parts) - 1):
        try:
            child_dirs = [item for item in current.iterdir() if item.is_dir()]
        except OSError:
            return None
        if len(child_dirs) != 1:
            return None
        current = current / parts[index]
        if index < len(parts) - 2 and _is_mod_dir(current):
            return None
    return Path(parts[0])


def _tree_summary(root: Path, limit: int = 32) -> str:
    """Compact extracted-tree description for diagnosing unrecognized packs."""
    entries: list[str] = []
    try:
        for item in sorted(root.rglob("*"), key=lambda p: str(p).lower()):
            try:
                relative = item.relative_to(root).as_posix()
            except ValueError:
                continue
            if len(entries) >= limit:
                entries.append("...")
                break
            if item.is_dir():
                entries.append(relative + "/")
            else:
                entries.append(relative)
    except OSError:
        pass
    return ", ".join(entries) if entries else "<empty>"


def _maybe_extract_inner_archive(work_dir: Path) -> Path | None:
    """Some SFX wrappers only contain one inner zip/rar/7z Mod archive."""
    try:
        candidates = sorted(
            (
                item
                for item in work_dir.rglob("*")
                if item.is_file()
                and item.suffix.lower() in _ARCHIVE_SUFFIXES
                and not item.name.startswith(".")
            ),
            key=lambda p: str(p).lower(),
        )
    except OSError:
        return None
    if len(candidates) != 1:
        return None
    nested = work_dir / "_nested"
    try:
        extract_archive(candidates[0], nested)
    except ArchiveExtractionError as exc:
        startup_log.log(
            f"mod-installer: 内层压缩包 {candidates[0].name} 解压失败 "
            f"reason={exc.reason.value}: {exc}",
            "WARNING",
        )
        return None
    return nested


def _collect_targets(root: Path, default_name: str) -> list[tuple[Path, Path]]:
    """Mod roots inside *root* with their destination relative to the library."""
    if _is_mod_dir(root):
        return [(root, Path(default_name))]
    try:
        from .overtone_mods import iter_mod_roots

        found = iter_mod_roots(root)
    except Exception:
        found = []
    targets: list[tuple[Path, Path]] = []
    for path in found:
        try:
            relative = path.relative_to(root)
        except ValueError:
            continue
        parts = _normalized_relative(relative.parts)
        if not parts:
            continue
        targets.append((path, Path(*parts)))
    if len(targets) == 1:
        collapsed = _single_wrapper_target(root, targets[0][0])
        if collapsed is not None:
            targets[0] = (targets[0][0], collapsed)
    return targets


def _move_to_backup(
    target: Path, library_root: Path, backup_root: Path, stamp: str
) -> Path | None:
    if not target.exists():
        return None
    try:
        relative = target.relative_to(library_root)
    except ValueError:
        relative = Path(target.name)
    backup = backup_root / stamp / relative
    backup.parent.mkdir(parents=True, exist_ok=True)
    if backup.exists():
        backup = backup.with_name(f"{backup.name}-{int(time.time() * 1000)}")
    shutil.move(str(target), str(backup))
    return backup


def _install_tree(
    source: Path,
    relative: Path,
    library_root: Path,
    backup_root: Path | None,
    stamp: str,
    report: InstallReport,
) -> None:
    if any(part in ("", ".", "..") for part in relative.parts) or relative.is_absolute():
        report.errors.append(f"非法目标路径：{relative}")
        return
    dest = library_root / relative
    try:
        if source.resolve() == dest.resolve():
            report.skipped.append(f"{relative}（已在目标位置）")
            return
    except OSError:
        pass
    backup: Path | None = None
    if dest.exists():
        try:
            root = (
                backup_root
                if backup_root is not None
                else library_root / ".mod_install_backups"
            )
            backup = _move_to_backup(dest, library_root, root, stamp)
        except OSError as exc:
            report.errors.append(f"{relative}：无法备份旧版本：{exc}")
            return
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(source, dest, dirs_exist_ok=False)
    except OSError as exc:
        report.errors.append(f"{relative}：复制失败：{exc}")
        if backup is not None:
            try:
                if dest.exists():
                    shutil.rmtree(dest, ignore_errors=True)
                shutil.move(str(backup), str(dest))
            except OSError:
                pass
        return
    if backup is not None:
        report.replaced.append(str(relative))
    else:
        report.installed.append(str(relative))


def _inside(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
        return True
    except (OSError, ValueError):
        return False


def install_dropped(
    paths: list[str | Path],
    library_root: Path | str,
    *,
    backup_root: Path | str | None = None,
    on_status: Callable[[str], None] | None = None,
) -> InstallReport:
    """Install dropped folders / archives into *library_root*."""
    library = Path(library_root)
    library.mkdir(parents=True, exist_ok=True)
    backups = Path(backup_root) if backup_root is not None else None
    stamp = time.strftime("%Y%m%d-%H%M%S")
    report = InstallReport()
    for raw in paths:
        source = Path(raw)
        if not source.exists():
            report.errors.append(f"{source}：路径不存在")
            continue
        if on_status:
            if source.is_dir():
                on_status(f"正在安装 {source.name} ...")
            else:
                on_status(f"正在解压 {source.name} ...")
        if source.is_dir():
            try:
                if _inside(library, source) or _inside(source, library):
                    report.errors.append(
                        f"{source.name}：不能安装 Mod 库或其上层目录本身"
                    )
                    continue
            except OSError:
                pass
            targets = _collect_targets(source, source.name)
            if not targets:
                report.errors.append(
                    f"{source.name}：没有找到 Mod 文件夹"
                    "（缺 mod.ini / overtone.mod.toml / model.glb）"
                )
                continue
            for src_root, relative in targets:
                _install_tree(src_root, relative, library, backups, stamp, report)
            startup_log.log(
                f"mod-installer: {source.name} 完成 installed={len(report.installed)} "
                f"replaced={len(report.replaced)} errors={len(report.errors)}"
            )
            continue
        suffix = source.suffix.lower()
        if suffix not in _ARCHIVE_SUFFIXES and suffix not in _EXE_SUFFIXES:
            report.skipped.append(f"{source.name}（不支持的文件类型）")
            continue
        work_dir = create_work_dir(library)
        try:
            try:
                extract_archive(source, work_dir)
            except ArchiveExtractionError as exc:
                report.errors.append(str(exc))
                startup_log.log(
                    f"mod-installer: {source.name} 解压失败 reason="
                    f"{exc.reason.value}: {exc}",
                    "WARNING",
                )
                continue
            if on_status:
                on_status(f"正在安装 {source.name} ...")
            targets = _collect_targets(work_dir, source.stem)
            if not targets:
                nested_dir = _maybe_extract_inner_archive(work_dir)
                if nested_dir is not None:
                    startup_log.log(
                        f"mod-installer: {source.name} 含单个内层压缩包，"
                        "继续解包查找 Mod 根"
                    )
                    targets = _collect_targets(nested_dir, source.stem)
            if not targets:
                startup_log.log(
                    f"mod-installer: {source.name} 解出内容未识别到 Mod 根: "
                    + _tree_summary(work_dir),
                    "WARNING",
                )
                report.errors.append(
                    f"{source.name}：压缩包里没有找到 Mod 文件夹"
                    "（缺 mod.ini / overtone.mod.toml / model.glb）"
                )
                continue
            for src_root, relative in targets:
                _install_tree(src_root, relative, library, backups, stamp, report)
        finally:
            cleanup_work_dir(work_dir)
            startup_log.log(
                f"mod-installer: {source.name} 完成 installed={len(report.installed)} "
                f"replaced={len(report.replaced)} errors={len(report.errors)}"
            )
    return report
