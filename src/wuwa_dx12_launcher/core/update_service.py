from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .errors import AppError, ErrorCode


@dataclass
class UpdateInfo:
    version: str
    url: str
    sha256: str
    size: int
    notes: str = ""

    @classmethod
    def from_dict(cls, data: dict) -> "UpdateInfo | None":
        payload = data.get("payload")
        if not isinstance(payload, dict):
            return None
        url = str(payload.get("url", "") or "")
        version = str(payload.get("version", "") or "")
        if not url or not version:
            return None
        return cls(
            version=version,
            url=url,
            sha256=str(payload.get("sha256", "") or ""),
            size=int(payload.get("size", 0) or 0),
            notes=str(data.get("notes", "") or ""),
        )


class UpdateService:
    def __init__(self, base_url: str, timeout: float = 5.0) -> None:
        self.base_url = base_url.rstrip("/") + "/" if base_url else ""
        self.timeout = timeout

    def manifest_url(self) -> str:
        return self.base_url + "update.json"

    def check(self, current_version: str) -> UpdateInfo | None:
        if not self.base_url or "CDN_BASE_URL" in self.base_url:
            return None
        try:
            import requests

            response = requests.get(self.manifest_url(), timeout=self.timeout)
            if response.status_code != 200:
                return None
            data = response.json()
        except Exception:
            return None
        info = UpdateInfo.from_dict(data)
        if info is None or info.version == current_version:
            return None
        return info

    def download(
        self,
        info: UpdateInfo,
        target: Path,
        progress: Callable[[int, int], None] | None = None,
    ) -> Path:
        import requests

        target.parent.mkdir(parents=True, exist_ok=True)
        temp = target.with_suffix(target.suffix + ".part")
        digest = hashlib.sha256()
        try:
            with requests.get(info.url, stream=True, timeout=30) as response:
                response.raise_for_status()
                with temp.open("wb") as handle:
                    for chunk in response.iter_content(1024 * 1024):
                        if not chunk:
                            continue
                        handle.write(chunk)
                        digest.update(chunk)
                        if progress:
                            progress(handle.tell(), info.size)
            if info.sha256 and digest.hexdigest().lower() != info.sha256.lower():
                raise AppError(
                    ErrorCode.DOWNLOAD_FAILED,
                    "更新包校验失败",
                    hint="稍后重试或使用离线完整包",
                )
            temp.replace(target)
            return target
        except AppError:
            raise
        except Exception as exc:
            raise AppError(
                ErrorCode.DOWNLOAD_FAILED,
                "下载更新失败",
                hint="检查网络或稍后重试",
                detail=str(exc),
            ) from exc
        finally:
            if temp.exists():
                try:
                    temp.unlink()
                except OSError:
                    pass

    def apply_payload(self, payload_root: Path, archive: Path) -> None:
        payload_root = Path(payload_root)
        work = Path(tempfile.mkdtemp(prefix="wuwa-update-"))
        try:
            with zipfile.ZipFile(archive) as zf:
                for member in zf.infolist():
                    name = member.filename.replace("\\", "/")
                    if (
                        name.startswith("/")
                        or ".." in Path(name).parts
                        or ((member.external_attr >> 16) & 0o170000) == 0o120000
                    ):
                        raise AppError(
                            ErrorCode.INVALID_ARCHIVE,
                            "更新包包含非法路径",
                            hint="重新下载完整更新包",
                        )
                zf.extractall(work)
            staged = work / "payload"
            if not (staged / "manifest.json").is_file():
                raise AppError(
                    ErrorCode.INVALID_ARCHIVE,
                    "更新包缺少 payload/manifest.json",
                    hint="重新下载完整更新包",
                )
            backup = payload_root.with_name(payload_root.name + ".old")
            if backup.exists():
                shutil.rmtree(backup, ignore_errors=True)
            if payload_root.exists():
                payload_root.rename(backup)
            try:
                shutil.copytree(staged, payload_root)
            except Exception:
                if backup.exists() and not payload_root.exists():
                    backup.rename(payload_root)
                raise
            shutil.rmtree(backup, ignore_errors=True)
        finally:
            shutil.rmtree(work, ignore_errors=True)
