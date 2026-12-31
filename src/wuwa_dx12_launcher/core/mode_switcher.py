from __future__ import annotations

import time
from datetime import datetime
from pathlib import Path
from typing import Callable

from . import startup_log
from .backup import BackupService
from .config import AppConfig, AppPaths
from .dx11_injector import Dx11Launcher
from .dx12_mode import Dx12Launcher
from .errors import AppError, ErrorCode
from .mode_assets import ModeAssetStore, ModePlan, remove_path
from .overtone_mode import OvertoneLauncher
from .process_guard import ProcessGuard
from .win32 import is_admin

MODES = {"dx11", "dx12", "overtone"}


class ModeSwitcher:
    def __init__(
        self,
        config: AppConfig,
        paths: AppPaths,
        store: ModeAssetStore,
        backup: BackupService,
        process_guard: ProcessGuard,
        dx11_launcher: Dx11Launcher,
        dx12_launcher: Dx12Launcher,
        overtone_launcher: OvertoneLauncher | None = None,
        require_admin: bool = True,
    ) -> None:
        self.config = config
        self.paths = paths
        self.store = store
        self.backup = backup
        self.process_guard = process_guard
        self.dx11_launcher = dx11_launcher
        self.dx12_launcher = dx12_launcher
        self.overtone_launcher = overtone_launcher
        self.require_admin = require_admin

    def current_mode(self) -> str:
        return self.store.detect_mode() or (
            self.config.mode if self.config.mode in MODES else "dx11"
        )

    def _plan(self, mode: str, current: str | None = None) -> ModePlan:
        if mode == "dx11":
            # Only DX12 rewrites the game's Engine.ini; d3dx_user.ini holds
            # the user's live mod options and must survive a normal switch.
            # (The explicit "restore DX11 baseline" still restores both.)
            return self.store.dx11_plan(
                restore_engine_configs=(current == "dx12"),
                restore_mod_configs=False,
            )
        if mode == "overtone":
            return self.store.overtone_plan()
        return self.store.dx12_plan()

    def _launch(self, mode: str, on_status: Callable[[str], None] | None) -> dict[str, object]:
        tier = self.config.resource_tier
        if mode == "dx11":
            return self.dx11_launcher.launch(
                tier, self.config.extra_args, on_status=on_status
            )
        if mode == "overtone":
            if self.overtone_launcher is None:
                raise AppError(
                    ErrorCode.MODE_ASSET_MISSING,
                    "Overtone 启动器未初始化",
                    hint="重启启动器后再试",
                )
            return self.overtone_launcher.launch(
                tier, self.config.extra_args, on_status=on_status
            )
        return self.dx12_launcher.launch(
            tier, self.config.extra_args, on_status=on_status
        )

    def switch(
        self,
        target: str,
        launch: bool = True,
        on_status: Callable[[str], None] | None = None,
    ) -> dict[str, object]:
        if target not in MODES:
            raise AppError(ErrorCode.SWITCH_FAILED, f"未知模式：{target}")
        if self.require_admin and not is_admin():
            raise AppError(
                ErrorCode.ADMIN_REQUIRED,
                "切换模式/原生注入需要管理员权限",
                hint="以管理员身份运行启动器，或使用预提升的测试 runner",
            )

        if (
            target == "overtone"
            and self.overtone_launcher is not None
            and self.overtone_launcher.native_enabled()
        ):
            return self._switch_native_overtone(target, launch, on_status)

        self.store.ensure()
        current = self.current_mode()
        if on_status:
            on_status(f"当前模式：{current}；目标：{target}")
        if current == target:
            problems = self.store.verify_plan(self._plan(target, current))
            if not problems:
                if on_status:
                    on_status(f"{target} 已就绪，结束旧进程后直接启动")
                stopped = self.process_guard.stop()
                if on_status and stopped:
                    on_status(f"已结束进程：{stopped}")
                result = self._launch(target, on_status) if launch else {"mode": target}
                self.config.mode = target
                self.config.save(self.paths.config)
                return {"from": current, "to": target, "switched": False, "result": result}
            if on_status:
                on_status(f"{target} 文件不完整，重新安装")

        stopped = self.process_guard.stop()
        if on_status and stopped:
            on_status(f"已结束进程：{stopped}")
        if (
            current == "overtone"
            and target != "overtone"
            and self.overtone_launcher is not None
            and self.overtone_launcher.native_enabled()
        ):
            try:
                self.overtone_launcher.native_remove_runtime()
            except Exception as exc:
                startup_log.log(
                    f"mode-switch: Timbre 原生 remove_runtime 失败: {exc}",
                    "WARNING",
                )

        backup_dir = self.backup.create(
            self.store.all_switch_targets(), tag=f"switch-{current}-to-{target}"
        )
        plan = self._plan(target, current)
        absent_before = [item for item in plan.targets() if not item.exists()]
        try:
            if on_status:
                on_status(f"安装 {target} 文件 ...")
            self.store.install_plan(plan)
            problems = self.store.verify_plan(plan)
            if problems:
                raise AppError(
                    ErrorCode.MODE_VERIFY_FAILED,
                    f"{target} 文件校验失败",
                    hint="检查模式资产与权限",
                    context={"problems": problems[:20]},
                )
            result: dict[str, object] = {"mode": target}
            if launch:
                if on_status:
                    on_status(f"启动 {target} ...")
                result = self._launch(target, on_status)
            self.config.mode = target
            self.config.last_game_launch = datetime.now().isoformat(timespec="seconds")
            self.config.save(self.paths.config)
            return {
                "from": current,
                "to": target,
                "switched": True,
                "backup": str(backup_dir) if backup_dir else "",
                "result": result,
            }
        except Exception as exc:
            try:
                self.process_guard.stop()
            except Exception:
                pass
            if backup_dir is not None:
                try:
                    self.backup.restore(backup_dir)
                except Exception:
                    pass
            for path in absent_before:
                try:
                    remove_path(path)
                except Exception:
                    pass
            self.config.mode = current
            try:
                self.config.save(self.paths.config)
            except Exception:
                pass
            if isinstance(exc, AppError):
                raise AppError(
                    ErrorCode.SWITCH_FAILED,
                    f"切换到 {target} 失败，已回滚到 {current}",
                    hint="查看日志与错误详情；可手动恢复备份",
                    detail=str(exc),
                    context={"backup": str(backup_dir) if backup_dir else ""},
                ) from exc
            raise AppError(
                ErrorCode.SWITCH_FAILED,
                f"切换到 {target} 失败，已回滚到 {current}",
                hint="查看日志与错误详情",
                detail=str(exc),
                context={"backup": str(backup_dir) if backup_dir else ""},
            ) from exc

    def _switch_native_overtone(
        self,
        target: str,
        launch: bool,
        on_status: Callable[[str], None] | None,
    ) -> dict[str, object]:
        """Switch to Overtone through Timbre's native backend."""
        self.store.ensure()
        current = self.current_mode()
        if on_status:
            on_status(
                f"当前模式：{current}；目标：{target}（Timbre 原生）"
            )
        stopped = self.process_guard.stop()
        if on_status and stopped:
            on_status(f"已结束进程：{stopped}")

        backup_dir = None
        try:
            backup_dir = self.backup.create(
                self.store.all_switch_targets(),
                tag=f"switch-{current}-to-{target}",
            )
        except Exception as exc:
            startup_log.log(
                f"mode-switch: 备份旧模式文件失败（继续切换）: {exc}",
                "WARNING",
            )
        try:
            if on_status:
                on_status("部署 Overtone 运行时（Timbre 原生）...")
            steps = self.overtone_launcher.native_deploy(on_status)
            try:
                self.store.ensure_overtone_extras()
            except Exception as exc:
                startup_log.log(
                    f"mode-switch: 部署 Overtone DLSS5 组件失败: {exc}",
                    "WARNING",
                )
            result: dict[str, object] = {
                "mode": target,
                "native": True,
                "deploy_steps": steps,
            }
            if launch:
                if on_status:
                    on_status("启动 DX12 Overtone ...")
                result = self._launch(target, on_status)
            self.config.mode = target
            self.config.last_game_launch = datetime.now().isoformat(
                timespec="seconds"
            )
            self.config.save(self.paths.config)
            return {
                "from": current,
                "to": target,
                "switched": current != target,
                "backup": str(backup_dir) if backup_dir else "",
                "result": result,
            }
        except Exception as exc:
            try:
                self.process_guard.stop()
            except Exception:
                pass
            # Native Timbre tracks the Win64 runtime files it deployed.  Do
            # NOT restore the pre-switch backup over them here: overwriting
            # d3d12.dll behind Timbre's back made its next play_game fail with
            # ``occupant_changed``.  The snapshot stays on disk for manual
            # recovery, and the DX11 fallback cleans runtime files through
            # Timbre's own remove_runtime first.
            self.config.mode = current
            try:
                self.config.save(self.paths.config)
            except Exception:
                pass
            if isinstance(exc, AppError):
                raise
            raise AppError(
                ErrorCode.SWITCH_FAILED,
                f"切换到 {target} 失败，已回滚到 {current}",
                hint="查看日志与错误详情",
                detail=str(exc),
                context={"backup": str(backup_dir) if backup_dir else ""},
            ) from exc

    def restore_baseline(self, on_status: Callable[[str], None] | None = None) -> dict[str, object]:
        if self.require_admin and not is_admin():
            raise AppError(
                ErrorCode.ADMIN_REQUIRED,
                "恢复基线需要管理员权限",
                hint="以管理员身份运行启动器",
            )
        self.store.ensure()
        self.process_guard.stop()
        self.backup.create(
            self.store.all_switch_targets(), tag="before-restore-baseline"
        )
        # Tell native Timbre to remove its runtime files before the DX11 plan
        # touches Win64.  Otherwise the plan overwrites d3d12.dll behind
        # Timbre's back and the next Overtone launch gets occupant_changed.
        # Do not start Timbre just to clean up when the game never had
        # Overtone deployed (e.g. a DX12-only failure).
        if (
            self.overtone_launcher is not None
            and self.overtone_launcher.native_enabled()
        ):
            from .overtone_mode import (
                is_overtone_d3d12_runtime,
                is_overtone_dxgi,
            )

            win64 = Path(self.store.game.win64)
            overtone_present = bool(
                getattr(self.config, "mode", "") == "overtone"
                or self.store.detect_mode() == "overtone"
                or is_overtone_dxgi(win64 / "dxgi.dll")
                or is_overtone_d3d12_runtime(win64 / "d3d12.dll")
            )
            if overtone_present:
                try:
                    self.overtone_launcher.native_remove_runtime()
                except Exception as exc:
                    startup_log.log(
                        f"restore-baseline: Timbre remove_runtime 失败: {exc}",
                        "WARNING",
                    )
        plan = self.store.dx11_plan()
        self.store.install_plan(plan)
        problems = self.store.verify_plan(plan)
        if problems:
            raise AppError(
                ErrorCode.MODE_VERIFY_FAILED,
                "DX11 基线恢复校验失败",
                hint="检查 baseline 与 Win64 权限",
                context={"problems": problems[:20]},
            )
        self.config.mode = "dx11"
        self.config.save(self.paths.config)
        if on_status:
            on_status("已恢复 DX11 基线（XXMI + 注入库状态）")
        return {"mode": "dx11", "restored": True}

    def status(self) -> dict[str, object]:
        self.store.ensure()
        native_state: dict | None = None
        native_enabled = (
            self.overtone_launcher is not None
            and self.overtone_launcher.native_enabled()
        )
        if native_enabled:
            try:
                native_state = self.overtone_launcher.native_service().standing()
                overtone_ready = True
                overtone_detail = ""
                overtone_deployed = bool(native_state.get("deployed"))
            except Exception as exc:
                native_state = {"error": f"{type(exc).__name__}: {exc}"}
                overtone_ready = False
                overtone_detail = str(exc)
                overtone_deployed = False
        else:
            overtone_ready, overtone_detail = self.store.overtone_ready()
            overtone_deployed = not self.store.overtone_deployed_problems()
        tiers: dict[str, object] = {}
        game_root = getattr(self.config, "game_root", "") or ""
        if game_root:
            try:
                from .paths import detect_tiers

                tiers = {
                    "selected": self.config.resource_tier,
                    "user_set": bool(
                        getattr(self.config, "resource_tier_user_set", False)
                    ),
                    "installed": [
                        tier.name
                        for tier in detect_tiers(Path(game_root))
                        if tier.installed
                    ],
                }
            except Exception as exc:
                tiers = {"error": f"{type(exc).__name__}: {exc}"}
        return {
            "detected_mode": self.store.detect_mode(),
            "config_mode": self.config.mode,
            "tiers": tiers,
            "dx11_problems": self.store.verify_plan(self.store.dx11_plan()),
            "dx12_problems": self.store.verify_plan(self.store.dx12_plan()),
            "overtone_problems": [] if overtone_ready else [overtone_detail],
            "overtone_assets": str(self.store.overtone),
            "overtone_plan_ready": overtone_ready,
            "overtone_deployed": overtone_deployed,
            "overtone_native": native_enabled,
            "overtone_state": native_state,
            "baseline": str(self.store.baseline),
            "dx12_assets": str(self.store.dx12),
        }
