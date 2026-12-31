from __future__ import annotations

import hashlib
import os
import re
import shutil
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import startup_log
from .dlss_hotkey import (
    DLSS_HOTKEY_DEFAULT,
    apply_dlss_hotkey,
    normalize_hotkey,
    overtone_reshade_ini_text,
)
from .dlss5_overtone import (
    ADDON_NAME as DLSS5_ADDON_NAME,
    BUILD_JSON as DLSS5_BUILD_JSON,
    MFG_ADDON_NAME as DLSS5_MFG_NAME,
    RUNTIME_NAME as DLSS5_RUNTIME_NAME,
    select_bundle,
)
from .errors import AppError, ErrorCode
from .ini_manager import IniManager
from .models import GamePaths
from .overtone_mode import (
    OVERTONE_FILES,
    OVERTONE_VERSION,
    OVERTONE_WIN64_FILES,
    RESHADE_CHAIN_FILES,
    find_payload_dir,
    is_overtone_dxgi,
    is_overtone_file,
    verify_payload,
)
from .reshade_config import sanitize_reshade_ini
from .reshade_filters import (
    CHAIN_PROXY_NAME,
    CHAIN_PROXY_NAMES,
    D3D12_CHAIN_PROXY_NAME,
    is_reshade_proxy,
    overtone_chain_proxy_name,
)
from .win32 import get_file_version_info, parse_version, set_readonly

DX12_ENGINE_CVARS = {
    "r.TextureStreaming": "1",
    "r.Streaming.FullyLoadUsedTextures": "1",
    "r.Streaming.Boost": "30",
    "r.Streaming.MinBoost": "30",
    "r.Streaming.HLODStrategy": "2",
    "r.MipMapLODBias": "-1",
}
DX12_USER_ENGINE_CVARS = {"r.Kuro.SkeletalMesh.DistanceLODBaseFOV": "165"}

# Overtone-only DLSS5 chain files.  DX11 and DX12 must never inherit them:
# DX12's ReShade (dxgi.dll) would otherwise load dlss5-nr.addon64 by accident,
# and DX11's XXMI chain would carry a second NR add-on in Win64.
OVERTONE_DLSS5_FILES = (
    "dlss5-nr.addon64",
    "dlss5-nr.build.json",
    "nvngx_dlssnr.dll",
    "renodx-mfgunlock.addon64",
)
OVERTONE_DLSS5_CONFLICTS = (
    "040-nr.addon64",
    "033-nr.addon64",
    "renodx-dlss5.addon64",
    "dlss5-feed.addon64",
    "renodx-mfgunlock-native.addon64",
    "MFGUnlocker.asi",
    "MFGAdaUnlock.XeMFG.asi",
    "MFGAdaUnlock.ini",
    "MFGAdaUnlock-crash.txt",
    "MFGAdaUnlock.dmp",
)
# Default ReShade overlay key for the DLSS 5 NR panel (Home).  The launcher
# setting overtone_dlss_hotkey overrides it; see core/dlss_hotkey.py.
DLSS_PANEL_HOTKEY = DLSS_HOTKEY_DEFAULT
OVERTONE_RESHADE_INI = overtone_reshade_ini_text(DLSS_HOTKEY_DEFAULT)

DX12_REMOVE_FILES = [
    "ReShade.ini",
    "ReShade.log",
    "ReShadePreset.ini",
    "reshade-shaders",
    "wwmi_dx12.addon64",
    "wwmi_dx12",
    "wwmi_dx12.ini",
    "wwmi_dx12.ini.seed",
    "wwmi_dx12_README.md",
    "wwmi_dx12_addon.log",
    "wwmi_dx12_addon.prev.log",
    "wwmi_dx12_crash.log",
    "licenses",
    *OVERTONE_DLSS5_FILES,
    *OVERTONE_DLSS5_CONFLICTS,
]

BASELINE_FILES = [
    "dxgi.dll",
    "d3d12.dll",
    "version.dll",
    "dxcompiler.dll",
    "overtone.settings.json",
]


def sha256_file(path: Path | str) -> str:
    target = Path(path)
    digest = hashlib.sha256()
    with target.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def dir_sha256(path: Path | str, ignore: tuple[str, ...] = ("cache",)) -> str:
    root = Path(path)
    digest = hashlib.sha256()
    for item in sorted(root.rglob("*")):
        if not item.is_file():
            continue
        relative = item.relative_to(root).as_posix()
        if any(part in ignore for part in item.relative_to(root).parts):
            continue
        digest.update(relative.encode("utf-8"))
        digest.update(b"\0")
        digest.update(sha256_file(item).encode("ascii"))
        digest.update(b"\n")
    return digest.hexdigest()


def copy_file_atomic(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    set_readonly(target, False)
    handle = tempfile.NamedTemporaryFile(
        "wb",
        dir=str(target.parent),
        prefix=f".{target.name}-",
        suffix=".tmp",
        delete=False,
    )
    temp_path = Path(handle.name)
    try:
        with handle:
            with source.open("rb") as src:
                shutil.copyfileobj(src, handle, length=1024 * 1024)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, target)
    finally:
        if temp_path.exists():
            try:
                temp_path.unlink()
            except OSError:
                pass


def is_runtime_log(path: Path | str) -> bool:
    """Game/add-on logs that another process may hold open while it exits."""
    target = Path(path)
    return target.suffix.lower() == ".log"


def remove_path(path: Path, ignore_locked: bool = False) -> bool:
    """Delete a file or directory, retrying sharing violations.

    ``wwmi_dx12_addon.log`` and the other runtime logs stay open for a moment
    after the game exits (and antivirus scanners can hold them longer).  A
    sharing violation there used to abort the whole mode switch *and* the
    rollback, leaving Win64 half-converted.  Log files are therefore optional:
    ``ignore_locked`` leaves a locked log in place and reports ``False``.
    """
    if not path.exists():
        return False
    if path.is_dir():
        shutil.rmtree(path)
        return True
    set_readonly(path, False)
    for attempt in range(4):
        try:
            path.unlink()
            return True
        except PermissionError:
            if attempt == 3:
                if ignore_locked:
                    return False
                raise
            time.sleep(0.25)
    return False


@dataclass
class ModeFile:
    action: str  # install | remove
    target: Path
    source: Path | None = None
    kind: str = "file"  # file | dir
    sha256: str = ""
    size: int = 0
    # Files the game or XXMI rewrites on every launch (Engine.ini, d3dx.ini,
    # XXMI Launcher Config.json, ...).  Their hash never matches the baseline
    # after the first launch, so verifying it made every start believe the
    # mode was broken and reinstall the whole plan (a backup per launch).
    volatile: bool = False


@dataclass
class ModePlan:
    mode: str
    files: list[ModeFile] = field(default_factory=list)

    def targets(self) -> list[Path]:
        return [item.target for item in self.files]

class ModeAssetStore:
    """Frozen DX11 baseline plus DX12 WWMI-DX12/ReShade asset set."""

    def __init__(
        self,
        base: Path,
        game: GamePaths,
        wwmi_dir: Path,
        reshade_dir: Path | None = None,
        require_legacy_proxy: bool = True,
        overtone_payload: Path | None = None,
        overtone_bundled: Path | None = None,
        overtone_allow_drift: bool = False,
        overtone_official: bool = False,
        reshade_chain: bool = False,
        reshade_chain_source: Path | None = None,
        overtone_only: bool = False,
        payload_root: Path | None = None,
        overtone_dlss5_enabled: bool = False,
        overtone_dlss5_generation: str = "auto",
        overtone_mfg_unlock: bool = True,
        overtone_dlss_hotkey: str = DLSS_HOTKEY_DEFAULT,
    ) -> None:
        self.base = Path(base)
        self.game = game
        self.wwmi_dir = Path(wwmi_dir)
        self.require_legacy_proxy = require_legacy_proxy
        self.reshade_dir = Path(reshade_dir) if reshade_dir else self.wwmi_dir / "reshade"
        self.modes = self.base / "modes"
        self.baseline = self.modes / "baseline"
        self.dx12 = self.modes / "dx12"
        self.overtone = self.modes / "overtone"
        self.overtone_payload = Path(overtone_payload) if overtone_payload else None
        self.overtone_bundled = Path(overtone_bundled) if overtone_bundled else None
        self.overtone_allow_drift = overtone_allow_drift
        self.overtone_official = bool(overtone_official)
        self.overtone_only = overtone_only
        self.reshade_chain = reshade_chain
        self.reshade_chain_source = (
            Path(reshade_chain_source) if reshade_chain_source else None
        )
        self.payload_root = Path(payload_root) if payload_root else None
        self.overtone_dlss5_enabled = bool(overtone_dlss5_enabled)
        self.overtone_dlss5_generation = str(overtone_dlss5_generation or "auto")
        self.overtone_mfg_unlock = bool(overtone_mfg_unlock)
        self.overtone_dlss_hotkey = normalize_hotkey(overtone_dlss_hotkey)
        self.xxmi_config = self.wwmi_dir.parent / "XXMI Launcher Config.json"
        self.d3dx_ini = self.wwmi_dir / "d3dx.ini"
        self.d3dx_user_ini = self.wwmi_dir / "d3dx_user.ini"

    # ------------------------------------------------------------------ setup
    def _matches_dx12_dxgi(self, path: Path) -> bool:
        asset = self.dx12 / "dxgi.dll"
        try:
            return (
                path.is_file()
                and asset.is_file()
                and sha256_file(path) == sha256_file(asset)
            )
        except OSError:
            return False

    def _is_reshade_dxgi(self, path: Path) -> bool:
        """True when *path* is a ReShade ``dxgi.dll`` proxy.

        Such a proxy is DX12-only: XXMI injects WWMI's own ReShade
        ``d3d12.dll`` for DX11 and the second instance aborts initialization.
        """
        if self._matches_dx12_dxgi(path):
            return True
        try:
            if not path.is_file():
                return False
            with path.open("rb") as handle:
                if handle.read(2) != b"MZ":
                    return False
            info = get_file_version_info(path)
            product = (
                info.get("ProductName") or info.get("FileDescription") or ""
            ).lower()
            version = parse_version(
                info.get("FileVersion") or info.get("ProductVersion") or ""
            )
            return "reshade" in product and version >= (6, 8, 0, 0)
        except OSError:
            return False

    def ensure(self) -> None:
        self.baseline.mkdir(parents=True, exist_ok=True)
        self.dx12.mkdir(parents=True, exist_ok=True)
        self.overtone.mkdir(parents=True, exist_ok=True)
        if self.overtone_only:
            # No DX12 payload, no baseline to freeze and no ReShade.ini to
            # rewrite: the Overtone plan is the only one this store serves.
            return
        self._repair_reshade_paths()
        # The Overtone payload (64 MiB) is staged lazily, only when the mode is
        # switched to or its status is asked for with a payload present.
        # A baseline captured while the game was in DX12 mode would reinstall
        # the DX12 dxgi.dll into DX11 and make ReShade abort with
        # "Another ReShade instance was already loaded from dxgi.dll".
        stale = self.baseline / "dxgi.dll"
        if self._is_reshade_dxgi(stale):
            try:
                stale.unlink()
            except OSError:
                pass
        self._ensure_baseline()
        self._ensure_dx12()
        apply_dlss_hotkey(
            self.game.win64 / "ReShade.ini", self.overtone_dlss_hotkey
        )

    # ---------------------------------------------------------------- overtone
    def _overtone_staged(self) -> bool:
        return all(
            (self.overtone / name).is_file() for name in OVERTONE_WIN64_FILES
        )

    def ensure_overtone(self) -> dict[str, str]:
        """Stage Timbre's Overtone payload under ``modes/overtone``.

        Sources, in order: the configured payload path, a payload bundled with
        the portable build (``payload\\overtone``), then Overtone's own cache
        at ``%APPDATA%\\Overtone\\payload``.
        """
        if self.overtone_official:
            # Follow-official: Timbre keeps %APPDATA%\Overtone\payload in
            # step with the official release, so take the four files from
            # there and restage whenever they changed.  No pin is checked
            # (the hashes move with every official build).
            payload = find_payload_dir(self.overtone_payload, None)
            verify_payload(payload, allow_drift=True)
            self.overtone.mkdir(parents=True, exist_ok=True)
            hashes: dict[str, str] = {}
            for src, (dst, _pin) in OVERTONE_FILES.items():
                source = payload / src
                target = self.overtone / dst
                hashes[src] = sha256_file(source)
                try:
                    identical = (
                        target.is_file()
                        and sha256_file(target) == hashes[src]
                    )
                except OSError:
                    identical = False
                if not identical:
                    copy_file_atomic(source, target)
            startup_log.log(
                f"overtone: 官方托管，payload 取自 {payload}（随官方 Timbre 更新）"
            )
            return hashes
        # Presence is not enough: a staged copy from an older Overtone build
        # stayed in place after a version bump (the 26.1114 runtimes next to a
        # 26.1130 payload), so the deploy kept the old, English host.  Restage
        # whenever the staged hashes no longer match the pins; allow_drift
        # keeps the old behaviour of accepting whatever is already staged.
        if self._overtone_staged() and not self.overtone_problems():
            return {
                src: sha256_file(self.overtone / dst)
                for src, (dst, _) in OVERTONE_FILES.items()
            }
        payload = find_payload_dir(self.overtone_payload, self.overtone_bundled)
        hashes = verify_payload(payload, allow_drift=self.overtone_allow_drift)
        self.overtone.mkdir(parents=True, exist_ok=True)
        for src, (dst, _pin) in OVERTONE_FILES.items():
            copy_file_atomic(payload / src, self.overtone / dst)
        startup_log.log(
            f"overtone: 已从 {payload} 准备 payload（Overtone {OVERTONE_VERSION}）"
        )
        return hashes

    def overtone_ready(self) -> tuple[bool, str]:
        """Whether a usable payload exists, without copying 64 MiB first."""
        if self._overtone_staged():
            problems = self.overtone_problems()
            return (not problems, "; ".join(problems) or "已准备")
        try:
            payload = find_payload_dir(self.overtone_payload, self.overtone_bundled)
            verify_payload(
                payload,
                allow_drift=self.overtone_allow_drift or self.overtone_official,
            )
            return True, str(payload)
        except AppError as exc:
            return False, str(exc)

    def overtone_problems(self) -> list[str]:
        problems: list[str] = []
        for src, (dst, pin) in OVERTONE_FILES.items():
            staged = self.overtone / dst
            if not staged.is_file():
                problems.append(f"缺少 Overtone 资产：{staged}")
                continue
            if (
                not self.overtone_allow_drift
                and not self.overtone_official
                and sha256_file(staged).lower() != pin.lower()
            ):
                problems.append(f"Overtone 资产版本不一致：{staged}")
        return problems

    def overtone_deployed_problems(self) -> list[str]:
        problems: list[str] = []
        for src, (dst, pin) in OVERTONE_FILES.items():
            path = self.game.win64 / dst
            if not path.is_file():
                problems.append(f"缺失：{path}")
                continue
            if self.overtone_official:
                continue
            if sha256_file(path).lower() != pin.lower():
                problems.append(f"哈希不一致：{path}")
        return problems

    def _repair_reshade_paths(self) -> None:
        """Drop build-machine absolute paths from the staged ReShade.ini.

        Older payloads copied the developer's ``F:\\XXMI`` shader/preset paths
        into ``WWMI\\reshade\\ReShade.ini``.  ReShade then logs
        "Failed to resolve search path ... error code 3" on every user machine
        and loads no preset.
        """
        changes = sanitize_reshade_ini(self.reshade_dir / "ReShade.ini")
        if changes:
            startup_log.log(
                "reshade: 已修正 ReShade.ini 中指向其他电脑的路径: "
                + "; ".join(changes[:6])
            )

    def _ensure_baseline(self) -> None:
        for name in BASELINE_FILES:
            source = self.game.win64 / name
            target = self.baseline / name
            if target.is_file():
                continue
            if name == "dxgi.dll" and self._matches_dx12_dxgi(source):
                continue
            if source.is_file():
                shutil.copy2(source, target)
                continue
            fallback = self._conflict_backup_file(name)
            if fallback is not None:
                shutil.copy2(fallback, target)

        for source, name in (
            (self.game.engine_ini, "Engine.ini"),
            (self.game.user_engine_ini, "UserEngine.ini"),
            (self.xxmi_config, "XXMI Launcher Config.json"),
            (self.d3dx_ini, "d3dx.ini"),
            (self.d3dx_user_ini, "d3dx_user.ini"),
        ):
            target = self.baseline / name
            if target.is_file() or not source.is_file():
                continue
            shutil.copy2(source, target)

        missing = [
            name
            for name in ("dxgi.dll", "d3d12.dll")
            if not (self.baseline / name).is_file()
        ]
        if missing and self.require_legacy_proxy:
            raise AppError(
                ErrorCode.MODE_ASSET_MISSING,
                "DX11 基线缺少旧代理文件",
                hint="确认当前 DX11 配置仍在 Win64，或从 dxgi-conflict 备份恢复",
                context={"missing": missing, "baseline": str(self.baseline)},
            )

    def _conflict_backup_file(self, name: str) -> Path | None:
        roots = sorted(
            self.base.glob("backups/*dxgi-conflict*"),
            key=lambda p: p.name,
            reverse=True,
        )
        for root in roots:
            candidate = root / f"Win64__{name}"
            if candidate.is_file():
                return candidate
        return None

    def _pre_restore_file(self, name: str) -> Path | None:
        roots = sorted(
            self.base.glob("backups/pre-restore-*"), key=lambda p: p.name, reverse=True
        )
        for root in roots:
            candidate = root / "Win64" / name
            if candidate.exists():
                return candidate
        return None

    def _ensure_dx12(self) -> None:
        dxgi = self.dx12 / "dxgi.dll"
        if not dxgi.is_file():
            source = self._pre_restore_file("dxgi.dll")
            if source is None:
                candidate = self.reshade_dir / "d3d12.dll"
                if candidate.is_file():
                    source = candidate
            if source is None:
                raise AppError(
                    ErrorCode.MODE_ASSET_MISSING,
                    "缺少 DX12 ReShade 代理",
                    hint="放入 ReShade Full Add-on 的 dxgi.dll，或保留 pre-restore 备份",
                    context={"expected": str(dxgi)},
                )
            shutil.copy2(source, dxgi)

        info = get_file_version_info(dxgi)
        product = info.get("ProductName") or info.get("FileDescription") or ""
        version = parse_version(info.get("FileVersion") or info.get("ProductVersion") or "")
        if "reshade" not in product.lower() or version < (6, 8, 0, 0):
            raise AppError(
                ErrorCode.RESHADE_NOT_FOUND,
                "DX12 资产的 dxgi.dll 不是 ReShade 6.8+",
                hint="换用 ReShade Full Add-on Support 的 dxgi.dll",
                context={"dll": str(dxgi), "product": product, "version": info},
            )

        addon = self.dx12 / "wwmi_dx12.addon64"
        runtime = self.dx12 / "wwmi_dx12"
        if not addon.is_file() or not runtime.is_dir():
            source_addon = self._pre_restore_file("wwmi_dx12.addon64")
            source_runtime = self._pre_restore_file("wwmi_dx12")
            if source_addon is None or source_runtime is None:
                raise AppError(
                    ErrorCode.MODE_ASSET_MISSING,
                    "缺少 WWMI-DX12 add-on 资产",
                    hint="保留 pre-restore 备份，或先用 --deploy 下载 wwmi-dx12",
                    context={"addon": str(addon), "runtime": str(runtime)},
                )
            if not addon.is_file():
                shutil.copy2(source_addon, addon)
            if not runtime.is_dir():
                shutil.copytree(
                    source_runtime,
                    runtime,
                    ignore=shutil.ignore_patterns("cache"),
                )

        if not (self.dx12 / "ReShade.ini").is_file():
            (self.dx12 / "ReShade.ini").write_text(
                "[GENERAL]\nPerformanceMode=0\n\n[ADDON]\nAddonPath=.\n\n[INPUT]\nKeyOverlay=36,0,0,0\n",
                encoding="utf-8",
            )
        if not (self.dx12 / "wwmi_dx12.ini").is_file():
            IniManager.upsert_file(
                self.dx12 / "wwmi_dx12.ini",
                "wwmi-dx12",
                {"wwmi_dir": str(self.wwmi_dir), "debug": 0},
                force_encoding="utf-16-le",
                force_bom=True,
            )
        for name, source in (
            ("Engine.ini", self.baseline / "Engine.ini"),
            ("UserEngine.ini", self.baseline / "UserEngine.ini"),
        ):
            target = self.dx12 / name
            if target.is_file() or not source.is_file():
                continue
            shutil.copy2(source, target)
            set_readonly(target, False)
        if (self.dx12 / "Engine.ini").is_file():
            IniManager.upsert_file(
                self.dx12 / "Engine.ini", "SystemSettings", DX12_ENGINE_CVARS
            )
        if (self.dx12 / "UserEngine.ini").is_file():
            IniManager.upsert_file(
                self.dx12 / "UserEngine.ini",
                "ConsoleVariables",
                DX12_USER_ENGINE_CVARS,
            )

    # ------------------------------------------------------------------ plans
    _PROXY_PIN_NAMES = {
        "dxgi.dll": "overtone-dxgi.dll",
        "d3d12.dll": "overtone-d3d12.dll",
        "version.dll": "overtone-start.dll",
        "dxcompiler.dll": "dxcompiler.dll",
        "overtone.settings.json": "overtone.settings.json",
    }

    def _baseline_is_overtone_contaminated(self) -> bool:
        """True when the frozen baseline was captured while Overtone was deployed.

        Older launchers froze the whole Win64 folder without filtering Overtone
        files, so ``modes/baseline`` can hold ``dxgi.dll``/``d3d12.dll``/
        ``dxcompiler.dll``/``overtone.settings.json`` from an old Overtone
        build.  Restoring those into Win64 makes Timbre 26.1231 refuse to
        overwrite ``d3d12.dll`` ("another tool's" / ``occupant_changed``).
        """
        cached = getattr(self, "_baseline_overtone_cached", None)
        if cached is not None:
            return bool(cached)
        contaminated = False
        try:
            if (self.baseline / "overtone.settings.json").is_file():
                contaminated = True
            if not contaminated:
                for name, pin_name in (
                    ("dxgi.dll", "overtone-dxgi.dll"),
                    ("d3d12.dll", "overtone-d3d12.dll"),
                    ("version.dll", "overtone-start.dll"),
                ):
                    candidate = self.baseline / name
                    if candidate.is_file() and is_overtone_file(
                        pin_name, candidate
                    ):
                        contaminated = True
                        break
        except OSError:
            contaminated = False
        self._baseline_overtone_cached = contaminated
        return contaminated

    def _baseline_usable(self, name: str, source: Path) -> bool:
        """Baseline files that must not go back into Win64 for DX11.

        A dxgi.dll that is ReShade (or Overtone's host) is DX12-only: XXMI
        injects WWMI's own ReShade d3d12.dll for DX11 and a second proxy
        aborts initialization.  The Overtone stub/dxcompiler/settings are
        equally foreign to the DX11 chain, but ``dx11_plan()`` may still
        leave ``dxgi.dll`` in place when the frozen baseline owns the same
        bytes and 3DMigoto redirects system DLL loads.  The other Overtone
        runtime pieces (``d3d12.dll``, ``version.dll``, ``dxcompiler.dll``,
        ``overtone.settings.json``) must never be restored to Win64: Timbre
        26.1231 treats a pre-existing foreign ``d3d12.dll`` as another
        tool's file and refuses to deploy.
        """
        if not source.is_file():
            return False
        if self._baseline_is_overtone_contaminated() and name in {
            "d3d12.dll",
            "version.dll",
            "dxcompiler.dll",
            "overtone.settings.json",
        }:
            return False
        if name == "dxgi.dll" and self._is_reshade_dxgi(source):
            return False
        pin_name = self._PROXY_PIN_NAMES.get(name)
        if pin_name and is_overtone_file(pin_name, source):
            return False
        return True

    def _is_baseline_copy(self, name: str, target: Path) -> bool:
        """True when *target* is exactly the frozen DX11 baseline file.

        A portable folder first run while Overtone was deployed freezes the
        Overtone host into ``modes/baseline``.  Win64 then already equals the
        DX11 baseline, so there is nothing to clean: deleting it made
        ``verify_plan()`` fail and turned every "start DX11" into a full mode
        switch that re-installed the frozen ``Engine.ini`` / ``d3dx_user.ini``
        over the live ones (0.2.30 never did this).  A different copy (for
        example Overtone re-deployed by Timbre after the baseline was frozen)
        is still removed.
        """
        pin_name = self._PROXY_PIN_NAMES.get(name)
        if not pin_name:
            return False
        baseline = self.baseline / name
        if not baseline.is_file() or not target.is_file():
            return False
        # Only the legacy dxgi host is intentionally left when it is byte-
        # identical to the frozen baseline (see test_baseline_owned_host...).
        # The Overtone d3d12 runtime/stub and stubs must be removed from Win64
        # so Timbre can deploy without a foreign-file refusal.
        if name != "dxgi.dll":
            return False
        if not is_overtone_file(pin_name, baseline):
            return False
        try:
            return sha256_file(baseline) == sha256_file(target)
        except OSError:
            return False

    def dx11_plan(
        self,
        *,
        restore_engine_configs: bool = True,
        restore_mod_configs: bool = True,
    ) -> ModePlan:
        """Files that turn Win64 back into the frozen DX11 layout.

        Only DX12 mode rewrites ``Engine.ini``/``UserEngine.ini``, so a
        normal switch back restores them only when the previous mode was
        DX12 (``restore_engine_configs``).  ``d3dx.ini``/``d3dx_user.ini``
        carry the user's live mod options and are not touched by any other
        mode, so a switch leaves them alone (``restore_mod_configs``);
        the explicit "restore DX11 baseline" action still restores both.
        """
        files: list[ModeFile] = []
        for name in BASELINE_FILES:
            source = self.baseline / name
            if not self._baseline_usable(name, source):
                target = self.game.win64 / name
                if self._is_baseline_copy(name, target):
                    continue
                # Also remove a copy already sitting in Win64 (e.g. Overtone
                # deployed from Timbre before this launcher ever ran).
                files.append(ModeFile(action="remove", target=target))
                continue
            files.append(
                ModeFile(
                    action="install",
                    target=self.game.win64 / name,
                    source=source,
                    sha256=sha256_file(source),
                    size=source.stat().st_size,
                )
            )
        config_targets: list[tuple[str, Path]] = []
        if restore_engine_configs:
            config_targets.extend(
                [
                    ("Engine.ini", self.game.engine_ini),
                    ("UserEngine.ini", self.game.user_engine_ini),
                ]
            )
        if restore_mod_configs:
            config_targets.extend(
                [
                    ("XXMI Launcher Config.json", self.xxmi_config),
                    ("d3dx.ini", self.d3dx_ini),
                    ("d3dx_user.ini", self.d3dx_user_ini),
                ]
            )
        for name, target in config_targets:
            source = self.baseline / name
            if source.is_file():
                files.append(
                    ModeFile(
                        action="install",
                        target=target,
                        source=source,
                        sha256=sha256_file(source),
                        size=source.stat().st_size,
                        volatile=True,
                    )
                )
        for name in DX12_REMOVE_FILES:
            files.append(ModeFile(action="remove", target=self.game.win64 / name))
        for chain_name in CHAIN_PROXY_NAMES:
            files.append(
                ModeFile(action="remove", target=self.game.win64 / chain_name)
            )
        return ModePlan(mode="dx11", files=files)

    def dx12_plan(self) -> ModePlan:
        files: list[ModeFile] = [
            ModeFile(
                action="install",
                target=self.game.win64 / "dxgi.dll",
                source=self.dx12 / "dxgi.dll",
                sha256=sha256_file(self.dx12 / "dxgi.dll"),
                size=(self.dx12 / "dxgi.dll").stat().st_size,
            ),
            ModeFile(action="remove", target=self.game.win64 / "d3d12.dll"),
            ModeFile(
                action="install",
                target=self.game.win64 / "ReShade.ini",
                source=self.dx12 / "ReShade.ini",
                sha256=sha256_file(self.dx12 / "ReShade.ini"),
                size=(self.dx12 / "ReShade.ini").stat().st_size,
            ),
            ModeFile(
                action="install",
                target=self.game.win64 / "wwmi_dx12.addon64",
                source=self.dx12 / "wwmi_dx12.addon64",
                sha256=sha256_file(self.dx12 / "wwmi_dx12.addon64"),
                size=(self.dx12 / "wwmi_dx12.addon64").stat().st_size,
            ),
            ModeFile(
                action="install",
                target=self.game.win64 / "wwmi_dx12",
                source=self.dx12 / "wwmi_dx12",
                kind="dir",
                sha256=dir_sha256(self.dx12 / "wwmi_dx12"),
            ),
            ModeFile(
                action="install",
                target=self.game.win64 / "wwmi_dx12.ini",
                source=self.dx12 / "wwmi_dx12.ini",
                sha256=sha256_file(self.dx12 / "wwmi_dx12.ini"),
                size=(self.dx12 / "wwmi_dx12.ini").stat().st_size,
            ),
        ]
        for name in ("Engine.ini", "UserEngine.ini"):
            source = self.dx12 / name
            target = self.game.engine_ini if name == "Engine.ini" else self.game.user_engine_ini
            if source.is_file():
                files.append(
                    ModeFile(
                        action="install",
                        target=target,
                        source=source,
                        sha256=sha256_file(source),
                        size=source.stat().st_size,
                        volatile=True,
                    )
                )
        for name in ("ReShade.log", "wwmi_dx12_addon.log", "wwmi_dx12_addon.prev.log", "wwmi_dx12_crash.log"):
            files.append(ModeFile(action="remove", target=self.game.win64 / name))
        for name in (*OVERTONE_DLSS5_FILES, *OVERTONE_DLSS5_CONFLICTS):
            files.append(ModeFile(action="remove", target=self.game.win64 / name))
        # Leftovers of a previous Overtone deploy would preload a second
        # D3D12 host in front of ReShade.
        files.append(
            ModeFile(action="remove", target=self.game.win64 / "overtone.settings.json")
        )
        if is_overtone_file("dxcompiler.dll", self.game.win64 / "dxcompiler.dll"):
            files.append(ModeFile(action="remove", target=self.game.win64 / "dxcompiler.dll"))
        if is_overtone_file("overtone-start.dll", self.game.win64 / "version.dll"):
            files.append(ModeFile(action="remove", target=self.game.win64 / "version.dll"))
        for chain_name in CHAIN_PROXY_NAMES:
            files.append(
                ModeFile(action="remove", target=self.game.win64 / chain_name)
            )
        return ModePlan(mode="dx12", files=files)

    def overtone_plan(self) -> ModePlan:
        self.ensure_overtone()
        problems = self.overtone_problems()
        if problems:
            raise AppError(
                ErrorCode.MODE_ASSET_MISSING,
                "缺少 Overtone 运行时资产",
                hint=(
                    "先运行一次 Timbre 让 Overtone 落盘，或在设置中指定 "
                    "%APPDATA%\\Overtone\\payload"
                ),
                context={"problems": problems[:8]},
            )
        files: list[ModeFile] = []
        for src, (dst, _pin) in OVERTONE_FILES.items():
            source = self.overtone / dst
            files.append(
                ModeFile(
                    action="install",
                    target=self.game.win64 / dst,
                    source=source,
                    sha256=sha256_file(source),
                    size=source.stat().st_size,
                )
            )
        extras = self._overtone_extras_plan()
        installed = {
            item.target.name for item in extras.files if item.action == "install"
        }
        for name in RESHADE_CHAIN_FILES:
            if name in installed:
                continue
            files.append(ModeFile(action="remove", target=self.game.win64 / name))
        files.extend(
            [
                ModeFile(action="remove", target=self.game.win64 / "ReShade.log"),
                ModeFile(action="remove", target=self.game.win64 / "wwmi_dx12_addon.log"),
                ModeFile(action="remove", target=self.game.win64 / "wwmi_dx12_addon.prev.log"),
                ModeFile(action="remove", target=self.game.win64 / "wwmi_dx12_crash.log"),
            ]
        )
        files.extend(extras.files)
        return ModePlan(mode="overtone", files=files)

    def _chain_available(self) -> bool:
        """Whether a ReShade proxy can be chained after Overtone."""
        source = self.reshade_chain_source
        return bool(
            self.reshade_chain
            and source is not None
            and source.is_file()
            and is_reshade_proxy(source)
        )

    def _overtone_reshade_ini(self) -> Path:
        """Path to the minimal ReShade.ini used by Overtone's chained ReShade."""
        target = self.modes / "overtone-reshade" / "ReShade.ini"
        target.parent.mkdir(parents=True, exist_ok=True)
        text = overtone_reshade_ini_text(self.overtone_dlss_hotkey)
        try:
            current = target.read_text(encoding="utf-8")
        except OSError:
            current = ""
        if current != text:
            target.write_text(text, encoding="utf-8")
        return target

    def _overtone_extras_plan(self) -> ModePlan:
        """ReShade chain + DLSS5 NR files deployed beside Overtone.

        Overtone owns ``dxgi.dll`` (up to 26.1224) or ``d3d12.dll``
        (26.1231+); ReShade is chained as the matching ``<base>.reshade.dll``
        and loads ``dlss5-nr.addon64`` from Win64.  When DLSS5 is disabled or
        the GPU cannot run it, stale chain/DLSS5 files are removed so Overtone
        returns to its plain layout.
        """
        files: list[ModeFile] = []
        win64 = self.game.win64
        chain_name = overtone_chain_proxy_name(win64)
        # Overtone 26.1231+ (standalone d3d12.dll runtime) and its chained
        # ReShade no longer coexist: ReShade's D3D12 hooks replace Overtone's
        # Present path, so Overtone stops seeing frames and the wardrobe/Home
        # overlay never opens while DLSS5 works.  Temporarily keep the new
        # runtime clean until upstream fixes the chain.
        d3d12_layout = chain_name == D3D12_CHAIN_PROXY_NAME
        if d3d12_layout and self.overtone_dlss5_enabled:
            startup_log.log(
                "overtone-dlss5: Overtone 26.1231+ 运行时暂不与链式 ReShade 共存，"
                "本次不部署 DLSS5，并清理旧链文件",
                "INFO",
            )
        bundle = select_bundle(
            self.payload_root,
            enabled=bool(self.overtone_dlss5_enabled and not d3d12_layout),
            generation=self.overtone_dlss5_generation,
            mfg_unlock=self.overtone_mfg_unlock,
        )
        chain_target = win64 / chain_name
        for other_chain in CHAIN_PROXY_NAMES:
            if other_chain != chain_name:
                files.append(
                    ModeFile(
                        action="remove", target=win64 / other_chain
                    )
                )
        chain_source = self.reshade_chain_source
        chain_wanted = bool(
            (self.reshade_chain or bundle.active) and not d3d12_layout
        )
        chain_ok = bool(
            chain_wanted
            and chain_source is not None
            and chain_source.is_file()
            and is_reshade_proxy(chain_source)
        )
        if chain_ok and chain_source is not None:
            files.append(
                ModeFile(
                    action="install",
                    target=chain_target,
                    source=chain_source,
                    sha256=sha256_file(chain_source),
                    size=chain_source.stat().st_size,
                )
            )
        elif bundle.active:
            raise AppError(
                ErrorCode.MODE_ASSET_MISSING,
                "缺少 Overtone 链式 ReShade 代理",
                hint=r"确认 payload\dx12\dxgi.dll 是 ReShade 6.8+ Full Add-on",
                context={"source": str(chain_source)},
            )
        else:
            files.append(ModeFile(action="remove", target=chain_target))

        if bundle.active:
            ini = self._overtone_reshade_ini()
            files.append(
                ModeFile(
                    action="install",
                    target=win64 / "ReShade.ini",
                    source=ini,
                    sha256=sha256_file(ini),
                    size=ini.stat().st_size,
                    volatile=True,
                )
            )
            pairs = (
                (bundle.addon, DLSS5_ADDON_NAME),
                (bundle.build_json, DLSS5_BUILD_JSON),
                (bundle.runtime, DLSS5_RUNTIME_NAME),
                (bundle.mfg, DLSS5_MFG_NAME),
            )
            for source, name in pairs:
                if source is None or not source.is_file():
                    continue
                files.append(
                    ModeFile(
                        action="install",
                        target=win64 / name,
                        source=source,
                        sha256=sha256_file(source),
                        size=source.stat().st_size,
                    )
                )
            if bundle.mfg is None:
                files.append(
                    ModeFile(action="remove", target=win64 / DLSS5_MFG_NAME)
                )
        else:
            for name in OVERTONE_DLSS5_FILES:
                files.append(ModeFile(action="remove", target=win64 / name))
        for name in OVERTONE_DLSS5_CONFLICTS:
            files.append(ModeFile(action="remove", target=win64 / name))
        return ModePlan(mode="overtone-extras", files=files)

    def ensure_overtone_extras(self) -> list[str]:
        """Idempotently deploy/clean Overtone's chained ReShade + DLSS5 files.

        Used by the native Timbre path, which deploys Overtone's five files
        itself and never runs ``install_plan``.  Existing files with the same
        hash are left alone; ``ReShade.ini`` is never overwritten once present
        so the DLSS5 add-on's own settings survive.
        """
        plan = self._overtone_extras_plan()
        win64 = self.game.win64
        if not win64.is_dir():
            return []
        changed: list[str] = []
        for item in plan.files:
            target = item.target
            if item.action == "remove":
                try:
                    if remove_path(target, ignore_locked=is_runtime_log(target)):
                        changed.append(f"-{target.name}")
                except OSError as exc:
                    startup_log.log(
                        f"overtone-dlss5: 移除失败 {target}: {exc}", "WARNING"
                    )
                continue
            if target.exists():
                if target.name == "ReShade.ini":
                    continue
                try:
                    if (
                        item.sha256
                        and target.is_file()
                        and sha256_file(target).lower() == item.sha256.lower()
                    ):
                        continue
                except OSError:
                    pass
            if item.source is None or not item.source.is_file():
                continue
            try:
                copy_file_atomic(item.source, target)
                changed.append(target.name)
            except OSError as exc:
                startup_log.log(
                    f"overtone-dlss5: 写入失败 {target}: {exc}", "WARNING"
                )
        apply_dlss_hotkey(win64 / "ReShade.ini", self.overtone_dlss_hotkey)
        if changed:
            startup_log.log(
                "overtone-dlss5: 已补齐受管文件: " + ", ".join(changed)
            )
        return changed

    def detect_mode(self) -> str | None:
        win64 = self.game.win64
        dxgi = win64 / "dxgi.dll"
        if not dxgi.is_file():
            return None
        baseline_dxgi = self.baseline / "dxgi.dll"
        if is_overtone_dxgi(dxgi):
            # A baseline frozen while Overtone was deployed makes DX11 and
            # Overtone byte-identical on disk.  Reporting "overtone" there
            # forced a full switch (backup + re-install of Engine.ini /
            # d3dx_user.ini) on every DX11 launch; returning None lets
            # ModeSwitcher fall back to the saved config.mode instead.
            if baseline_dxgi.is_file() and is_overtone_dxgi(baseline_dxgi):
                return None
            return "overtone"
        dx12_dxgi = self.dx12 / "dxgi.dll"
        if (
            (win64 / "wwmi_dx12.addon64").is_file()
            and dx12_dxgi.is_file()
            and sha256_file(dxgi) == sha256_file(dx12_dxgi)
        ):
            return "dx12"
        if (
            baseline_dxgi.is_file()
            and not self._is_reshade_dxgi(baseline_dxgi)
            and sha256_file(dxgi) == sha256_file(baseline_dxgi)
        ):
            return "dx11"
        return None

    def all_switch_targets(self) -> list[Path]:
        if self.overtone_only:
            # No DX11/DX12 asset set exists in the slim bundle, so those plans
            # would raise.  Overtone only ever writes these Win64 names.
            return [
                self.game.win64 / name for name in OVERTONE_WIN64_FILES
            ] + [self.xxmi_config, self.d3dx_ini, self.d3dx_user_ini]
        targets: list[Path] = []
        for plan in (self.dx11_plan(), self.dx12_plan()):
            targets.extend(plan.targets())
        # Overtone is optional and its plan stages a 64 MiB payload, so back up
        # the fixed Win64 names directly (whatever Timbre left included).
        targets.extend(
            [
                self.xxmi_config,
                self.d3dx_ini,
                self.d3dx_user_ini,
                self.game.win64 / CHAIN_PROXY_NAME,
                self.game.win64 / D3D12_CHAIN_PROXY_NAME,
                self.game.win64 / "ReShade.ini",
                *(
                    self.game.win64 / name
                    for name in (*OVERTONE_DLSS5_FILES, *OVERTONE_DLSS5_CONFLICTS)
                ),
                *(self.game.win64 / name for name in OVERTONE_WIN64_FILES),
            ]
        )
        unique: dict[str, Path] = {}
        for target in targets:
            unique[str(target).lower()] = target
        return list(unique.values())

    # ------------------------------------------------------------------ install
    @staticmethod
    def install_plan(plan: ModePlan) -> None:
        for item in plan.files:
            if item.action == "remove":
                remove_path(item.target, ignore_locked=is_runtime_log(item.target))
                continue
            if item.source is None:
                raise AppError(
                    ErrorCode.MODE_ASSET_MISSING,
                    f"模式资产缺失：{item.target.name}",
                )
            if item.kind == "dir":
                if item.target.exists():
                    shutil.rmtree(item.target)
                shutil.copytree(
                    item.source,
                    item.target,
                    ignore=shutil.ignore_patterns("cache"),
                )
            else:
                copy_file_atomic(item.source, item.target)
                if item.target.name == "Engine.ini":
                    set_readonly(item.target, False)

    @staticmethod
    def verify_plan(plan: ModePlan) -> list[str]:
        problems: list[str] = []
        for item in plan.files:
            if item.action == "remove":
                # A locked log may legitimately survive the switch; it is not
                # part of the injection chain and must not fail verification.
                if item.target.exists() and not is_runtime_log(item.target):
                    problems.append(f"未移除：{item.target}")
                continue
            if not item.target.exists():
                problems.append(f"缺失：{item.target}")
                continue
            if item.volatile:
                # The game/XXMI rewrites these on start; only presence matters.
                continue
            if item.kind == "dir":
                if dir_sha256(item.target) != item.sha256:
                    problems.append(f"目录哈希不一致：{item.target}")
            else:
                if sha256_file(item.target) != item.sha256:
                    problems.append(f"哈希不一致：{item.target}")
        return problems
