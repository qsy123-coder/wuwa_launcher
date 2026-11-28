from __future__ import annotations

import hashlib
import shutil
import tempfile
import zipfile
from pathlib import Path, PurePosixPath
from typing import Callable, TYPE_CHECKING

from .backup import BackupService
from .config import AppPaths
from .errors import AppError, ErrorCode
from .github import ReleaseInfo, download_file, get_latest_release
from .ini_manager import IniManager
from .models import AddonInfo, GamePaths, WwmiInfo
from .paths import detect_addon, parse_reshade_addon_path
from .win32 import set_readonly

if TYPE_CHECKING:
    from .config import AppConfig

ProgressCallback = Callable[[str, int, int], None]

ADDON_REPO = "lekarsenten/wwmi-dx12"
MAX_ARCHIVE_BYTES = 250 * 1024 * 1024
MAX_ARCHIVE_FILES = 5000

ENGINE_CVARS: dict[str, str] = {
    "r.TextureStreaming": "1",
    "r.Streaming.FullyLoadUsedTextures": "1",
    "r.Streaming.Boost": "30",
    "r.Streaming.MinBoost": "30",
    "r.Streaming.HLODStrategy": "2",
    "r.MipMapLODBias": "-1",
}

USER_ENGINE_CVARS: dict[str, str] = {
    "r.Kuro.SkeletalMesh.DistanceLODBaseFOV": "165",
}

ALLOWED_ARCHIVE_PREFIXES = ("wwmi_dx12/", "licenses/")
ALLOWED_ARCHIVE_FILES = {
    "wwmi_dx12.addon64",
    "wwmi_dx12.ini.seed",
    "wwmi_dx12_README.md",
}


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _allowed_archive_member(name: str) -> bool:
    normalized = name.replace("\\", "/")
    if normalized in ALLOWED_ARCHIVE_FILES:
        return True
    return any(normalized.startswith(prefix) for prefix in ALLOWED_ARCHIVE_PREFIXES)


def _validate_archive_member(name: str) -> None:
    normalized = name.replace("\\", "/")
    path = PurePosixPath(normalized)
    if normalized.startswith("/") or ".." in path.parts or ":" in path.parts[0]:
        raise AppError(
            ErrorCode.INVALID_ARCHIVE,
            "安装包包含非法路径",
            hint="删除缓存后重新下载，或改用本地 zip",
            context={"entry": name},
        )


def safe_extract(zip_path: Path | str, destination: Path | str) -> list[str]:
    archive = Path(zip_path)
    target_root = Path(destination)
    target_root.mkdir(parents=True, exist_ok=True)
    extracted: list[str] = []
    total_bytes = 0
    total_files = 0

    with zipfile.ZipFile(archive) as bundle:
        for info in bundle.infolist():
            if info.is_dir():
                continue
            _validate_archive_member(info.filename)
            normalized = info.filename.replace("\\", "/")
            if not _allowed_archive_member(normalized):
                continue
            mode = (info.external_attr >> 16) & 0o170000
            if mode == 0o120000:
                raise AppError(
                    ErrorCode.INVALID_ARCHIVE,
                    "安装包包含符号链接",
                    hint="改用官方 release",
                    context={"entry": info.filename},
                )
            total_bytes += info.file_size
            total_files += 1
            if total_bytes > MAX_ARCHIVE_BYTES or total_files > MAX_ARCHIVE_FILES:
                raise AppError(
                    ErrorCode.INVALID_ARCHIVE,
                    "安装包解压体积异常",
                    hint="改用官方 release",
                    context={"files": total_files, "bytes": total_bytes},
                )
            target = target_root.joinpath(*PurePosixPath(normalized).parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            with bundle.open(info) as source, target.open("wb") as output:
                shutil.copyfileobj(source, output, length=1024 * 1024)
            extracted.append(normalized)
    return extracted


class Deployer:
    def __init__(self, config: "AppConfig", paths: AppPaths, backup: BackupService) -> None:
        self.config = config
        self.paths = paths
        self.backup = backup

    def _notify(
        self,
        progress: ProgressCallback | None,
        message: str,
        current: int = 0,
        total: int = 0,
    ) -> None:
        if progress is not None:
            progress(message, current, total)

    def get_latest_release(self) -> ReleaseInfo:
        return get_latest_release(ADDON_REPO, self.config.proxy)

    def download_release(
        self,
        release: ReleaseInfo,
        progress: ProgressCallback | None = None,
    ) -> tuple[Path, str]:
        asset = release.zip_asset()
        if asset is None:
            raise AppError(
                ErrorCode.DOWNLOAD_FAILED,
                f"Release {release.tag} 没有 zip 资产",
                hint="检查上游 release 页面，或改用本地 zip",
            )
        self._notify(progress, f"下载 {asset.name} ...")
        destination = self.paths.cache / asset.name

        def on_bytes(downloaded: int, total: int) -> None:
            self._notify(progress, f"下载 {asset.name} ...", downloaded, total)

        path = download_file(
            asset.url,
            destination,
            expected_sha256=asset.sha256,
            proxy_config=self.config.proxy,
            progress=on_bytes,
        )
        return path, asset.sha256

    def install_from_zip(
        self,
        zip_path: Path | str,
        game: GamePaths,
        addon_dir: Path | None = None,
        expected_sha256: str = "",
        progress: ProgressCallback | None = None,
    ) -> AddonInfo:
        archive = Path(zip_path)
        if not archive.is_file():
            raise AppError(
                ErrorCode.DOWNLOAD_FAILED,
                f"安装包不存在：{archive}",
                hint="重新下载或指定本地 zip",
            )
        if expected_sha256:
            self._notify(progress, "校验安装包 SHA-256 ...")
            actual = _sha256_file(archive)
            if actual.lower() != expected_sha256.lower():
                raise AppError(
                    ErrorCode.DOWNLOAD_FAILED,
                    "安装包 SHA-256 校验失败",
                    hint="删除缓存后重试，或改用本地 zip",
                    detail=f"expected={expected_sha256} actual={actual}",
                )

        addon_dir = addon_dir or parse_reshade_addon_path(game.win64)[0]
        temp_dir = Path(tempfile.mkdtemp(prefix="wwmi-dx12-", dir=str(self.paths.cache)))
        try:
            self._notify(progress, "解压安装包 ...")
            extracted = safe_extract(archive, temp_dir)
            addon_source = temp_dir / "wwmi_dx12.addon64"
            runtime_source = temp_dir / "wwmi_dx12"
            if not addon_source.is_file() or not runtime_source.is_dir():
                raise AppError(
                    ErrorCode.INVALID_ARCHIVE,
                    "安装包缺少 wwmi_dx12.addon64 或 wwmi_dx12 目录",
                    hint="改用官方 release",
                    context={"entries": extracted[:20]},
                )

            self._notify(progress, "备份现有文件 ...")
            backup_targets = [
                game.win64 / "wwmi_dx12.addon64",
                game.win64 / "wwmi_dx12",
                game.win64 / "wwmi_dx12.ini",
            ]
            if addon_dir.resolve() != game.win64.resolve():
                backup_targets.append(addon_dir / "wwmi_dx12.addon64")
            self.backup.create(backup_targets, tag="deploy")

            self._notify(progress, "部署 add-on ...")
            game.win64.mkdir(parents=True, exist_ok=True)
            shutil.copy2(addon_source, game.win64 / "wwmi_dx12.addon64")
            if addon_dir.resolve() != game.win64.resolve():
                addon_dir.mkdir(parents=True, exist_ok=True)
                shutil.copy2(addon_source, addon_dir / "wwmi_dx12.addon64")

            shutil.copytree(runtime_source, game.win64 / "wwmi_dx12", dirs_exist_ok=True)

            seed = temp_dir / "wwmi_dx12.ini.seed"
            if seed.is_file():
                shutil.copy2(seed, game.win64 / "wwmi_dx12.ini.seed")
            readme = temp_dir / "wwmi_dx12_README.md"
            if readme.is_file():
                shutil.copy2(readme, game.win64 / "wwmi_dx12_README.md")
            licenses = temp_dir / "licenses"
            if licenses.is_dir():
                shutil.copytree(licenses, game.win64 / "licenses", dirs_exist_ok=True)

            return detect_addon(game.win64, addon_dir)
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

    def ensure_ini(self, win64: Path, wwmi_dir: Path, backup: bool = True) -> Path:
        ini = Path(win64) / "wwmi_dx12.ini"
        seed = Path(win64) / "wwmi_dx12.ini.seed"
        if backup and ini.is_file():
            self.backup.create([ini], tag="wwmi-ini")
        if not ini.is_file():
            if seed.is_file():
                shutil.copy2(seed, ini)
            else:
                IniManager.upsert_file(
                    ini,
                    "wwmi-dx12",
                    {"wwmi_dir": str(wwmi_dir)},
                    force_encoding="utf-16-le",
                    force_bom=True,
                )
                return ini
        IniManager.upsert_file(
            ini,
            "wwmi-dx12",
            {
                "wwmi_dir": str(wwmi_dir),
                "debug": 1 if self.config.debug_log else 0,
            },
        )
        return ini

    def write_engine_cvars(self, game: GamePaths) -> None:
        try:
            game.engine_ini.parent.mkdir(parents=True, exist_ok=True)
            game.user_engine_ini.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise AppError(
                ErrorCode.PERMISSION_DENIED,
                "无法创建游戏配置目录",
                hint="以管理员身份运行，或检查游戏目录权限",
                detail=str(exc),
            ) from exc

        self.backup.create([game.engine_ini, game.user_engine_ini], tag="engine-ini")
        try:
            IniManager.upsert_file(game.engine_ini, "SystemSettings", ENGINE_CVARS)
            IniManager.upsert_file(
                game.user_engine_ini, "ConsoleVariables", USER_ENGINE_CVARS
            )
        except OSError as exc:
            raise AppError(
                ErrorCode.PERMISSION_DENIED,
                "写入游戏配置失败",
                hint="以管理员身份运行，或检查游戏目录权限",
                detail=str(exc),
            ) from exc

        if not set_readonly(game.engine_ini, True):
            raise AppError(
                ErrorCode.ENGINE_INI_READONLY,
                "无法把 Engine.ini 设为只读",
                hint="检查文件属性或占用",
                context={"path": str(game.engine_ini)},
            )

    def clear_engine_readonly(self, game: GamePaths) -> None:
        set_readonly(game.engine_ini, False)

    def deploy(
        self,
        game: GamePaths,
        wwmi: WwmiInfo,
        progress: ProgressCallback | None = None,
        local_zip: Path | None = None,
    ) -> dict[str, object]:
        if wwmi.path is None:
            raise AppError(
                ErrorCode.WWMI_NOT_FOUND,
                "WWMI 目录未配置",
                hint="先在设置中选择 WWMI 目录",
            )
        if len(str(wwmi.path)) >= 248:
            raise AppError(
                ErrorCode.WWMI_PATH_TOO_LONG,
                f"WWMI 路径过长（{len(str(wwmi.path))} 字符）",
                hint="把 WWMI 移到更短的路径",
            )

        expected = ""
        if local_zip is not None:
            archive = Path(local_zip)
            self._notify(progress, f"使用本地安装包：{archive.name}")
        else:
            self._notify(progress, "获取最新 WWMI-DX12 版本 ...")
            release = self.get_latest_release()
            self._notify(progress, f"最新版本：{release.tag}")
            archive, expected = self.download_release(release, progress)

        addon_dir, _ini_path = parse_reshade_addon_path(game.win64)
        addon = self.install_from_zip(
            archive,
            game,
            addon_dir=addon_dir,
            expected_sha256=expected,
            progress=progress,
        )
        self.ensure_ini(game.win64, wwmi.path)
        self._notify(progress, "写入 Engine.ini / UserEngine.ini ...")
        self.write_engine_cvars(game)
        self.config.last_addon_version = addon.version
        self._notify(progress, "部署完成")
        return {
            "addon": addon,
            "archive": str(archive),
            "addon_dir": str(addon_dir),
            "wwmi_dir": str(wwmi.path),
        }

    def verify(self, game: GamePaths, addon_dir: Path | None = None) -> list[str]:
        addon_dir = addon_dir or parse_reshade_addon_path(game.win64)[0]
        checks = {
            "addon64_win64": game.win64 / "wwmi_dx12.addon64",
            "addon64_addon_dir": addon_dir / "wwmi_dx12.addon64",
            "runtime": game.win64 / "wwmi_dx12" / "IbVbHash.cso",
            "dxc": game.win64 / "wwmi_dx12" / "dxc" / "dxcompiler.dll",
            "ini": game.win64 / "wwmi_dx12.ini",
        }
        return [name for name, path in checks.items() if not path.exists()]
