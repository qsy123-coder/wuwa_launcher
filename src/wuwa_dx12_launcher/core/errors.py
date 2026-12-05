from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


class ErrorCode:
    GAME_NOT_FOUND = "E001"
    INVALID_GAME_ROOT = "E002"
    WWMI_NOT_FOUND = "E003"
    WWMI_PATH_TOO_LONG = "E004"
    RESHADE_NOT_FOUND = "E005"
    RESHADE_CONFLICT = "E006"
    RESHADE_TOO_OLD = "E007"
    ADDON_NOT_INSTALLED = "E008"
    DOWNLOAD_FAILED = "E009"
    GAME_RUNNING = "E010"
    TIER_NOT_INSTALLED = "E011"
    PERMISSION_DENIED = "E012"
    ENGINE_INI_READONLY = "E013"
    ADDON_INCOMPATIBLE = "E015"
    INVALID_ARCHIVE = "E016"
    NETWORK_ERROR = "E017"
    DISK_FULL = "E018"
    XXMI_NOT_FOUND = "E019"
    WWMI_CONFIG_WRITE_FAILED = "E020"
    GAME_START_TIMEOUT = "E021"
    CONFIG_ERROR = "E022"
    ELEVATION_REQUIRED = "E023"
    MODE_ASSET_MISSING = "E030"
    SWITCH_FAILED = "E031"
    INJECTION_FAILED = "E032"
    RESHADE_ADDON_FAILED = "E033"
    ADMIN_REQUIRED = "E034"
    MODE_VERIFY_FAILED = "E035"
    PROCESS_STOP_FAILED = "E036"
    LOADER_CONFIG_FAILED = "E037"
    XXMI_SIGN_FAILED = "E038"
    ASSET_PREPARE_FAILED = "E039"
    SMOOTH_MOTION_SWAPCHAIN = "E043"
    OVERTONE_PAYLOAD_MISSING = "E044"
    OVERTONE_LOG_MISSING = "E045"
    OVERTONE_MOD_PROFILE = "E046"
    OVERTONE_MOD_NOT_FOUND = "E047"
    OVERTONE_MOD_RENAME = "E048"
    ROLLBACK_FAILED = "E049"


@dataclass
class AppError(Exception):
    code: str
    message: str
    hint: str = ""
    detail: str = ""
    context: dict[str, Any] = field(default_factory=dict)

    def __str__(self) -> str:
        text = f"[{self.code}] {self.message}"
        if self.hint:
            text += f" 处理：{self.hint}"
        return text

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "hint": self.hint,
            "detail": self.detail,
            "context": self.context,
        }
