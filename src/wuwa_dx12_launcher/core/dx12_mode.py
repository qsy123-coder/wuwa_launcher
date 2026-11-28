from __future__ import annotations

import time
from pathlib import Path
from typing import Callable

from .config import AppConfig
from .errors import AppError, ErrorCode
from .launcher import LaunchService
from .models import GamePaths
from .reshade_filters import ReshadeFilters


class Dx12Launcher:
    def __init__(
        self,
        config: AppConfig,
        game: GamePaths,
        launch_service: LaunchService,
    ) -> None:
        self.config = config
        self.game = game
        self.launch_service = launch_service
        self.reshade_log = self.game.win64 / "ReShade.log"

    def _read_new_log(self, offset: int) -> str:
        if not self.reshade_log.is_file():
            return ""
        try:
            size = self.reshade_log.stat().st_size
            start = offset if size >= offset else 0
            with self.reshade_log.open("rb") as handle:
                handle.seek(start)
                return handle.read().decode("utf-8", errors="ignore")
        except OSError:
            return ""

    def _wait_for_addon(self, offset: int, timeout: float = 45.0) -> str:
        deadline = time.monotonic() + timeout
        text = ""
        while time.monotonic() < deadline:
            text = self._read_new_log(offset)
            lowered = text.lower()
            if "limited add-on functionality" in lowered:
                raise AppError(
                    ErrorCode.RESHADE_ADDON_FAILED,
                    "当前 ReShade 构建只支持 limited add-on",
                    hint="换用 ReShade 6.8+ Full Add-on Support 构建",
                    detail=text[-2000:],
                )
            if "Loading add-on".lower() in lowered and "wwmi_dx12.addon64" in lowered:
                return text
            if 'Registered add-on "wwmi-dx12"'.lower() in lowered:
                return text
            time.sleep(0.5)
        raise AppError(
            ErrorCode.RESHADE_ADDON_FAILED,
            "WWMI-DX12 add-on 未在 ReShade.log 中出现",
            hint="检查 Win64 下的 ReShade/wwmi_dx12 文件",
            detail=text[-2000:],
        )

    def launch(
        self,
        tier: str,
        extra_args: str = "",
        on_status: Callable[[str], None] | None = None,
    ) -> dict[str, object]:
        applied = ReshadeFilters(self.config, self.game).apply_for_launch("dx12")
        if on_status and applied.get("applied"):
            preset = applied.get("preset")
            on_status(
                "ReShade 滤镜："
                + (str(preset).rsplit("\\", 1)[-1] if preset else "沿用当前预设")
            )

        offset = self.reshade_log.stat().st_size if self.reshade_log.is_file() else 0
        result = self.launch_service.launch_dx12(
            self.game,
            tier,
            extra_args,
            on_status=on_status,
        )
        if on_status:
            on_status("等待 ReShade 加载 wwmi_dx12.addon64 ...")
        log_text = self._wait_for_addon(offset)
        result = dict(result)
        result.update(
            {
                "mode": "dx12",
                "reshade_log": str(self.reshade_log),
                "log_tail": log_text[-2000:],
            }
        )
        return result
