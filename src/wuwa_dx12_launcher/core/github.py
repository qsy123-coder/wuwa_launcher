from __future__ import annotations

import hashlib
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, TYPE_CHECKING

import requests

from .errors import AppError, ErrorCode
from .proxy import make_session

if TYPE_CHECKING:
    from .config import ProxyConfig

ProgressCallback = Callable[[int, int], None]


@dataclass
class ReleaseAsset:
    name: str
    url: str
    size: int = 0
    sha256: str = ""


@dataclass
class ReleaseInfo:
    tag: str
    name: str = ""
    notes: str = ""
    published_at: str = ""
    assets: list[ReleaseAsset] = field(default_factory=list)

    @property
    def version(self) -> str:
        return self.tag[1:] if self.tag.lower().startswith("v") else self.tag

    def zip_asset(self) -> ReleaseAsset | None:
        zips = [asset for asset in self.assets if asset.name.lower().endswith(".zip")]
        if not zips:
            return None
        preferred = [asset for asset in zips if "wwmi-dx12" in asset.name.lower()]
        return preferred[0] if preferred else zips[0]


def get_latest_release(
    repo: str,
    proxy_config: "ProxyConfig | None" = None,
    timeout: float = 25.0,
) -> ReleaseInfo:
    session = make_session(proxy_config)
    url = f"https://api.github.com/repos/{repo}/releases/latest"
    try:
        response = session.get(url, timeout=(8, timeout))
    except requests.RequestException as exc:
        raise AppError(
            ErrorCode.NETWORK_ERROR,
            "无法连接 GitHub 获取最新版本",
            hint="在设置里检查代理，或改用本地 zip 安装",
            detail=str(exc),
        ) from exc
    finally:
        session.close()

    if response.status_code == 403:
        raise AppError(
            ErrorCode.NETWORK_ERROR,
            "GitHub API 触发限流",
            hint="稍后重试，或改用本地 zip 安装",
            detail=response.headers.get("X-RateLimit-Reset", ""),
        )
    if response.status_code == 404:
        raise AppError(
            ErrorCode.NETWORK_ERROR,
            f"上游仓库不存在或暂无 Release：{repo}",
            hint="检查仓库名，或改用本地 zip 安装",
            detail=f"HTTP {response.status_code}",
        )
    if response.status_code != 200:
        raise AppError(
            ErrorCode.NETWORK_ERROR,
            f"GitHub 返回 HTTP {response.status_code}",
            hint="检查代理或稍后重试",
            detail=response.text[:500],
        )

    try:
        data = response.json()
    except ValueError as exc:
        raise AppError(
            ErrorCode.NETWORK_ERROR,
            "GitHub 返回内容不是有效 JSON",
            hint="稍后重试或改用本地 zip",
            detail=str(exc),
        ) from exc

    assets: list[ReleaseAsset] = []
    for item in data.get("assets", []):
        digest = str(item.get("digest") or "")
        sha256 = digest.split(":", 1)[1] if digest.startswith("sha256:") else ""
        assets.append(
            ReleaseAsset(
                name=str(item.get("name", "")),
                url=str(item.get("browser_download_url", "")),
                size=int(item.get("size", 0) or 0),
                sha256=sha256,
            )
        )
    return ReleaseInfo(
        tag=str(data.get("tag_name", "")),
        name=str(data.get("name", "")),
        notes=str(data.get("body", "")),
        published_at=str(data.get("published_at", "")),
        assets=assets,
    )


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download_file(
    url: str,
    destination: Path | str,
    expected_sha256: str = "",
    proxy_config: "ProxyConfig | None" = None,
    progress: ProgressCallback | None = None,
    timeout: tuple[float, float] = (15.0, 120.0),
    retries: int = 2,
) -> Path:
    target = Path(destination)
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(target.name + ".part")

    if target.is_file() and expected_sha256:
        if _sha256_file(target).lower() == expected_sha256.lower():
            if progress:
                progress(target.stat().st_size, target.stat().st_size)
            return target

    last_error: Exception | None = None
    for attempt in range(retries + 1):
        session = make_session(proxy_config)
        try:
            with session.get(url, stream=True, timeout=timeout) as response:
                if response.status_code != 200:
                    raise AppError(
                        ErrorCode.DOWNLOAD_FAILED,
                        f"下载失败：HTTP {response.status_code}",
                        hint="检查代理或改用本地 zip",
                        detail=url,
                    )
                total = int(response.headers.get("Content-Length", "0") or 0)
                digest = hashlib.sha256()
                downloaded = 0
                with part.open("wb") as handle:
                    for chunk in response.iter_content(chunk_size=256 * 1024):
                        if not chunk:
                            continue
                        handle.write(chunk)
                        digest.update(chunk)
                        downloaded += len(chunk)
                        if progress:
                            progress(downloaded, total)
                    handle.flush()
                    os.fsync(handle.fileno())

            actual = digest.hexdigest()
            if expected_sha256 and actual.lower() != expected_sha256.lower():
                raise AppError(
                    ErrorCode.DOWNLOAD_FAILED,
                    "安装包 SHA-256 校验失败",
                    hint="删除缓存后重试，或改用本地 zip",
                    detail=f"expected={expected_sha256} actual={actual}",
                )
            os.replace(part, target)
            return target
        except AppError:
            raise
        except (requests.RequestException, OSError) as exc:
            last_error = exc
            try:
                part.unlink(missing_ok=True)
            except OSError:
                pass
            if attempt < retries:
                time.sleep(1.5 * (attempt + 1))
        finally:
            session.close()

    raise AppError(
        ErrorCode.DOWNLOAD_FAILED,
        "下载安装包失败",
        hint="检查代理/网络，或改用本地 zip 安装",
        detail=str(last_error),
    )
