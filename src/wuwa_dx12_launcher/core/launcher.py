from __future__ import annotations

import atexit
import ctypes
import os
import re
import shlex
import subprocess
import threading
import time
from ctypes import wintypes
from datetime import datetime
from pathlib import Path
from typing import Callable, TYPE_CHECKING

import psutil

from .diagnostics import get_logger
from .errors import AppError, ErrorCode
from .models import GamePaths

if TYPE_CHECKING:
    from .config import AppConfig
    from .deployer import Deployer

VALID_TIERS = {"uhd", "hd", "sd"}
GAME_PROCESS = "client-win64-shipping.exe"
WRAPPER_PROCESS = "wuthering waves.exe"
ERROR_CANCELLED = 1223


def split_extra_args(text: str) -> list[str]:
    if not text or not text.strip():
        return []
    try:
        tokens = shlex.split(text, posix=False)
    except ValueError:
        tokens = text.split()
    cleaned: list[str] = []
    for token in tokens:
        if len(token) >= 2 and token[0] == token[-1] == '"':
            token = token[1:-1]
        if token:
            cleaned.append(token)
    return cleaned


def build_dx12_args(tier: str, extra_args: str = "") -> list[str]:
    normalized = tier.lower().strip()
    if normalized not in VALID_TIERS:
        raise AppError(
            ErrorCode.TIER_NOT_INSTALLED,
            f"未知画质档位：{tier}",
            hint="选择 UHD、HD 或 SD",
        )
    tokens = split_extra_args(extra_args)
    filtered = [
        token
        for token in tokens
        if not re.match(
            r"^-(?:dx11|dx12|d3d11|d3d12|krqlv)(?:=|$)", token, re.IGNORECASE
        )
    ]
    return [f"-krqlv={normalized}", "-dx12", *filtered]


def shell_execute_runas(exe: Path | str, arguments: list[str], cwd: Path | str) -> int:
    """Launch the game through UAC.

    Both Wuthering Waves.exe and Client-Win64-Shipping.exe carry a
    requireAdministrator manifest, so CreateProcess from a non-elevated
    launcher fails with WinError 740. ShellExecuteW's runas verb is the
    supported path and is what XXMI-style launchers rely on.
    """
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    shell32.ShellExecuteW.argtypes = [
        wintypes.HWND,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        ctypes.c_int,
    ]
    shell32.ShellExecuteW.restype = ctypes.c_void_p
    params = subprocess.list2cmdline(arguments)
    result = shell32.ShellExecuteW(
        None,
        "runas",
        str(exe),
        params,
        str(cwd),
        1,
    )
    return int(result) if result else 0


class LaunchService:
    def __init__(self, config: "AppConfig", deployer: "Deployer") -> None:
        self.config = config
        self.deployer = deployer
        self._readonly_lock = threading.Lock()

    @staticmethod
    def _process_names() -> dict[str, str]:
        result: dict[str, str] = {}
        for process in psutil.process_iter(["name"]):
            try:
                name = (process.info.get("name") or "").lower()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
            if name:
                result[name] = name
        return result

    @classmethod
    def is_game_running(cls) -> tuple[bool, str]:
        names = cls._process_names()
        for candidate in (GAME_PROCESS, WRAPPER_PROCESS):
            if candidate in names:
                return True, candidate
        return False, ""

    @classmethod
    def is_shipping_running(cls) -> bool:
        return GAME_PROCESS in cls._process_names()

    def _clear_readonly_safe(self, game: GamePaths) -> None:
        with self._readonly_lock:
            try:
                self.deployer.clear_engine_readonly(game)
            except Exception:
                pass

    def launch_dx12(
        self,
        game: GamePaths,
        tier: str,
        extra_args: str = "",
        on_status: Callable[[str], None] | None = None,
        timeout: float = 180.0,
    ) -> dict[str, object]:
        running, process_name = self.is_game_running()
        if running:
            raise AppError(
                ErrorCode.GAME_RUNNING,
                f"游戏正在运行（{process_name}）",
                hint="关闭游戏后再启动",
            )

        self.deployer.write_engine_cvars(game)
        arguments = [str(game.exe), *build_dx12_args(tier, extra_args)]
        if on_status:
            on_status("正在请求管理员权限启动游戏（UAC）...")
        try:
            result = shell_execute_runas(game.exe, arguments[1:], game.root)
            get_logger().info(
                "ShellExecuteW runas exe=%s args=%s result=%s last_error=%s",
                game.exe,
                arguments[1:],
                result,
                ctypes.get_last_error(),
            )
        except OSError as exc:
            self._clear_readonly_safe(game)
            raise AppError(
                ErrorCode.GAME_NOT_FOUND,
                "启动游戏失败",
                hint="检查游戏目录和启动参数",
                detail=str(exc),
            ) from exc

        if result <= 32:
            last_error = ctypes.get_last_error()
            get_logger().error(
                "ShellExecuteW runas failed result=%s last_error=%s args=%s",
                result,
                last_error,
                arguments,
            )
            self._clear_readonly_safe(game)
            if last_error in (ERROR_CANCELLED, 5) or result == 5:
                raise AppError(
                    ErrorCode.ELEVATION_REQUIRED,
                    "启动游戏需要管理员权限，UAC 已取消",
                    hint="再次点击“启动游戏”，并在 UAC 弹窗中选择“是”",
                    detail=f"ShellExecuteW={result} last_error={last_error}",
                )
            raise AppError(
                ErrorCode.GAME_NOT_FOUND,
                "启动游戏失败",
                hint="检查游戏目录、权限和启动参数",
                detail=f"ShellExecuteW={result} last_error={last_error} arguments={arguments}",
            )

        if on_status:
            on_status("已请求启动，等待游戏进程 ...")
        launch_started = time.monotonic()
        deadline = launch_started + timeout
        wrapper_seen = False
        wrapper_gone_at: float | None = None
        started = False
        while time.monotonic() < deadline:
            names = self._process_names()
            if GAME_PROCESS in names:
                started = True
                break
            if WRAPPER_PROCESS in names:
                wrapper_seen = True
                wrapper_gone_at = None
            elif wrapper_seen:
                if wrapper_gone_at is None:
                    wrapper_gone_at = time.monotonic()
                elif time.monotonic() - wrapper_gone_at > 20.0:
                    break
            elif time.monotonic() - launch_started > 90.0:
                break
            time.sleep(1.0)

        if not started:
            self._clear_readonly_safe(game)
            raise AppError(
                ErrorCode.GAME_START_TIMEOUT,
                "游戏未在限定时间内启动",
                hint="确认 UAC 已允许；也可先用官方启动器启动一次，确认游戏本身可启动",
                detail=f"ShellExecuteW={result} arguments={arguments}",
            )

        timer = threading.Timer(60.0, self._clear_readonly_safe, args=(game,))
        timer.daemon = True
        timer.start()
        atexit.register(self._clear_readonly_safe, game)

        pid = None
        for process in psutil.process_iter(["name", "pid"]):
            try:
                if (process.info.get("name") or "").lower() == GAME_PROCESS:
                    pid = process.info.get("pid")
                    break
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue

        self.config.last_game_launch = datetime.now().isoformat(timespec="seconds")
        if on_status:
            on_status("游戏已启动，Engine.ini 将在 60 秒后恢复可写")
        return {
            "pid": pid,
            "arguments": arguments,
            "cwd": str(game.root),
        }

    def launch_dx11_bridge(self, xxmi_exe: Path | None) -> dict[str, object]:
        if xxmi_exe is None or not Path(xxmi_exe).is_file():
            raise AppError(
                ErrorCode.XXMI_NOT_FOUND,
                "未找到 XXMI Launcher",
                hint="在设置中指定 XXMI Launcher.exe，或先用 XXMI 安装 WWMI",
            )
        path = Path(xxmi_exe)
        try:
            process = subprocess.Popen(
                [str(path)], cwd=str(path.parent), close_fds=True
            )
        except OSError as exc:
            raise AppError(
                ErrorCode.XXMI_NOT_FOUND,
                "启动 XXMI Launcher 失败",
                hint="检查路径和文件权限",
                detail=str(exc),
            ) from exc
        return {"pid": process.pid, "exe": str(path)}

    @staticmethod
    def open_path(path: Path | str) -> None:
        target = Path(path)
        if not target.exists():
            raise AppError(
                ErrorCode.GAME_NOT_FOUND,
                f"路径不存在：{target}",
                hint="检查目录是否被移动或删除",
            )
        os.startfile(str(target))  # type: ignore[attr-defined]

    @staticmethod
    def open_folder(path: Path | str) -> None:
        """Open Explorer at the file's folder with the file selected."""
        target = Path(path)
        if target.is_file():
            try:
                subprocess.Popen(
                    ["explorer", f"/select,{target}"],
                    close_fds=True,
                )
                return
            except OSError:
                folder = target.parent
        elif target.is_dir():
            folder = target
        else:
            raise AppError(
                ErrorCode.GAME_NOT_FOUND,
                f"路径不存在：{target}",
                hint="检查目录是否被移动或删除",
            )
        os.startfile(str(folder))  # type: ignore[attr-defined]
