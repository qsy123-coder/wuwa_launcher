from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path

from .errors import AppError, ErrorCode


def is_frozen() -> bool:
    return bool(
        getattr(sys, "frozen", False)
        or "__compiled__" in globals()
        or getattr(sys, "_nuitka_binary_dir", None)
    )


def source_root() -> Path:
    return Path(__file__).resolve().parents[3]


def _candidate_roots() -> list[Path]:
    roots: list[Path] = []
    for raw in (sys.executable, sys.argv[0] if sys.argv else "", os.getcwd()):
        if not raw:
            continue
        try:
            path = Path(raw).resolve()
        except OSError:
            continue
        root = path.parent
        if root not in roots:
            roots.append(root)
    return roots


def default_root() -> Path:
    env = os.environ.get("WUWA_PORTABLE_ROOT")
    if env:
        return Path(env).expanduser().resolve()
    for root in _candidate_roots():
        if (root / "payload").is_dir():
            return root
    executable = Path(sys.executable).resolve()
    if is_frozen() or executable.name.lower().endswith("wuwalauncher.exe"):
        return executable.parent
    return source_root()


def is_portable() -> bool:
    if os.environ.get("WUWA_PORTABLE") == "1":
        return True
    # Works for both PyInstaller (sys.frozen) and Nuitka (__compiled__):
    # the shipped folder is defined by payload/ sitting next to the exe.
    return (default_root() / "payload").is_dir()


def _writable(directory: Path) -> bool:
    try:
        directory.mkdir(parents=True, exist_ok=True)
        probe = directory / ".write-test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return True
    except OSError:
        return False


@dataclass
class PortablePaths:
    root: Path
    payload: Path
    data: Path

    @classmethod
    def create(cls, root: Path | None = None) -> "PortablePaths":
        base = Path(root).resolve() if root else default_root()
        payload = base / "payload"
        local = base / "data"
        if _writable(local):
            data = local
        else:
            appdata = os.environ.get("LOCALAPPDATA")
            data = (
                Path(appdata) / "WuWaLauncher" / "data"
                if appdata
                else Path.home() / "AppData" / "Local" / "WuWaLauncher" / "data"
            )
            data.mkdir(parents=True, exist_ok=True)
        return cls(root=base, payload=payload, data=data)

    @property
    def xxmi(self) -> Path:
        return self.data / "XXMI"

    @property
    def xxmi_exe(self) -> Path:
        return self.xxmi / "Resources" / "Bin" / "XXMI Launcher.exe"

    @property
    def xxmi_config(self) -> Path:
        return self.xxmi / "XXMI Launcher Config.json"

    @property
    def mods(self) -> Path:
        return self.xxmi / "WWMI" / "Mods"

    @property
    def manifest(self) -> Path:
        return self.payload / "manifest.json"

    @property
    def overtone_only(self) -> bool:
        """A slim bundle built with only the DX12 Overtone runtime.

        ``payload\\overtone-only.json`` is written by
        ``tools/build_overtone_only.ps1``; the marker keeps a user who pruned
        XXMI by hand from being mistaken for a dedicated build.
        """
        return (self.payload / "overtone-only.json").is_file()

    @property
    def dx12_payload(self) -> Path:
        return self.payload / "dx12"

    def ensure(self) -> None:
        for directory in (
            self.root,
            self.payload,
            self.data,
            self.data / "backups",
            self.data / "modes",
            self.data / "logs",
            self.data / "updates",
            self.data / "cache",
        ):
            if not directory.exists():
                directory.mkdir(parents=True, exist_ok=True)

    def require_payload(self) -> None:
        if self.overtone_only:
            if not (self.payload / "overtone").is_dir():
                raise AppError(
                    ErrorCode.MODE_ASSET_MISSING,
                    "Overtone 便携包缺少 payload\\overtone 运行时",
                    hint="重新解压 Overtone 便携包",
                    context={"payload": str(self.payload)},
                )
            return
        if not (self.payload / "XXMI").is_dir():
            raise AppError(
                ErrorCode.MODE_ASSET_MISSING,
                "便携包缺少 payload\\XXMI 核心",
                hint="重新解压完整便携包，或运行构建脚本生成 payload",
                context={"payload": str(self.payload)},
            )
