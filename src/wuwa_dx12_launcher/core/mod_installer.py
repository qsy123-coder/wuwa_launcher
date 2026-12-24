"""Install Mods dragged onto the launcher (folder / zip / exe archives).

Extracted trees are reduced to Mod roots with the same rules Timbre/Overtone
use (``mod.ini`` / any root ``*.ini`` / ``overtone.mod.toml`` / ``model.glb``).
``.zip`` uses Python's zipfile; ``.exe`` (self-extracting archives, NSIS/7z
installers) and other archives use 7-Zip when Python cannot open them as zip.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Callable

from . import startup_log

_NON_MOD_INI = {"d3dx.ini", "d3dx_user.ini", "desktop.ini"}
_ARCHIVE_SUFFIXES = {".zip", ".7z", ".rar", ".tar", ".gz", ".tgz", ".xz", ".bz2"}
_EXE_SUFFIXES = {".exe"}
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


@dataclass
class InstallReport:
    installed: list[str] = field(default_factory=list)
    replaced: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    described: dict[str, object] = field(default_factory=dict)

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
            "summary": self.summary(),
        }


def find_7z() -> Path | None:
    """Locate a 7-Zip command-line extractor for exe/7z/rar archives."""
    for name in ("7z", "7za", "7zG"):
        found = shutil.which(name)
        if found:
            candidate = Path(found)
            if candidate.is_file():
                return candidate
    roots: list[Path] = []
    for env in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"):
        value = os.environ.get(env)
        if value:
            roots.append(Path(value))
    local = os.environ.get("LOCALAPPDATA")
    if local:
        roots.append(Path(local) / "Programs")
    roots.extend([Path(r"C:\Program Files"), Path(r"C:\Program Files (x86)")])
    seen: set[str] = set()
    for root in roots:
        key = str(root).lower()
        if key in seen:
            continue
        seen.add(key)
        for name in ("7z.exe", "7za.exe", "7zG.exe"):
            candidate = root / "7-Zip" / name
            if candidate.is_file():
                return candidate
    return None


def _is_mod_dir(path: Path) -> bool:
    try:
        if not path.is_dir():
            return False
        if (path / "overtone.mod.toml").is_file() or (path / "model.glb").is_file():
            return True
        for ini in path.glob("*.ini"):
            if ini.is_file() and ini.name.lower() not in _NON_MOD_INI:
                return True
    except OSError:
        return False
    return False


def _safe_extract_zip(archive: Path, dest: Path) -> bool:
    try:
        with zipfile.ZipFile(archive) as zf:
            for info in zf.infolist():
                name = info.filename
                if not name:
                    continue
                pure = PurePosixPath(name.replace("\\", "/"))
                if pure.is_absolute() or ".." in pure.parts:
                    raise ValueError(f"unsafe zip entry: {name}")
            zf.extractall(dest)
        return True
    except (zipfile.BadZipFile, OSError, ValueError):
        return False


def _extract_with_7z(archive: Path, dest: Path) -> bool:
    exe = find_7z()
    if exe is None:
        return False
    dest.mkdir(parents=True, exist_ok=True)
    try:
        result = subprocess.run(
            [str(exe), "x", "-y", f"-o{dest}", str(archive)],
            capture_output=True,
            timeout=300,
            creationflags=_CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    if result.returncode != 0:
        return False
    try:
        return any(dest.rglob("*"))
    except OSError:
        return False


def _extract_archive(archive: Path, dest: Path) -> str:
    """Extract *archive* to *dest*; returns an error string or ''."""
    suffix = archive.suffix.lower()
    dest.mkdir(parents=True, exist_ok=True)
    if suffix in (".zip", ".exe"):
        if _safe_extract_zip(archive, dest):
            # A .exe that happens to be a plain zip works with zipfile too.
            return ""
        if suffix == ".exe" and _extract_with_7z(archive, dest):
            return ""
        if suffix == ".zip" and _extract_with_7z(archive, dest):
            return ""
        if suffix == ".exe":
            if find_7z() is None:
                return f"{archive.name}：需要 7-Zip 才能解压 exe 安装包（未找到 7z.exe）"
            return f"{archive.name}：无法解压（不是有效的压缩包或安装包）"
        return f"{archive.name}：无法解压（压缩包损坏或需要密码）"
    if suffix in _ARCHIVE_SUFFIXES:
        if _extract_with_7z(archive, dest):
            return ""
        if find_7z() is None:
            return f"{archive.name}：需要 7-Zip 才能解压 {suffix} 文件（未找到 7z.exe）"
        return f"{archive.name}：无法解压"
    return f"{archive.name}：不支持的文件类型 {suffix or '(无扩展名)'}"


def _normalized_relative(parts: tuple[str, ...]) -> tuple[str, ...]:
    """Drop a leading wrapper + ``Mods`` folder from an archive path."""
    lowered = [part.lower() for part in parts]
    if "mods" in lowered:
        index = lowered.index("mods")
        parts = parts[index + 1 :]
    cleaned = tuple(part for part in parts if part not in ("", "."))
    return cleaned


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
    if any(part in ("", ".", "..") for part in relative.parts):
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
            root = backup_root if backup_root is not None else library_root / ".mod_install_backups"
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
            on_status(f"正在安装 {source.name} ...")
        if source.is_dir():
            try:
                if _inside(library, source) or _inside(source, library):
                    report.errors.append(f"{source.name}：不能安装 Mod 库或其上层目录本身")
                    continue
            except OSError:
                pass
            targets = _collect_targets(source, source.name)
            if not targets:
                report.errors.append(
                    f"{source.name}：没有找到 Mod 文件夹（缺 mod.ini / overtone.mod.toml / model.glb）"
                )
                continue
            for src_root, relative in targets:
                _install_tree(src_root, relative, library, backups, stamp, report)
            continue
        suffix = source.suffix.lower()
        if suffix not in _ARCHIVE_SUFFIXES and suffix not in _EXE_SUFFIXES:
            report.skipped.append(f"{source.name}（不支持的文件类型）")
            continue
        temp_dir = Path(
            tempfile.mkdtemp(prefix="wuwa-mod-install-")
        )
        try:
            error = _extract_archive(source, temp_dir)
            if error:
                report.errors.append(error)
                continue
            targets = _collect_targets(temp_dir, source.stem)
            if not targets:
                report.errors.append(
                    f"{source.name}：压缩包里没有找到 Mod 文件夹（缺 mod.ini / overtone.mod.toml / model.glb）"
                )
                continue
            for src_root, relative in targets:
                _install_tree(src_root, relative, library, backups, stamp, report)
        finally:
            try:
                shutil.rmtree(temp_dir, ignore_errors=True)
            except OSError:
                pass
        startup_log.log(
            f"mod-installer: {source.name} 完成 installed={len(report.installed)} "
            f"replaced={len(report.replaced)} errors={len(report.errors)}"
        )
    return report
