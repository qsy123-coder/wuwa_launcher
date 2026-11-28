from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .errors import AppError


def _path_text(value: Path | None) -> str:
    return str(value) if value is not None else ""


@dataclass
class GamePaths:
    root: Path
    exe: Path
    win64: Path
    engine_ini: Path
    user_engine_ini: Path
    content_dir: Path

    def to_dict(self) -> dict[str, str]:
        return {
            "root": _path_text(self.root),
            "exe": _path_text(self.exe),
            "win64": _path_text(self.win64),
            "engine_ini": _path_text(self.engine_ini),
            "user_engine_ini": _path_text(self.user_engine_ini),
            "content_dir": _path_text(self.content_dir),
        }


@dataclass
class WwmiInfo:
    path: Path | None = None
    version: str = ""
    ok: bool = False
    source: str = ""
    issue: AppError | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": _path_text(self.path),
            "version": self.version,
            "ok": self.ok,
            "source": self.source,
            "issue": self.issue.as_dict() if self.issue else None,
        }


@dataclass
class ReshadeInfo:
    dll: Path | None = None
    product_name: str = ""
    version_text: str = ""
    version: tuple[int, int, int, int] = (0, 0, 0, 0)
    addon_dir: Path | None = None
    ini_path: Path | None = None
    ok: bool = False
    issue: AppError | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "dll": _path_text(self.dll),
            "product_name": self.product_name,
            "version_text": self.version_text,
            "version": list(self.version),
            "addon_dir": _path_text(self.addon_dir),
            "ini_path": _path_text(self.ini_path),
            "ok": self.ok,
            "issue": self.issue.as_dict() if self.issue else None,
        }


@dataclass
class AddonInfo:
    path: Path | None = None
    version: str = ""
    win64_path: Path | None = None
    addon_dir_path: Path | None = None
    runtime_dir: Path | None = None
    ok: bool = False
    runtime_ok: bool = False
    build_supported: bool | None = None
    log_status: str = ""
    log_detail: str = ""
    issue: AppError | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": _path_text(self.path),
            "version": self.version,
            "win64_path": _path_text(self.win64_path),
            "addon_dir_path": _path_text(self.addon_dir_path),
            "runtime_dir": _path_text(self.runtime_dir),
            "ok": self.ok,
            "runtime_ok": self.runtime_ok,
            "build_supported": self.build_supported,
            "log_status": self.log_status,
            "log_detail": self.log_detail,
            "issue": self.issue.as_dict() if self.issue else None,
        }


@dataclass
class TierInfo:
    name: str
    label: str
    path: Path
    installed: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "label": self.label,
            "path": _path_text(self.path),
            "installed": self.installed,
        }


@dataclass
class EnvironmentReport:
    game: GamePaths | None = None
    wwmi: WwmiInfo = field(default_factory=WwmiInfo)
    reshade: ReshadeInfo = field(default_factory=ReshadeInfo)
    addon: AddonInfo = field(default_factory=AddonInfo)
    tiers: list[TierInfo] = field(default_factory=list)
    selected_tier: str = "hd"
    issues: list[AppError] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    ready: bool = False

    @property
    def installed_tiers(self) -> list[TierInfo]:
        return [tier for tier in self.tiers if tier.installed]

    def to_dict(self) -> dict[str, Any]:
        return {
            "game": self.game.to_dict() if self.game else None,
            "wwmi": self.wwmi.to_dict(),
            "reshade": self.reshade.to_dict(),
            "addon": self.addon.to_dict(),
            "tiers": [tier.to_dict() for tier in self.tiers],
            "selected_tier": self.selected_tier,
            "issues": [issue.as_dict() for issue in self.issues],
            "warnings": self.warnings,
            "ready": self.ready,
        }
