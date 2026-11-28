from __future__ import annotations

import hashlib
import json
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .errors import AppError, ErrorCode
from .mode_assets import sha256_file
from .paths import is_xxmi_ready


@dataclass
class PayloadFile:
    path: str
    sha256: str
    size: int


@dataclass
class PayloadManifest:
    version: str
    files: list[PayloadFile] = field(default_factory=list)
    created: str = ""

    @classmethod
    def load(cls, path: Path) -> "PayloadManifest":
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise AppError(
                ErrorCode.MODE_ASSET_MISSING,
                "payload 清单缺失或损坏",
                hint="重新解压完整便携包",
                context={"path": str(path)},
                detail=str(exc),
            ) from exc
        files = [
            PayloadFile(
                path=str(item.get("path", "")),
                sha256=str(item.get("sha256", "")),
                size=int(item.get("size", 0)),
            )
            for item in data.get("files", [])
            if isinstance(item, dict) and item.get("path")
        ]
        return cls(
            version=str(data.get("version", "")),
            files=files,
            created=str(data.get("created", "")),
        )

    def verify(self, payload_root: Path) -> list[str]:
        problems: list[str] = []
        if not self.files:
            return ["payload 清单为空"]
        for item in self.files:
            target = payload_root / item.path
            if not target.is_file():
                problems.append(f"缺失：{item.path}")
                continue
            if item.size and target.stat().st_size != item.size:
                problems.append(f"大小不符：{item.path}")
                continue
            if item.sha256 and sha256_file(target) != item.sha256:
                problems.append(f"哈希不符：{item.path}")
        return problems


class PayloadStore:
    def __init__(self, payload_root: Path) -> None:
        self.root = Path(payload_root)
        self.manifest_path = self.root / "manifest.json"

    def manifest(self) -> PayloadManifest:
        if not self.manifest_path.is_file():
            raise AppError(
                ErrorCode.MODE_ASSET_MISSING,
                "便携包缺少 payload\\manifest.json",
                hint="重新解压完整便携包",
                context={"path": str(self.manifest_path)},
            )
        return PayloadManifest.load(self.manifest_path)

    def verify(self) -> list[str]:
        return self.manifest().verify(self.root)

    def ensure_xxmi(
        self,
        destination: Path,
        progress: Callable[[str, int, int], None] | None = None,
        force: bool = False,
    ) -> bool:
        destination = Path(destination)
        source = self.root / "XXMI"
        if not source.is_dir():
            raise AppError(
                ErrorCode.MODE_ASSET_MISSING,
                "payload 缺少 XXMI 核心",
                hint="重新解压完整便携包",
                context={"path": str(source)},
            )
        # A half-copied or legacy data\XXMI must be replaced, otherwise DX11
        # launches fail later with E030 (missing reshade\d3d12.dll).
        if not force and is_xxmi_ready(destination):
            return False

        parent = destination.parent
        parent.mkdir(parents=True, exist_ok=True)
        temp = parent / (destination.name + ".tmp")
        if temp.exists():
            shutil.rmtree(temp, ignore_errors=True)
        if force and destination.exists():
            shutil.rmtree(destination, ignore_errors=True)
        elif destination.exists():
            # A partial first-run extraction is safe to discard; no user data
            # exists until bootstrap finishes.
            shutil.rmtree(destination, ignore_errors=True)

        if progress:
            progress("正在释放内置 XXMI（约 580MB，首次需要几十秒）...", 0, 1)
        shutil.copytree(source, temp)
        os.replace(temp, destination)
        if progress:
            progress("内置 XXMI 已就绪", 1, 1)
        return True

    def stage_dx12_assets(self, destination: Path) -> bool:
        source = self.root / "dx12"
        if not source.is_dir():
            return False
        destination = Path(destination)
        destination.mkdir(parents=True, exist_ok=True)
        for item in source.iterdir():
            target = destination / item.name
            if item.is_dir():
                if target.exists():
                    shutil.rmtree(target, ignore_errors=True)
                shutil.copytree(item, target)
            else:
                shutil.copy2(item, target)
        return True
