from __future__ import annotations

import time

import psutil

from .errors import AppError, ErrorCode

GAME_PROCESS = "client-win64-shipping.exe"
WRAPPER_PROCESS = "wuthering waves.exe"
XXMI_PROCESS = "xxmi launcher.exe"
DEFAULT_NAMES = (GAME_PROCESS, WRAPPER_PROCESS, XXMI_PROCESS)


class ProcessGuard:
    def __init__(self, names: tuple[str, ...] = DEFAULT_NAMES, timeout: float = 15.0) -> None:
        self.names = tuple(name.lower() for name in names)
        self.timeout = timeout

    def running(self) -> list[tuple[int, str]]:
        result: list[tuple[int, str]] = []
        for process in psutil.process_iter(["pid", "name"]):
            try:
                name = (process.info.get("name") or "").lower()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
            if name in self.names:
                result.append((int(process.info["pid"]), name))
        return result

    def stop(self) -> list[int]:
        stopped: list[int] = []
        for process in psutil.process_iter(["pid", "name"]):
            try:
                name = (process.info.get("name") or "").lower()
                if name not in self.names:
                    continue
                pid = int(process.info["pid"])
                process.terminate()
                try:
                    process.wait(timeout=5)
                except psutil.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=max(5.0, self.timeout - 5.0))
                stopped.append(pid)
            except psutil.TimeoutExpired as exc:
                raise AppError(
                    ErrorCode.PROCESS_STOP_FAILED,
                    f"{name}（PID {pid}）仍在退出，已暂停切换",
                    hint="请等待进程完全退出后重试",
                    detail=str(exc),
                ) from exc
            except (psutil.NoSuchProcess, psutil.ZombieProcess):
                continue
            except psutil.AccessDenied as exc:
                raise AppError(
                    ErrorCode.PROCESS_STOP_FAILED,
                    "结束游戏/XXMI 进程失败",
                    hint="以管理员身份运行启动器，或手动关闭游戏和 XXMI",
                    detail=str(exc),
                ) from exc
        return stopped

    def wait_stopped(self, timeout: float | None = None) -> bool:
        deadline = time.monotonic() + (timeout if timeout is not None else self.timeout)
        while time.monotonic() < deadline:
            if not self.running():
                return True
            time.sleep(0.5)
        return not self.running()
