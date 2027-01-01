from __future__ import annotations

import filecmp
import shutil
import time
from pathlib import Path

from . import __version__
from .core import startup_log
from .core.backup import BackupService
from .core.bootstrap import BootstrapService
from .core.conflict_cleaner import clean_conflicts
from .core.dlss5_runtime import select_runtime
from .core.config import AppConfig, AppPaths
from .core.path_memory import remember_paths, restore_paths
from .core.deployer import Deployer
from .core.diagnostics import install_tk_hooks, log_error, setup_logging
from .core.errors import AppError
from .core.launcher import LaunchService
from .core.mode_service import DualModeService
from .core.paths import (
    build_game_paths,
    expected_xxmi_exe,
    is_xxmi_ready,
    missing_xxmi_parts,
    normalize_game_path,
    xxmi_root_from_wwmi,
)
from .core.portable_paths import PortablePaths, is_portable


class Application:
    def __init__(self) -> None:
        startup_log.mark_phase("app-init")
        self.startup_error: AppError | None = None
        self._conflicts_checked = False
        try:
            self.portable = PortablePaths.create() if is_portable() else None
        except BaseException as exc:
            startup_log.log_exception(exc, "便携路径探测失败")
            raise
        startup_log.log(
            f"app: portable={bool(self.portable)}"
            + (
                f" root={self.portable.root} data={self.portable.data}"
                if self.portable
                else ""
            )
        )

        try:
            self.paths = AppPaths(base=self.portable.data) if self.portable else AppPaths()
            self.paths.ensure()
        except BaseException as exc:
            startup_log.log_exception(exc, "数据目录创建失败")
            raise
        startup_log.log(f"app: data dir={self.paths.base}")

        try:
            self.config = AppConfig.load(self.paths.config)
            restore_paths(self.config)
            remember_paths(self.config)
        except AppError as exc:
            self.config = AppConfig()
            self.startup_error = exc
            log_error("读取配置失败，已使用默认配置", exc)

        try:
            setup_logging(self.paths.logs, self.config.debug_log)
        except BaseException as exc:
            startup_log.log_exception(exc, "初始化日志失败")
            raise
        startup_log.mark_phase("logging-ready", logs=str(self.paths.logs))

        from .core.overtone_mods import set_official_mode

        set_official_mode(bool(getattr(self.config, "overtone_official", False)))
        self.backup = BackupService(self.paths.backups, keep=self.config.backup_keep)
        self.deployer = Deployer(self.config, self.paths, self.backup)
        self.launcher = LaunchService(self.config, self.deployer)
        self.dual_mode = DualModeService(
            self.config,
            self.paths,
            self.backup,
            self.deployer,
            payload_root=self.portable.payload if self.portable else None,
            overtone_only=bool(self.portable and self.portable.overtone_only),
        )
        self.bootstrap = (
            BootstrapService(self.portable, self.config) if self.portable else None
        )
        # Before any status probe or prepare can touch the game/XXMI, record
        # what the user's environment looks like.
        self.capture_first_run()
        self.gui_window = None
        self.key_menu = None
        # Mods installed while the game is running wait for the next Overtone
        # launch; the UI shows them so the user can restart with one click.
        self.pending_intake: list[str] = []
        # Last Timbre attempt per Mod path (monotonic seconds), so a folder
        # JASM keeps touching is not re-imported every reconcile tick.
        self._intake_last: dict[str, float] = {}
        # Set by cli._run_gui; released before an in-app admin relaunch so the
        # elevated child does not see a second instance and exit.
        self.app_mutex = None
        startup_log.mark_phase("app-ready")

    @property
    def timbre_bundle(self) -> Path | None:
        """The Timbre copy shipped in the portable payload, if present."""
        if bool(getattr(self.config, "overtone_official", False)):
            # The bundled Timbre is the pinned 26.1224.0 (updater disabled);
            # official mode must use the official build the user installed.
            return None
        portable = getattr(self, "portable", None)
        if portable is None:
            return None
        path = Path(portable.payload) / "timbre"
        return path if (path / "timbre.exe").is_file() else None

    def save_config(self) -> None:
        self.config.save(self.paths.config)
        remember_paths(self.config)

    def _avoid_non_ascii_xxmi(self) -> None:
        """Warn about a CJK XXMI path without overriding the user's choice.

        3DMigoto/XXMI may fail to load from a path like ``C:\\新建文件夹\\XXMI``
        (the game exits right after swap-chain creation), but the launcher no
        longer replaces the folder the user picked in settings: that made a
        selected Chinese path look like it "could not be changed", with the
        field silently snapping back to the bundle.  Keep the path and let the
        existing launch-failure fallback offer the bundled XXMI.
        """
        portable = self.portable
        if portable is None or not self.config.wwmi_dir:
            return
        root = xxmi_root_from_wwmi(self.config.wwmi_dir)
        if str(root).isascii():
            return
        try:
            if root.resolve() == portable.xxmi.resolve():
                return
        except OSError:
            pass
        startup_log.log(
            "app: XXMI 路径含非 ASCII 字符，仍按用户选择启动: "
            f"{root}；若 DX11 启动后立即退出，请改用纯英文路径或内置 XXMI",
            "WARNING",
        )

    def _reset_conflict_markers(self) -> None:
        if self.portable is None:
            return
        for marker in self.portable.data.glob("conflicts-cleaned-*"):
            try:
                marker.unlink()
            except OSError:
                pass
        self._conflicts_checked = False

    def prefer_bundled_xxmi(self) -> bool:
        """Switch from a user-selected XXMI to the known-good bundle.

        Called after a launch failure (game exited immediately / E032).  Returns
        True when the config was changed, so the UI can offer one retry.
        """
        portable = self.portable
        if portable is None:
            return False
        bundled = portable.xxmi
        needs_extract = False
        if not is_xxmi_ready(bundled):
            # A fresh portable that reused a user XXMI never released
            # payload\XXMI into data\XXMI.  Refusing to switch here made the
            # E021 fallback skip the bundled tree entirely and jump straight
            # to the runtime swap (PC114-...-201952).  Switch anyway when the
            # payload copy is complete; bootstrap extracts it on the retry.
            if missing_xxmi_parts(portable.payload / "XXMI"):
                startup_log.log(
                    "app: 内置 XXMI 未释放，且 payload\\XXMI 不完整，跳过内置 XXMI 回退",
                    "WARNING",
                )
                return False
            needs_extract = True
        current = Path(self.config.wwmi_dir) if self.config.wwmi_dir else None
        try:
            if (
                not needs_extract
                and current is not None
                and current.resolve() == (bundled / "WWMI").resolve()
            ):
                return False
        except OSError:
            pass
        startup_log.log(
            f"app: 自选 XXMI 启动失败，切换为内置 XXMI: {bundled}"
            + ("（首次使用，准备阶段释放）" if needs_extract else ""),
            "WARNING",
        )
        self.config.wwmi_dir = str(bundled / "WWMI")
        self.config.xxmi_exe = str(expected_xxmi_exe(bundled / "WWMI"))
        self.config.use_bundled_xxmi = True
        if needs_extract:
            self.config.bootstrapped = False
        self.save_config()
        self._reset_conflict_markers()
        return True

    def runtime_fallback(self) -> bool:
        """Replace the active per-generation NR DLL with the universal build.

        Used after E021/E032 when the bundled XXMI did not help: the 50-series
        package is known to exit at device init on some RTX 5070 systems, while
        the universal 310.8 build has run there.
        """
        portable = self.portable
        if portable is None or not self.config.wwmi_dir:
            return False
        wwmi = Path(self.config.wwmi_dir)
        destination = wwmi / "reshade" / "nvngx_dlssnr.dll"
        universal = portable.payload / "runtimes" / "nvngx_dlssnr_universal.dll"
        if not universal.is_file():
            return False
        try:
            if destination.is_file() and filecmp.cmp(
                destination, universal, shallow=False
            ):
                return False
        except OSError:
            pass
        marker = portable.data / "force-universal-runtime"
        try:
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.write_text("1", encoding="utf-8")
        except OSError:
            pass
        try:
            if destination.is_file():
                backup_dir = portable.data / "backups"
                backup_dir.mkdir(parents=True, exist_ok=True)
                backup = backup_dir / "nvngx_dlssnr-before-universal.dll"
                if not backup.is_file():
                    shutil.copy2(destination, backup)
                from .core.win32 import set_readonly

                set_readonly(destination, False)
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(universal, destination)
        except OSError as exc:
            startup_log.log(f"app: 切换通用 DLSS5 运行时失败: {exc}", "WARNING")
            return False
        startup_log.log(
            f"app: 自选运行时启动失败，切换为通用运行时: {universal}", "WARNING"
        )
        self._reset_conflict_markers()
        return True

    def capture_first_run(self, xxmi_root=None) -> int:
        """Record the pre-launcher state once; never raises."""
        try:
            from .core.rollback import capture_first_run

            game = None
            if self.config.game_root:
                root = normalize_game_path(self.config.game_root)
                if root is not None:
                    game = build_game_paths(root)
            if xxmi_root is None and self.config.wwmi_dir:
                candidate = Path(self.config.wwmi_dir)
                managed = (
                    (self.portable.xxmi / "WWMI").resolve()
                    if self.portable is not None
                    else None
                )
                try:
                    same = managed is not None and candidate.resolve() == managed
                except OSError:
                    same = False
                if not same:
                    xxmi_root = xxmi_root_from_wwmi(candidate)
            return capture_first_run(self.paths.base, game, xxmi_root)
        except Exception as exc:
            startup_log.log(f"app: 首次快照失败: {exc}", "WARNING")
            return 0

    def rollback_first_run(self, on_status=None) -> dict[str, object]:
        """One-click restore to the state before the launcher was first opened."""
        from .core.rollback import restore_first_run

        report = restore_first_run(self.paths.base, on_status=on_status)
        if not (self.portable is not None and self.portable.overtone_only):
            self.config.mode = "dx11"
        try:
            self.save_config()
        except Exception as exc:
            startup_log.log(f"app: 回退后保存配置失败: {exc}", "WARNING")
        try:
            self._reset_conflict_markers()
        except Exception:
            pass
        try:
            self.disable_key_menu()
        except Exception:
            pass
        return report.to_dict()

    def ensure_ready(self, progress=None) -> dict[str, object] | None:
        self.capture_first_run()
        if self.bootstrap is None:
            return None
        if self.portable is not None and self.portable.overtone_only:
            # No XXMI means the DX11/DX12 readiness probes would ask for a
            # bootstrap on every run.  Overtone only needs the game path, the
            # library folder and Timbre, all checked by the slim branch.
            wwmi = Path(self.config.wwmi_dir) if self.config.wwmi_dir else None
            if (
                self.config.bootstrapped
                and self.config.game_root
                and wwmi is not None
                and wwmi.is_dir()
            ):
                return None
            return self.bootstrap.run(progress).to_dict()
        self._avoid_non_ascii_xxmi()
        wwmi_ready = False
        if self.config.wwmi_dir:
            wwmi_ready = is_xxmi_ready(Path(self.config.wwmi_dir).parent)
        xxmi_ready = bool(self.config.xxmi_exe) and Path(self.config.xxmi_exe).is_file()
        if self.config.wwmi_dir and xxmi_ready:
            # wwmi_dir and xxmi_exe must belong to the same XXMI tree; mixing
            # the bundled WWMI with C:\XXMI's launcher made DX11 load nothing
            # (E032) and hid the user's mods.
            expected = expected_xxmi_exe(self.config.wwmi_dir)
            try:
                if Path(self.config.xxmi_exe).resolve() != expected.resolve():
                    startup_log.log(
                        "app: XXMI 配置不一致 "
                        f"wwmi={self.config.wwmi_dir!r} "
                        f"xxmi_exe={self.config.xxmi_exe!r} "
                        f"expected={str(expected)!r}",
                        "WARNING",
                    )
                    xxmi_ready = False
            except OSError:
                xxmi_ready = False
        needs_bootstrap = (
            not self.config.bootstrapped
            or not self.config.game_root
            or not self.config.wwmi_dir
            or not wwmi_ready
            or not xxmi_ready
        )
        if needs_bootstrap:
            startup_log.log(
                "app: 需要重新准备环境 "
                f"(bootstrapped={self.config.bootstrapped} "
                f"game={self.config.game_root!r} "
                f"wwmi={self.config.wwmi_dir!r} "
                f"wwmi_ready={wwmi_ready} xxmi_ready={xxmi_ready})"
            )
            startup_log.mark_phase("bootstrap-start")
            result = self.bootstrap.run(progress).to_dict()
            remember_paths(self.config)
            startup_log.mark_phase("bootstrap-done")
            return result
        self._clean_conflicts_once()
        # Nothing to prepare, but the fallback tree may still be in use while
        # the user's own XXMI/WWMI sits somewhere else.  Remind them every
        # start until a WWMI is selected; the check is a few folder reads.
        hint = self._alternative_wwmi_hint()
        if hint:
            return {"bootstrapped": self.config.bootstrapped, "hint": hint}
        return None

    def _alternative_wwmi_hint(self) -> str:
        """Point at a usable/unfinished XXMI when the bundled one is in use."""
        if self.bootstrap is None or self.portable is None:
            return ""
        if not self.config.wwmi_dir:
            return ""
        try:
            in_use = Path(self.config.wwmi_dir).resolve()
            managed = (self.portable.xxmi / "WWMI").resolve()
        except OSError:
            return ""
        if in_use != managed:
            return ""
        if not self.config.use_bundled_xxmi:
            try:
                existing = self.bootstrap.find_existing_xxmi()
            except Exception:
                existing = None
            if existing is not None:
                try:
                    is_managed = existing.resolve() == self.portable.xxmi.resolve()
                except OSError:
                    is_managed = False
                if not is_managed:
                    return (
                        f"检测到已安装的 XXMI：{existing}。当前使用内置 XXMI"
                        "（默认兜底，不含你的 Mod）；请在「高级设置 → WWMI 目录」"
                        "选择该目录，直接使用里面的 Mod（不会复制）。"
                    )
        try:
            found = self.bootstrap.detect_unready_wwmi()
        except Exception:
            found = None
        if found is None:
            return ""
        wwmi, missing = found
        return (
            f"检测到 WWMI 文件夹 {wwmi}，但这套 XXMI 还缺 "
            f"{'、'.join(missing) or '运行时文件'}。"
            "请在「高级设置 → WWMI 目录」选择它，启动器会自动补全。"
        )

    def _clean_conflicts_once(self) -> None:
        """One pre-launch cleanup for upgrades that skip bootstrap.

        ``ensure_ready`` returns early when the tree is already usable, so an
        existing install would otherwise never run the conflict cleanup added
        in 0.2.7.  It is idempotent and only touches foreign files.
        """
        if self._conflicts_checked:
            return
        self._conflicts_checked = True
        if self.portable is None or self.config.mode == "dx12":
            return
        if self.config.mode == "overtone" and bool(
            getattr(self.config, "overtone_native_backend", True)
        ):
            # Native Timbre shell: deploy_runtime owns the Overtone files.
            return
        marker = self.portable.data / f"conflicts-cleaned-{__version__}"
        if marker.is_file():
            return
        game_root = (
            normalize_game_path(self.config.game_root)
            if self.config.game_root
            else None
        )
        wwmi = Path(self.config.wwmi_dir) if self.config.wwmi_dir else None
        if game_root is None or wwmi is None:
            return
        try:
            runtime = select_runtime(self.portable.payload)
            report = clean_conflicts(
                build_game_paths(game_root),
                xxmi_root_from_wwmi(wwmi),
                self.portable.payload / "XXMI",
                self.portable.data / "backups",
                managed_root=self.paths.base / "modes" / "baseline",
                runtime_source=runtime,
            )
            startup_log.log(
                "app: 启动前冲突清理 "
                f"moved={len(report.moved)} installed={len(report.installed)} "
                f"seeded={report.seeded} backup={report.backup or '-'} "
                f"runtime={runtime.name if runtime else '-'}"
            )
            try:
                marker.write_text("ok", encoding="utf-8")
            except OSError:
                pass
        except Exception as exc:
            startup_log.log(f"app: 启动前冲突清理失败: {exc}", "WARNING")

    def _deployed_win64(self) -> Path | None:
        if not self.config.game_root:
            return None
        try:
            root = normalize_game_path(self.config.game_root)
            if root is None:
                return None
            return Path(build_game_paths(root).win64)
        except Exception:
            return None

    def overtone_installed(self) -> bool:
        """True when Win64 currently carries Overtone's host.

        Unlike :meth:`overtone_deployed` this ignores the saved mode: a game
        can run Overtone while the launcher sits in another mode (for example
        when the player launches it from Kuro's launcher).  The bridge needs
        this because it must attach whenever Overtone is actually running.
        """
        win64 = self._deployed_win64()
        if win64 is None:
            return False
        try:
            from .core.overtone_mode import is_overtone_dxgi

            return is_overtone_dxgi(win64 / "dxgi.dll")
        except Exception:
            return False

    def overtone_deployed(self) -> bool:
        """True when Overtone is the active mode and Win64 runs its host.

        The DX11 baseline can legitimately contain the same pinned host bytes
        (it was frozen while Overtone was deployed) while the game is launched
        through XXMI.  The saved mode, not the DLL hash alone, decides whether
        Overtone helpers (library sync, F7 menu) may run.
        """
        if self.config.mode != "overtone":
            return False
        return self.overtone_installed()

    def sync_overtone_library_on_start(self) -> None:
        """Point Overtone at JASM's own Mods folder as soon as the UI opens.

        The portable launcher's default WWMI tree is ``data/XXMI`` and the
        bootstrap only copies JASM's mods once.  JASM keeps installing and
        toggling in its configured ``ModsFolderPath`` (often ``C:/XXMI/WWMI``),
        so Overtone must watch that folder instead of the stale copy.
        """
        if bool(getattr(self.config, "overtone_native_backend", True)):
            # Native Timbre shell: settings/config/Mods are managed by Timbre.
            return
        if self._deployed_win64() is None or not self.overtone_deployed():
            return
        wwmi_dir = self.config.wwmi_dir or ""
        wwmi_mods = Path(wwmi_dir) / "Mods" if wwmi_dir else None
        try:
            from .core.overtone_import import jasm_mods_dir
            from .core.overtone_mode import ensure_overtone_library
            from .core.overtone_mods import OvertoneModLibrary, iter_mod_roots

            candidate = jasm_mods_dir()
            if candidate is not None and not iter_mod_roots(candidate):
                candidate = None
            preferred = candidate or wwmi_mods
            if preferred is None:
                return
            managed = [wwmi_mods] if wwmi_mods is not None else []
            if self.portable is not None:
                managed.append(
                    Path(self.portable.data) / "XXMI" / "WWMI" / "Mods"
                )
            info = ensure_overtone_library(
                preferred,
                Path(self.config.game_root),
                managed_mods=managed,
                official=bool(getattr(self.config, "overtone_official", False)),
            )
            startup_log.log(
                f"app: Overtone 库={info.get('library')} "
                f"total={info.get('total')} described={info.get('described')}"
            )
            if candidate is not None:
                startup_log.log(f"app: Overtone 使用 JASM 的 Mods：{candidate}")
            try:
                library = OvertoneModLibrary(Path(str(info.get("library") or preferred)))
                restored = self._vault_description_pass(library)
                if restored:
                    startup_log.log(f"app: 描述仓库启动时恢复 {restored} 个 Mod")
            except Exception as exc:
                startup_log.log(f"app: 描述仓库初始化失败: {exc}", "WARNING")
        except Exception as exc:
            startup_log.log(f"app: Overtone 库初始化失败: {exc}", "WARNING")

    def _vault_description_pass(self, library) -> int:
        """Keep/restore each Mod's description in the launcher vault.

        JASM re-extracts a Mod when it toggles it and can wipe
        ``overtone.mod.toml``/``.overtone``; Overtone then warns
        "... is selected and no description carries its id" and stops
        drawing it.  A vaulted copy restores the metadata instantly, without
        Timbre and without touching the game.
        """
        try:
            from .core.overtone_mods import (
                MOD_TOML,
                description_is_too_new,
                iter_mod_roots,
            )
            from .core.overtone_vault import (
                prune_vault,
                restore_description,
                save_description,
            )

            roots = iter_mod_roots(library.root)
        except OSError:
            return 0
        restored = 0
        saved = 0
        relatives: list[str] = []
        for path in roots:
            try:
                relative = path.relative_to(library.root).as_posix()
            except ValueError:
                continue
            relatives.append(relative)
            try:
                # A description a newer build wrote is unreadable
                # for this runtime; do not vault it or it can be restored
                # later and block Timbre again.  Leave the folder to the
                # intake, which rewrites it at format 97.
                if (path / MOD_TOML).is_file():
                    if not description_is_too_new(path) and save_description(
                        self.paths.cache, path, relative
                    ):
                        saved += 1
                elif restore_description(self.paths.cache, path, relative):
                    restored += 1
                    startup_log.log(
                        f"app: 描述仓库恢复了 {relative}（无需 Timbre）"
                    )
            except OSError as exc:
                startup_log.log(
                    f"app: 描述仓库处理 {relative} 失败: {exc}", "WARNING"
                )
        if saved:
            startup_log.log(f"app: 描述仓库保存 {saved} 个 Mod 的描述")
        if relatives:
            try:
                pruned = prune_vault(self.paths.cache, relatives)
            except OSError as exc:
                startup_log.log(f"app: 描述仓库清理失败: {exc}", "WARNING")
            else:
                if pruned:
                    startup_log.log(f"app: 描述仓库清理 {pruned} 个已删除 Mod")
        return restored

    def ensure_overtone_bridge(self) -> bool:
        """Start the detached hot-reload bridge as soon as the UI opens.

        The bridge waits for the game and latches its pid, so it also covers a
        game started through Kuro's official launcher, not only a launch from
        this window.  It is gated on Overtone's host being present in Win64,
        not on the saved mode, because a player can run Overtone while the
        launcher is left in DX11/DX12.  Returns True when the bridge is up.
        """
        if bool(getattr(self.config, "overtone_native_backend", True)):
            return False
        if not bool(getattr(self.config, "overtone_bridge", True)):
            return False
        if not self.overtone_installed():
            return False
        try:
            from .core.overtone_bridge import bridge_is_running, spawn_bridge
            from .core.overtone_import import jasm_mods_dir
            from .core.overtone_mods import iter_mod_roots

            candidate = jasm_mods_dir()
            if candidate is not None and not iter_mod_roots(candidate):
                candidate = None
            wwmi_mods = (
                Path(self.config.wwmi_dir) / "Mods"
                if self.config.wwmi_dir
                else None
            )
            library = candidate or wwmi_mods
            if library is None:
                configured = getattr(self.config, "overtone_library", "") or ""
                library = Path(configured) if configured else None
            if library is None or not Path(library).is_dir():
                startup_log.log("app: 热更新桥接跳过（没有库目录）", "WARNING")
                return False
            if bridge_is_running(Path(library)):
                startup_log.log("app: 热更新桥接已在运行")
                return True
            pid = spawn_bridge(
                Path(library),
                0,
                str(self.config.game_root),
                state_path=Path(self.paths.base) / "overtone-intake.json",
                cache_root=self.paths.cache,
                timbre_dir=self.timbre_bundle,
                interval_ms=int(
                    getattr(self.config, "overtone_bridge_interval_ms", 400) or 400
                ),
                intake_timeout=float(
                    getattr(self.config, "overtone_intake_timeout_s", 180) or 180
                ),
                idle_hours=float(
                    getattr(self.config, "overtone_bridge_idle_hours", 12.0) or 12.0
                ),
                shadow_intake=not bool(
                    getattr(self.config, "overtone_official", False)
                ),
                official=bool(
                    getattr(self.config, "overtone_official", False)
                ),
            )
            if pid:
                startup_log.log(
                    f"app: 热更新桥接已启动 pid={pid} library={library}"
                )
                return True
            startup_log.log("app: 热更新桥接启动失败", "WARNING")
        except Exception as exc:
            startup_log.log(f"app: 热更新桥接启动异常: {exc}", "WARNING")
        return False

    def live_overtone_intake(self, library) -> None:
        """Describe Mods installed while the launcher is open.

        The vault is restored first (JASM wipes descriptions when it
        re-extracts a Mod); re-added copies of a previously described Mod are
        restored without Timbre even while the game runs.  Truly new Mods can
        only be described with Timbre, which refuses while the game runs, so
        those are reported as "restart Overtone" instead of hanging.  A
        per-Mod cooldown stops a folder JASM keeps writing from starting
        Timbre every tick.
        """
        if bool(getattr(self.config, "overtone_native_backend", True)):
            return
        if bool(getattr(self.config, "overtone_official", False)):
            # Official mode: Timbre owns the description generation; the
            # launcher does not run a pinned intake against a newer library.
            return
        if not bool(getattr(self.config, "overtone_auto_intake", True)):
            return
        if not bool(getattr(self.config, "overtone_sync_mods", True)):
            return
        if not self.overtone_deployed():
            return
        try:
            from .core.launcher import LaunchService
            from .core.overtone_import import (
                pending_undescribed,
                run_intake,
                timbre_running,
            )

            restored = self._vault_description_pass(library)
            if restored:
                startup_log.log(f"app: 描述仓库恢复 {restored} 个 Mod")
                self.post_status(
                    f"已从描述仓库恢复 {restored} 个 Mod 的描述，Overtone 正在重读库"
                )
            state = Path(self.paths.base) / "overtone-intake.json"
            pending = pending_undescribed(library.root, state)
            self.pending_intake = [path.name for path in pending]
            if not pending:
                return
            now = time.monotonic()
            eligible = [
                path
                for path in pending
                if now - self._intake_last.get(str(path).lower(), 0.0) >= 60.0
            ]
            if not eligible:
                startup_log.log(
                    "app: 未描述 Mod 刚尝试过导入，60 秒内不重复启动 Timbre: "
                    + ", ".join(self.pending_intake[:8])
                )
                return
            for path in pending:
                self._intake_last[str(path).lower()] = now
            running, process_name = LaunchService.is_game_running()
            if running:
                # Timbre refuses to take the library in while the game runs
                # ("the game is running. Close it first"), and the shadow
                # library cannot bypass that check (verified: a dummy
                # Client-Win64-Shipping.exe blocks intake even with an
                # isolated APPDATA/library).  Re-adds of previously described
                # Mods are handled by the vault above; a brand-new Mod needs
                # the one-click restart.
                startup_log.log(
                    "app: 检测到 "
                    f"{len(pending)} 个未描述 Mod，但游戏正在运行（{process_name}）。"
                    "Timbre 在游戏运行时拒绝导入（the game is running. Close it first），"
                    "影子库也绕不过；点『尝试 DX12 Overtone』会关游戏→导入→重启: "
                    + ", ".join(self.pending_intake[:8]),
                    "WARNING",
                )
                self._notify_pending_intake()
                return
            startup_log.log(
                "app: Overtone 热更新：发现 "
                f"{len(pending)} 个未描述 Mod，运行 Timbre 导入: "
                + ", ".join(path.name for path in pending[:8])
            )
            report = run_intake(
                self.config,
                restart=timbre_running(),
                timeout=120.0,
                bundled=self.timbre_bundle,
                state_path=state,
                close_after=True,
            )
            startup_log.log(
                "app: Overtone 热更新导入 "
                f"新描述={len(report.newly_described)} "
                f"仍缺={len(report.after_undescribed)} "
                f"用时={report.waited_ms}ms"
                + (f" 错误={report.error}" if report.error else "")
            )
            if report.newly_described:
                self.pending_intake = []
                self._vault_description_pass(library)
            disabled = [
                path.name
                for path in pending
                if path.name.upper().startswith("DISABLED")
                and (path / "overtone.mod.toml").is_file()
            ]
            if disabled:
                startup_log.log(
                    "app: 新 Mod 已入库但文件夹带 DISABLED_ 前缀，"
                    "Overtone 不会画；在 JASM 或「Mod 管理」里启用: "
                    + ", ".join(disabled[:8])
                )
        except Exception as exc:
            startup_log.log(f"app: Overtone 热更新导入失败: {exc}", "WARNING")

    def install_dropped_mods(self, paths, on_status=None):
        """Install dragged Mod folders/archives and import them via Timbre."""
        from .core.mod_installer import install_dropped

        service = None
        library = None
        # Prefer a lock-free read of Timbre's game config so extraction never
        # waits behind hidden-Timbre provisioning or an in-flight update check.
        hint = getattr(self.dual_mode, "native_mods_root", None)
        if callable(hint):
            try:
                candidate = hint()
            except Exception as exc:
                startup_log.log(f"app: 读取 Timbre Mod 库失败: {exc}", "WARNING")
                candidate = None
            if candidate is not None and Path(candidate).is_dir():
                library = Path(candidate)
        if library is None:
            try:
                if self.dual_mode is not None:
                    service = self.dual_mode.native_mod_service()
            except Exception as exc:
                startup_log.log(
                    f"app: 拖入安装获取 Timbre 服务失败: {exc}", "WARNING"
                )
                service = None
            if service is not None:
                try:
                    cfg = service.game_config() or {}
                    root = str(cfg.get("mods_root") or "")
                    if root and Path(root).is_dir():
                        library = Path(root)
                except Exception:
                    library = None
        if library is None:
            wwmi = Path(self.config.wwmi_dir) if self.config.wwmi_dir else None
            if wwmi is not None:
                library = wwmi / "Mods"
        if library is None:
            raise AppError(
                "E046",
                "未找到 Mod 库目录",
                hint="先选择游戏/XXMI 目录后再拖入 Mod",
            )
        report = install_dropped(
            list(paths),
            library,
            backup_root=Path(self.paths.backups) / "mod-install",
            on_status=on_status,
        )
        if report.installed or report.replaced:
            try:
                from .core.overtone_mods import upgrade_legacy_descriptions

                upgraded = upgrade_legacy_descriptions(library)
                if upgraded:
                    startup_log.log(
                        f"app: 拖入安装升级旧格式描述 {len(upgraded)} 个: "
                        + ", ".join(
                            f"{path.name}({old}->98)"
                            for path, old in upgraded[:6]
                        )
                    )
            except Exception as exc:  # noqa: BLE001
                startup_log.log(
                    f"app: 升级旧格式描述失败: {exc}", "WARNING"
                )
        if service is None and (report.installed or report.replaced):
            try:
                if self.dual_mode is not None:
                    service = self.dual_mode.native_mod_service()
            except Exception as exc:
                startup_log.log(
                    f"app: 拖入安装获取 Timbre 服务失败: {exc}", "WARNING"
                )
                service = None
        if service is not None and (report.installed or report.replaced):
            try:
                if on_status:
                    on_status("正在通过 Timbre 导入新 Mod ...")
                service.rescan()
                report.described = service.describe_library()
                service.rescan()
            except Exception as exc:
                startup_log.log(
                    f"app: 拖入安装后的 Timbre 导入失败: {exc}", "WARNING"
                )
                report.errors.append(f"Timbre 导入失败：{exc}")
        if service is not None and (report.installed or report.replaced):
            from .core.overtone_hot import hot_sync_after_install

            targets = [
                library / item
                for item in (report.installed + report.replaced)
            ]
            hot = hot_sync_after_install(service, library, targets)
            report.hot_sync = hot.to_dict()
            startup_log.log(
                "app: 拖入安装热同步 "
                f"targets={hot.targets} ids={hot.matched_ids} "
                f"enabled={hot.enabled_ids} "
                f"enable_on_import={hot.enable_on_import} "
                f"profile_updated={hot.profile_updated} "
                f"skipped={hot.skipped_reason or '-'} error={hot.error or '-'}"
            )
            if hot.error:
                startup_log.log(
                    f"app: 拖入安装 Overtone 热同步失败（文件已安装）: {hot.error}",
                    "WARNING",
                )
        if report.errors:
            startup_log.log(
                "app: 拖入安装错误: "
                + " | ".join(str(item) for item in report.errors[:5]),
                "WARNING",
            )
        startup_log.log(
            "app: 拖入安装 "
            f"installed={len(report.installed)} replaced={len(report.replaced)} "
            f"skipped={len(report.skipped)} errors={len(report.errors)} "
            f"paths={list(paths)} library={library}"
        )
        return report

    def post_status(self, text: str) -> None:
        """Push a status line from a worker thread to the open window."""
        window = self.gui_window
        setter = getattr(window, "_set_status", None) if window else None
        if setter is None:
            return
        try:
            window.after(0, lambda: setter(text))
        except Exception:
            pass

    def _notify_pending_intake(self) -> None:
        window = self.gui_window
        setter = getattr(window, "set_pending_intake", None) if window else None
        if setter is None:
            return
        names = tuple(self.pending_intake)
        try:
            window.after(0, lambda: setter(names))
        except Exception:
            pass

    def enable_key_menu(self) -> None:
        """Start the F7 menu hotkey (only meaningful in Overtone mode)."""
        if self.gui_window is None:
            return
        if self.key_menu is None:
            try:
                from .gui.key_menu import KeyMenuWindow

                self.key_menu = KeyMenuWindow(self.gui_window, self)
            except Exception as exc:
                startup_log.log(f"app: F7 菜单创建失败: {exc}", "WARNING")
                return
        try:
            self.key_menu.start_hotkey()
            startup_log.log("app: F7 按键菜单已启用")
        except Exception as exc:
            startup_log.log(f"app: F7 菜单热键启动失败: {exc}", "WARNING")

    def enable_key_menu_if_overtone(self) -> None:
        # Default off: the native Home overlay owns the menu, F7 stays the
        # Close-up fade.  The external F7 window remains opt-in.
        if bool(getattr(self.config, "overtone_key_menu", False)) and self.overtone_deployed():
            self.enable_key_menu()
        else:
            self.disable_key_menu()

    def disable_key_menu(self) -> None:
        if self.key_menu is not None:
            try:
                self.key_menu.stop_hotkey()
            except Exception:
                pass
            startup_log.log("app: F7 按键菜单已停用")

    def run_gui(self) -> None:
        startup_log.mark_phase("gui-select")
        from .gui.app_window import AppWindow

        startup_log.log("app: 使用单页界面")
        window = AppWindow(self)
        install_tk_hooks(window)
        self.gui_window = window
        startup_log.mark_phase("gui-created", window=type(window).__name__)
        # F7 menu only when Win64 is actually running Overtone.  Checking the
        # deployed dxgi.dll hash keeps F7 free for JASM's own 3DMigoto menu in
        # DX11 mode.
        window.after(600, self.enable_key_menu_if_overtone)
        window.after(700, self.sync_overtone_library_on_start)
        # Start the detached bridge before deciding on the in-window watcher.
        # When the bridge is up it owns the profile and the old watcher (which
        # refuses intake while the game runs) must not compete with it.
        native_backend = bool(getattr(self.config, "overtone_native_backend", True))
        bridge_ready = False if native_backend else self.ensure_overtone_bridge()

        # JASM's desktop overlay only renames mod folders; Overtone reloads its
        # profile on F10.  Watch the library while the launcher window is open
        # so a tick in JASM lands in Overtone within a couple of seconds.
        watcher = None
        if (
            not native_backend
            and bool(getattr(self.config, "overtone_sync_mods", True))
            and not bridge_ready
        ):
            try:
                from .core.overtone_mods import OvertoneModLibrary, OvertoneModWatcher

                watcher = OvertoneModWatcher(
                    lambda: OvertoneModLibrary.discover(
                        self.config,
                        wwmi_dir=self.config.wwmi_dir or None,
                    ),
                    intake=self.live_overtone_intake,
                    vault=self._vault_description_pass,
                ).start()
                startup_log.log("app: Overtone Mod 文件夹监视已启动")
            except Exception as exc:
                startup_log.log(
                    f"app: Overtone Mod 文件夹监视启动失败: {exc}", "WARNING"
                )
        try:
            window.mainloop()
        finally:
            if watcher is not None:
                try:
                    watcher.stop()
                except Exception:
                    pass
                startup_log.log("app: Overtone Mod 文件夹监视已停止")
            self.disable_key_menu()
        startup_log.mark_phase("gui-exit")
