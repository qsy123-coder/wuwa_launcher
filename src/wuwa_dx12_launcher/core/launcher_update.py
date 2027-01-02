"""Launcher patch auto-update against the isolated WuWa server.

The server publishes ``v1/launcher/latest`` describing per-executable patch
zip files.  ``check_for_update`` compares the manifest version with the
running launcher version; ``install_patch`` downloads the zip, verifies both
zip and exe SHA-256, replaces the current exe (renaming the running one to
``.old`` first) and lets the UI restart the new executable.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urljoin

from . import remote_http, startup_log
from .errors import AppError, ErrorCode

CLIENT_TOKEN = "wuwa-launcher-v1"
KNOWN_EXECUTABLES = ("WuWaLauncher-Standard.exe", "WuWaLauncher.exe")
MAX_PATCH_BYTES = 200 * 1024 * 1024
MAX_EXE_BYTES = 200 * 1024 * 1024
_PROGRESS_CHUNK = 1024 * 1024


class UpdateCheckError(RuntimeError):
    pass


@dataclass
class LauncherUpdateInfo:
    version: str
    notes: str
    url: str
    sha256: str
    size: int
    exe_sha256: str = ""
    exe_name: str = "WuWaLauncher-Standard.exe"


def parse_version(text: object) -> tuple[int, ...]:
    raw = str(text or "").strip().lower()
    if raw.startswith("v"):
        raw = raw[1:]
    raw = raw.split("-", 1)[0].split("+", 1)[0]
    parts = [int(item) for item in re.findall(r"\d+", raw)]
    return tuple(parts) if parts else (0,)


def is_newer_version(candidate: object, current: object) -> bool:
    left = parse_version(candidate)
    right = parse_version(current)
    width = max(len(left), len(right))
    left += (0,) * (width - len(left))
    right += (0,) * (width - len(right))
    return left > right


def launcher_executable_path() -> Path | None:
    """The running shipped launcher exe, or None in a source checkout."""
    for raw in (
        sys.argv[0] if sys.argv else "",
        sys.executable,
    ):
        if not raw:
            continue
        try:
            candidate = Path(raw).resolve()
        except OSError:
            continue
        if (
            candidate.is_file()
            and candidate.suffix.lower() == ".exe"
            and candidate.name.lower() in {name.lower() for name in KNOWN_EXECUTABLES}
        ):
            return candidate
    return None


def _resolve_url(base_url: str, raw_url: str) -> str:
    text = str(raw_url or "").strip()
    if not text:
        return ""
    if text.lower().startswith(("http://", "https://")):
        return text
    base = remote_http.normalize_base_url(base_url)
    return urljoin(base, text.lstrip("/"))


def fetch_latest_manifest(
    base_url: str, *, timeout: tuple[float, float] = (3.5, 8.0)
) -> dict[str, Any]:
    base = remote_http.normalize_base_url(base_url)
    if not base:
        raise UpdateCheckError("未配置更新服务器地址")
    url = base + "v1/launcher/latest"
    response = None
    try:
        for attempt in range(2):
            try:
                response = remote_http.request(
                    "GET", url,
                    headers={"User-Agent": "WuWaLauncher/update-check"},
                    timeout=timeout, proxy_first=bool(attempt),
                )
            except Exception:
                if attempt:
                    raise
            else:
                if attempt or int(response.status_code) not in {408, 429, 500, 502, 503, 504}:
                    break
                remote_http.close_response(response)
                response = None
            time.sleep(0.5)
        if int(response.status_code) != 200:
            raise UpdateCheckError(f"HTTP {response.status_code}")
        try:
            data = response.json()
        except ValueError as exc:
            raise UpdateCheckError("更新清单不是合法 JSON") from exc
        if not isinstance(data, dict):
            raise UpdateCheckError("更新清单格式错误")
        return data
    except UpdateCheckError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise UpdateCheckError(f"{type(exc).__name__}: {str(exc)[:160]}") from exc
    finally:
        if response is not None:
            remote_http.close_response(response)


def _variant_for(
    manifest: dict[str, Any], base_url: str, exe_name: str
) -> LauncherUpdateInfo | None:
    variants = manifest.get("variants")
    if not isinstance(variants, dict):
        return None
    wanted = str(exe_name or "").strip().lower()
    entry: dict[str, Any] | None = None
    for key, value in variants.items():
        if str(key).strip().lower() == wanted and isinstance(value, dict):
            entry = value
            break
    if entry is None:
        return None
    url = _resolve_url(base_url, str(entry.get("url") or ""))
    if not url:
        return None
    version = str(manifest.get("version") or "").strip()
    if not version:
        return None
    try:
        size = int(entry.get("size") or 0)
    except (TypeError, ValueError):
        size = 0
    return LauncherUpdateInfo(
        version=version,
        notes=str(manifest.get("notes") or ""),
        url=url,
        sha256=str(entry.get("sha256") or "").strip().lower(),
        size=max(0, size),
        exe_sha256=str(entry.get("exe_sha256") or "").strip().lower(),
        exe_name=str(entry.get("exe_name") or exe_name or KNOWN_EXECUTABLES[0]),
    )


def check_for_update(
    base_url: str,
    current_version: str,
    exe_name: str,
    *,
    timeout: tuple[float, float] = (3.5, 8.0),
) -> LauncherUpdateInfo | None:
    manifest = fetch_latest_manifest(base_url, timeout=timeout)
    version = str(manifest.get("version") or "").strip()
    if not version or not is_newer_version(version, current_version):
        return None
    info = _variant_for(manifest, base_url, exe_name)
    if info is None:
        startup_log.log(
            f"launcher-update: 清单 {version} 没有 {exe_name} 的补丁条目",
            "WARNING",
        )
        return None
    if not is_newer_version(info.version, current_version):
        return None
    return info


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest().lower()


def download_patch(
    info: LauncherUpdateInfo,
    dest: Path,
    *,
    progress: Callable[[int, int, str], None] | None = None,
    timeout: tuple[float, float] = (5.0, 20.0),
) -> Path:
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    temp = dest.with_suffix(dest.suffix + ".part")
    if info.size > MAX_PATCH_BYTES:
        raise AppError(
            ErrorCode.DOWNLOAD_FAILED,
            "启动器补丁过大",
            hint="确认更新清单来源是否正确",
            detail=f"size={info.size}",
        )
    from .update_network import receive_response, sha256_file

    if not re.fullmatch("[0-9a-fA-F]{64}", info.sha256 or ""):
        raise AppError(ErrorCode.DOWNLOAD_FAILED, "补丁清单缺少校验值")
    expected = info.sha256.lower()
    for attempt in range(3):
        response = None
        try:
            offset = temp.stat().st_size if temp.is_file() else 0
            if not info.size or offset > info.size:
                offset = 0
            headers = {"User-Agent": "WuWaLauncher/patch-update",
                       "Accept-Encoding": "identity"}
            if offset:
                headers["Range"] = f"bytes={offset}-"
            message = "正在下载启动器补丁 ..."
            if attempt:
                message = f"正在重试启动器补丁（{attempt}/2）..."
            if progress:
                progress(offset, info.size, message)
            if not info.size or offset < info.size:
                response = remote_http.request(
                    "GET", info.url, headers=headers, timeout=timeout, stream=True,
                    **({"proxy_first": True} if attempt == 1 else {}),
                )
                total = info.size or int(response.headers.get("Content-Length") or 0)
                receive_response(
                    response, temp, offset, total, MAX_PATCH_BYTES,
                    lambda n: progress(n, total, message) if progress else None,
                )
            if sha256_file(temp) != expected:
                temp.unlink(missing_ok=True)
                raise ValueError("补丁 SHA-256 不匹配")
            os.replace(temp, dest)
            return dest
        except Exception as exc:
            startup_log.log(f"launcher-update: 第 {attempt + 1} 次补丁下载失败: {exc}", "WARNING")
            if attempt == 2:
                raise AppError(
                    ErrorCode.DOWNLOAD_FAILED,
                    "启动器补丁下载或校验失败",
                    hint="请检查网络和磁盘空间后重试。",
                    detail=f"{type(exc).__name__}: {str(exc)[:200]}",
                ) from exc
        finally:
            if response is not None:
                remote_http.close_response(response)
        time.sleep(0.5 * (attempt + 1))


def extract_patch_exe(
    zip_path: Path, exe_name: str, out_dir: Path
) -> Path:
    exe_name = Path(str(exe_name)).name
    if not exe_name.lower().endswith(".exe"):
        raise AppError(
            ErrorCode.INVALID_ARCHIVE,
            "启动器补丁文件名无效",
            hint="重新下载启动器补丁",
            detail=exe_name,
        )
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(zip_path) as zf:
            member = None
            for item in zf.infolist():
                name = item.filename.replace("\\", "/")
                if (
                    name.startswith("/")
                    or ".." in Path(name).parts
                    or ((item.external_attr >> 16) & 0o170000) == 0o120000
                ):
                    raise AppError(
                        ErrorCode.INVALID_ARCHIVE,
                        "启动器补丁包含非法路径",
                        hint="重新下载启动器补丁",
                    )
                if item.is_dir():
                    continue
                if Path(name).name.lower() == exe_name.lower():
                    member = item
            if member is None:
                raise AppError(
                    ErrorCode.INVALID_ARCHIVE,
                    f"启动器补丁缺少 {exe_name}",
                    hint="确认已发布对应版本的补丁包",
                )
            if member.file_size > MAX_EXE_BYTES:
                raise AppError(
                    ErrorCode.INVALID_ARCHIVE,
                    "启动器补丁中的 exe 过大",
                    hint="重新下载启动器补丁",
                )
            target = out_dir / exe_name
            with zf.open(member) as src, target.open("wb") as dst:
                shutil.copyfileobj(src, dst, length=1024 * 1024)
            return target
    except AppError:
        raise
    except (OSError, zipfile.BadZipFile) as exc:
        raise AppError(
            ErrorCode.INVALID_ARCHIVE,
            "启动器补丁解包失败",
            hint="重新下载启动器补丁",
            detail=f"{type(exc).__name__}: {exc}",
        ) from exc


def verify_staged_exe(staged: Path, expected_sha256: str) -> None:
    if not expected_sha256:
        return
    actual = _sha256_file(Path(staged))
    if actual != str(expected_sha256).lower():
        raise AppError(
            ErrorCode.DOWNLOAD_FAILED,
            "启动器补丁 exe 校验失败",
            hint="重新下载补丁再试",
            detail=f"expected={expected_sha256} actual={actual}",
        )


def replace_executable(
    target_exe: Path, staged_exe: Path, *, expected_sha256: str = ""
) -> Path:
    """Replace *target_exe* with *staged_exe*; return the .old backup path."""
    target = Path(target_exe).resolve()
    staged = Path(staged_exe).resolve()
    if not target.is_file():
        raise AppError(
            ErrorCode.CONFIG_ERROR,
            f"找不到当前启动器：{target}",
            hint="从便携目录重新打开启动器后再更新",
        )
    if not staged.is_file():
        raise AppError(
            ErrorCode.INVALID_ARCHIVE,
            "启动器补丁 exe 缺失",
            hint="重新下载启动器补丁",
        )
    verify_staged_exe(staged, expected_sha256)
    parent = target.parent
    try:
        parent.mkdir(parents=True, exist_ok=True)
        temp = parent / f".{target.name}.new-{os.getpid()}"
        shutil.copy2(staged, temp)
    except OSError as exc:
        raise AppError(
            ErrorCode.DOWNLOAD_FAILED,
            "无法写入启动器目录",
            hint="把启动器移到可写目录（如桌面）后再更新",
            detail=f"{parent}: {exc}",
        ) from exc
    backup = parent / f"{target.name}.old"
    if backup.exists():
        try:
            backup.unlink()
        except OSError:
            backup = parent / f"{target.name}.old-{os.getpid()}"
    try:
        os.replace(target, backup)
    except OSError as exc:
        try:
            temp.unlink()
        except OSError:
            pass
        raise AppError(
            ErrorCode.DOWNLOAD_FAILED,
            "无法替换正在运行的启动器",
            hint="关闭其它占用该 exe 的程序后重试",
            detail=f"{target}: {exc}",
        ) from exc
    try:
        os.replace(temp, target)
    except OSError as exc:
        try:
            if backup.is_file() and not target.is_file():
                os.replace(backup, target)
        except OSError:
            pass
        try:
            temp.unlink()
        except OSError:
            pass
        raise AppError(
            ErrorCode.DOWNLOAD_FAILED,
            "启动器替换失败，已回滚",
            hint="检查杀毒软件或目录权限后重试",
            detail=f"{target}: {exc}",
        ) from exc
    return backup


_SAFE_EXE_NAME = re.compile(r"^[A-Za-z0-9._-]+$")


def _swap_script_text(exe_name: str) -> str:
    """ASCII batch helper: wait for the running exe to exit, swap, restart."""
    if not _SAFE_EXE_NAME.match(exe_name):
        raise AppError(
            ErrorCode.CONFIG_ERROR,
            "启动器文件名包含不支持的字符",
            hint="把启动器重命名为 WuWaLauncher-Standard.exe 后再更新",
            detail=exe_name,
        )
    lines = [
        "@echo off",
        "setlocal EnableDelayedExpansion",
        'cd /d "%~dp0"',
        f'set "TARGET={exe_name}"',
        'set "NEW=%TARGET%.new"',
        'set "OLD=%TARGET%.old"',
        "set tries=0",
        ":retry",
        'if exist "%OLD%" del /f /q "%OLD%" >nul 2>&1',
        'move /y "%TARGET%" "%OLD%" >nul 2>&1',
        "if not errorlevel 1 goto swapped",
        "set /a tries+=1",
        "if !tries! geq 30 goto restore",
        "ping -n 2 127.0.0.1 >nul",
        "goto retry",
        ":swapped",
        'move /y "%NEW%" "%TARGET%" >nul 2>&1',
        "if errorlevel 1 goto restore",
        'start "" "%TARGET%" --gui',
        "goto done",
        ":restore",
        'if not exist "%TARGET%" if exist "%OLD%" move /y "%OLD%" "%TARGET%" >nul 2>&1',
        'if exist "%TARGET%" start "" "%TARGET%" --gui',
        ":done",
        '(goto) 2>nul & del /f /q "%~f0" >nul 2>&1',
        "",
    ]
    return "\r\n".join(lines)


def install_patch(
    info: LauncherUpdateInfo,
    *,
    target_exe: Path | str | None = None,
    progress: Callable[[int, int, str], None] | None = None,
) -> dict[str, object]:
    """Download + verify the patch and stage a deferred swap for the running exe.

    Windows keeps the running image locked (sharing violation on rename), so
    the swap is performed by a tiny detached batch helper after this process
    exits.  Returns the pending exe and helper script paths for the UI to
    launch before closing.
    """
    target = Path(target_exe) if target_exe else launcher_executable_path()
    if target is None or not target.is_file():
        raise AppError(
            ErrorCode.CONFIG_ERROR,
            "当前不是便携版启动器，无法自动替换补丁",
            hint="只有打包后的 WuWaLauncher-Standard.exe 支持自动更新",
        )
    if progress:
        progress(0, max(1, info.size), "正在准备启动器补丁 ...")
    work = Path(tempfile.mkdtemp(prefix="wuwa-launcher-patch-"))
    try:
        # Keep partial bytes across restarts; never mix two release hashes.
        key = hashlib.sha256(info.sha256.encode("ascii")).hexdigest()
        archive = target.parent / "data" / "updates" / (key + ".zip")
        zip_path = download_patch(info, archive, progress=progress)
        if progress:
            progress(info.size, max(1, info.size), "正在解包启动器补丁 ...")
        exe_name = info.exe_name or target.name
        staged = extract_patch_exe(zip_path, exe_name, work / "extracted")
        try:
            zip_path.unlink(missing_ok=True)
        except OSError:
            pass
        verify_staged_exe(staged, info.exe_sha256)
        pending = target.with_name(target.name + ".new")
        try:
            shutil.copy2(staged, pending)
        except OSError as exc:
            raise AppError(
                ErrorCode.DOWNLOAD_FAILED,
                "无法写入启动器目录里的补丁文件",
                hint="把启动器移到可写目录（如桌面）后再更新",
                detail=f"{pending}: {exc}",
            ) from exc
        verify_staged_exe(pending, info.exe_sha256)
        script = target.parent / f".wuwa-update-{os.getpid()}.cmd"
        try:
            script.write_bytes(_swap_script_text(target.name).encode("ascii"))
        except OSError as exc:
            try:
                pending.unlink()
            except OSError:
                pass
            raise AppError(
                ErrorCode.DOWNLOAD_FAILED,
                "无法创建启动器替换脚本",
                hint="检查启动器目录权限后重试",
                detail=f"{script}: {exc}",
            ) from exc
        startup_log.log(
            f"launcher-update: 补丁已就绪 version={info.version} "
            f"exe={target} pending={pending.name} script={script.name}"
        )
        return {
            "version": info.version,
            "exe": str(target),
            "pending": str(pending),
            "swap_script": str(script),
            "backup": str(target.with_name(target.name + ".old")),
            "size": info.size,
            "deferred": True,
        }
    finally:
        shutil.rmtree(work, ignore_errors=True)


def schedule_swap_script(script_path: Path | str) -> int:
    """Start the detached batch helper that swaps the exe after we exit."""
    script = Path(script_path)
    if not script.is_file():
        raise AppError(
            ErrorCode.DOWNLOAD_FAILED,
            "启动器替换脚本不存在",
            hint="重新检查更新后再试",
            detail=str(script),
        )
    kwargs: dict[str, Any] = {
        "cwd": str(script.parent),
        "close_fds": True,
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }
    if os.name == "nt":
        kwargs["creationflags"] = (
            getattr(subprocess, "DETACHED_PROCESS", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        )
    process = subprocess.Popen(["cmd.exe", "/c", str(script)], **kwargs)
    return int(process.pid)


def cleanup_old_executable(exe: Path | str | None = None) -> None:
    target = Path(exe) if exe else launcher_executable_path()
    if target is None:
        return
    patterns = (
        target.name + ".old*",
        target.name + ".new",
        ".wuwa-update-*.cmd",
    )
    try:
        for pattern in patterns:
            for item in target.parent.glob(pattern):
                if not item.is_file():
                    continue
                try:
                    item.unlink()
                except OSError:
                    pass
    except OSError:
        pass


def restart_launcher(
    exe_path: Path | str | None = None, *, extra_args: list[str] | None = None
) -> int:
    target = Path(exe_path) if exe_path else launcher_executable_path()
    if target is None or not target.is_file():
        raise AppError(
            ErrorCode.CONFIG_ERROR,
            "找不到要重启的启动器",
        )
    args = [str(target), *(extra_args if extra_args is not None else ["--gui"])]
    kwargs: dict[str, Any] = {
        "cwd": str(target.parent),
        "close_fds": True,
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    process = subprocess.Popen(args, **kwargs)
    return int(process.pid)
