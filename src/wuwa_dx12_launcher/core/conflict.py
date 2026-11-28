from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .backup import BackupService
from .errors import AppError, ErrorCode
from .models import GamePaths
from .win32 import get_file_version_info, set_readonly


@dataclass
class ConflictResult:
    moved: list[Path]
    backup_dir: Path | None


def _is_reshade(path: Path) -> bool:
    info = get_file_version_info(path)
    product = info.get("ProductName") or info.get("FileDescription") or ""
    return "reshade" in product.lower()


def find_conflict_files(game: GamePaths) -> list[Path]:
    """Non-ReShade DXGI/D3D12 proxies that block ReShade from using dxgi.dll."""
    files: list[Path] = []
    dxgi = game.win64 / "dxgi.dll"
    if dxgi.is_file():
        if _is_reshade(dxgi):
            return []
        files.append(dxgi)
    d3d12 = game.win64 / "d3d12.dll"
    if d3d12.is_file():
        files.append(d3d12)
    return files


def move_conflicts(game: GamePaths, backup: BackupService) -> ConflictResult:
    files = find_conflict_files(game)
    if not files:
        return ConflictResult(moved=[], backup_dir=None)

    destination = backup.create(files, tag="dxgi-conflict")
    if destination is None:
        raise AppError(
            ErrorCode.PERMISSION_DENIED,
            "无法备份 dxgi/d3d12 代理文件",
            hint="关闭游戏和占用进程后重试，或以管理员身份运行",
        )

    moved: list[Path] = []
    try:
        for path in files:
            set_readonly(path, False)
            path.unlink()
            moved.append(path)
    except OSError as exc:
        raise AppError(
            ErrorCode.PERMISSION_DENIED,
            "移走 dxgi/d3d12 代理文件失败",
            hint="关闭游戏和占用进程后重试；备份仍保留，可手动恢复",
            detail=f"{exc}（备份：{destination}）",
        ) from exc

    return ConflictResult(moved=moved, backup_dir=destination)
