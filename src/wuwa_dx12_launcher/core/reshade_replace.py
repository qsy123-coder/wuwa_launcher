from __future__ import annotations

import os
import shutil
from pathlib import Path

from .backup import BackupService
from .errors import AppError, ErrorCode
from .models import GamePaths
from .win32 import get_file_version_info, parse_version, set_readonly

MIN_RESHADE = (6, 8, 0, 0)


def validate_reshade_dll(path: Path | str) -> tuple[bool, str]:
    target = Path(path)
    if not target.is_file():
        return False, "文件不存在"
    info = get_file_version_info(target)
    product = info.get("ProductName") or info.get("FileDescription") or ""
    version_text = info.get("FileVersion") or info.get("ProductVersion") or ""
    if "reshade" not in product.lower():
        return False, "该 DLL 不是 ReShade"
    if parse_version(version_text) < MIN_RESHADE:
        return False, f"ReShade 版本过低：{version_text or '未知'}（需要 6.8.0+）"
    return True, f"ReShade {version_text}"


def replace_reshade_proxy(
    game: GamePaths,
    source: Path | str,
    backup: BackupService,
) -> Path:
    source_path = Path(source)
    ok, detail = validate_reshade_dll(source_path)
    if not ok:
        raise AppError(
            ErrorCode.RESHADE_TOO_OLD,
            detail,
            hint="选择 ReShade 6.8.0+ Full Add-on Support 的代理 DLL",
            context={"source": str(source_path)},
        )

    target = game.win64 / "dxgi.dll"
    backup.create([target], tag="reshade-replace")
    try:
        set_readonly(target, False)
        shutil.copy2(source_path, target)
        # copy2 preserves the source mtime; mark the target as newer than the
        # previous ReShade.log so the stale log is not mistaken for this build.
        os.utime(target, None)
    except OSError as exc:
        raise AppError(
            ErrorCode.PERMISSION_DENIED,
            "替换 dxgi.dll 失败",
            hint="关闭游戏后重试；备份仍保留，可手动恢复",
            detail=str(exc),
        ) from exc

    ok, detail = validate_reshade_dll(target)
    if not ok:
        raise AppError(
            ErrorCode.ADDON_INCOMPATIBLE,
            "替换后的 dxgi.dll 校验失败",
            hint="检查源文件是否完整",
            detail=detail,
        )
    return target
