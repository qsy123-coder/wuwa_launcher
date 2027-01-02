from __future__ import annotations

from pathlib import Path
from typing import Callable

from .backup import BackupService
from .config import AppConfig, AppPaths
from .deployer import Deployer
from .dx11_injector import Dx11Launcher
from .dx12_mode import Dx12Launcher
from .errors import AppError, ErrorCode
from .launcher import LaunchService
from .mode_assets import ModeAssetStore
from .mode_switcher import ModeSwitcher
from .overtone_mode import OvertoneLauncher
from .overtone_mods import set_official_mode
from .paths import (
    build_game_paths,
    detect_wwmi_dirs,
    detect_xxmi_exe,
    normalize_game_path,
)
from .process_guard import ProcessGuard


class DualModeService:
    """Facade used by the GUI and CLI for DX11/DX12 switching."""

    def __init__(
        self,
        config: AppConfig,
        paths: AppPaths,
        backup: BackupService,
        deployer: Deployer,
        require_admin: bool = True,
        require_frame_modules: bool = False,
        payload_root: Path | None = None,
        overtone_only: bool = False,
    ) -> None:
        self.config = config
        self.paths = paths
        self.backup = backup
        self.deployer = deployer
        self.require_admin = require_admin
        self.require_frame_modules = require_frame_modules
        self.payload_root = Path(payload_root) if payload_root else None
        self.overtone_only = bool(overtone_only)

    def _resolve(self) -> tuple:
        game_root = normalize_game_path(self.config.game_root) if self.config.game_root else None
        if game_root is None:
            raise AppError(
                ErrorCode.GAME_NOT_FOUND,
                "未检测到游戏目录",
                hint="在设置中选择游戏根目录",
            )
        game = build_game_paths(game_root)
        if self.overtone_only:
            # The slim bundle has no XXMI.  Overtone only needs a library
            # folder; data\XXMI\WWMI keeps Timbre, the mod manager and
            # Overtone's settings.ini on the usual layout.
            wwmi = Path(self.paths.base) / "XXMI" / "WWMI"
            (wwmi / "Mods").mkdir(parents=True, exist_ok=True)
            self.config.wwmi_dir = str(wwmi)
        else:
            wwmi = Path(self.config.wwmi_dir) if self.config.wwmi_dir else None
            if wwmi is None or not (wwmi / "d3dx.ini").is_file():
                detected = detect_wwmi_dirs(game.root)
                if not detected or detected[0].path is None:
                    raise AppError(
                        ErrorCode.WWMI_NOT_FOUND,
                        "未检测到 WWMI 目录",
                        hint="在设置中选择包含 d3dx.ini 与 Core\\WWMI 的目录",
                    )
                wwmi = detected[0].path
                self.config.wwmi_dir = str(wwmi)
        official = bool(getattr(self.config, "overtone_official", False))
        # Every description helper below reads this flag: in official mode a
        # present description is trusted regardless of its format, nothing is
        # quarantined, and the library marker is left to the official Timbre.
        set_official_mode(official)
        store = ModeAssetStore(
            self.paths.base,
            game,
            wwmi,
            reshade_dir=wwmi / "reshade",
            require_legacy_proxy=not self.config.portable,
            overtone_payload=(
                Path(self.config.overtone_payload)
                if self.config.overtone_payload
                else None
            ),
            overtone_bundled=(
                None
                if official
                else (
                    self.payload_root / "overtone"
                    if self.payload_root is not None
                    else None
                )
            ),
            overtone_allow_drift=bool(
                self.config.overtone_allow_drift or official
            ),
            overtone_official=official,
            # Overtone never chains ReShade: the DX11/DX12 payload keeps its
            # ReShade, but the Overtone plan removes dxgi.reshade.dll and does
            # not apply filter settings.
            reshade_chain=False,
            reshade_chain_source=self.paths.modes / "dx12" / "dxgi.dll",
            overtone_only=self.overtone_only,
            payload_root=self.payload_root,
            overtone_dlss5_enabled=bool(
                getattr(self.config, "overtone_dlss5_enabled", True)
            ),
            overtone_dlss5_generation=str(
                getattr(self.config, "overtone_dlss5_generation", "auto") or "auto"
            ),
            overtone_mfg_unlock=bool(
                getattr(self.config, "overtone_mfg_unlock", True)
            ),
            overtone_dlss_hotkey=str(
                getattr(self.config, "overtone_dlss_hotkey", "36,0,0,0")
                or "36,0,0,0"
            ),
        )
        guard = ProcessGuard()
        xxmi_exe = (
            Path(self.config.xxmi_exe)
            if self.config.xxmi_exe
            else detect_xxmi_exe()
        )
        dx11 = Dx11Launcher(
            self.config,
            game,
            wwmi,
            guard,
            xxmi_exe=xxmi_exe,
            require_admin=self.require_admin,
            require_frame_modules=self.require_frame_modules,
        )
        dx12 = Dx12Launcher(
            self.config,
            game,
            LaunchService(self.config, self.deployer),
        )
        overtone = OvertoneLauncher(
            self.config,
            game,
            managed_mods=[
                wwmi / "Mods",
                Path(self.paths.base) / "XXMI" / "WWMI" / "Mods",
            ],
            # Portable builds only manage their own bundled backend.
            timbre_dir=(
                self.payload_root / "timbre"
                if self.payload_root is not None
                else None
            ),
            intake_state=Path(self.paths.base) / "overtone-intake.json",
            payload_root=self.payload_root,
            # Share the launcher's description vault, so a Mod JASM wipes is
            # restored by the bridge exactly as the GUI does.
            cache_root=self.paths.cache,
            config_path=self.paths.config,
            asset_store=store,
        )
        switcher = ModeSwitcher(
            self.config,
            self.paths,
            store,
            self.backup,
            guard,
            dx11,
            dx12,
            overtone_launcher=overtone,
            require_admin=self.require_admin,
        )
        return game, wwmi, store, switcher

    def prepare(self) -> dict[str, object]:
        game, wwmi, store, switcher = self._resolve()
        store.ensure()
        detected = store.detect_mode()
        if detected and self.config.mode != detected:
            self.config.mode = detected
            self.config.save(self.paths.config)
        return {
            "game": str(game.root),
            "wwmi": str(wwmi),
            "mode": self.config.mode,
            "detected_mode": detected,
            "baseline": str(store.baseline),
            "dx12_assets": str(store.dx12),
            "overtone_assets": str(store.overtone),
            "overtone_ready": store.overtone_ready()[0],
        }

    def status(self) -> dict[str, object]:
        _, _, _, switcher = self._resolve()
        return switcher.status()

    # ---------------------------------------------------------- native update
    def _native_overtone_launcher(self):
        _, _, _, switcher = self._resolve()
        launcher = switcher.overtone_launcher
        if launcher is None or not launcher.native_enabled():
            return None
        return launcher

    def current_timbre_version(self) -> str:
        """Locally installed Timbre/Overtone version for the launcher UI."""
        try:
            launcher = self._native_overtone_launcher()
            if launcher is None:
                return ""
            getter = getattr(launcher, "timbre_version", None)
            return str(getter() if callable(getter) else "")
        except Exception:
            return ""

    def current_overtone_version(self) -> str:
        """Local Overtone runtime version for the version chip."""
        try:
            launcher = self._native_overtone_launcher()
            if launcher is None:
                return ""
            getter = getattr(launcher, "current_overtone_version", None)
            return str(getter() if callable(getter) else "")
        except Exception:
            return ""

    def check_overtone_update(self) -> dict[str, object]:
        """Check upstream Timbre/Overtone updates via the native backend."""
        try:
            launcher = self._native_overtone_launcher()
            if launcher is None:
                return {"error": "Overtone 原生后端未启用"}
            return launcher.native_check_updates()
        except Exception as exc:
            return {"error": str(exc)}

    def native_mods_root(self):
        """Read Timbre's configured Mods root without starting/provisioning it.

        Dragging a Mod in should not wait on a hidden Timbre startup or the
        launch page's update check holding the IPC lock; extraction happens
        first, then ``native_mod_service()`` is used for the hot import.
        """
        import json
        import os

        appdata = os.environ.get("APPDATA", "")
        if not appdata:
            return None
        path = Path(appdata) / "com.timbre.app" / "games" / "wuwa" / "config.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict):
            return None
        value = str(data.get("mods_root") or "").strip()
        if not value:
            return None
        root = Path(value)
        return root if root.is_dir() else None

    def replace_native_library(self, path: Path) -> dict[str, object]:
        # The previous root can be invalid, so do not provision it first.
        from .overtone_mode import set_overtone_library

        launcher = self._native_overtone_launcher()
        if launcher is None or not path.is_dir():
            raise ValueError("请选择已有的 Mod 库目录")
        return set_overtone_library(path, launcher.game.root, launcher.native_service())

    def native_mod_service(self):
        """The native TimbreService used by the Mod management window."""
        launcher = self._native_overtone_launcher()
        if launcher is None:
            return None
        launcher.native_provision()
        return launcher.native_service()

    def install_overtone_update(self, on_progress=None) -> object:
        """Install a Timbre/Overtone update using the official mirror."""
        launcher = self._native_overtone_launcher()
        if launcher is None:
            raise AppError(
                ErrorCode.SWITCH_FAILED,
                "Overtone 原生后端未启用",
            )
        if on_progress is not None:
            return launcher.native_install_update(on_progress=on_progress)
        return launcher.native_install_update()

    def switch(
        self,
        target: str,
        launch: bool = True,
        on_status: Callable[[str], None] | None = None,
    ) -> dict[str, object]:
        if self.overtone_only and target != "overtone":
            raise AppError(
                ErrorCode.SWITCH_FAILED,
                "这个便携包只包含 DX12 Overtone 模式",
                hint="需要 DX11 / DX12 时下载完整便携包",
            )
        if target == "dx11" and self.payload_root is not None and self.config.wwmi_dir:
            # clean_conflicts() is gated by a once-per-version marker; a tree
            # that is re-copied or lost the RenoDX add-on afterwards would
            # start the game without it and time out with E033.  Refill the
            # managed files from the payload before every DX11 launch.
            from .conflict_cleaner import ensure_managed_reshade
            from .dlss5_runtime import select_runtime

            ensure_managed_reshade(
                self.config.wwmi_dir,
                self.payload_root,
                select_runtime(self.payload_root),
            )
        _, _, _, switcher = self._resolve()
        return switcher.switch(target, launch=launch, on_status=on_status)

    def launch_current(
        self, on_status: Callable[[str], None] | None = None
    ) -> dict[str, object]:
        # The deployed DLLs may still belong to the previous mode.
        mode = "overtone" if self.overtone_only else self.config.mode
        if mode not in {"dx11", "dx12", "overtone"}:
            mode = self._resolve()[3].current_mode()
        return self.switch(mode, launch=True, on_status=on_status)

    def restore_baseline(
        self, on_status: Callable[[str], None] | None = None
    ) -> dict[str, object]:
        _, _, _, switcher = self._resolve()
        return switcher.restore_baseline(on_status=on_status)
