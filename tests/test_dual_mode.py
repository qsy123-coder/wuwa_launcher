from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import psutil

from wuwa_dx12_launcher.core.backup import BackupService
from wuwa_dx12_launcher.core.config import AppConfig, AppPaths
from wuwa_dx12_launcher.core.dx11_injector import Dx11Launcher, build_dx11_args
from wuwa_dx12_launcher.core.dx12_mode import Dx12Launcher
from wuwa_dx12_launcher.core.errors import AppError
from wuwa_dx12_launcher.core.mode_assets import ModeAssetStore, sha256_file
from wuwa_dx12_launcher.core.mode_switcher import ModeSwitcher
from wuwa_dx12_launcher.core.nvidia_smooth_motion import SmoothMotionStatus
from wuwa_dx12_launcher.core.paths import build_game_paths
from wuwa_dx12_launcher.core.process_guard import ProcessGuard


def make_state(base: Path):
    root = base / "Wuthering Waves Game"
    win64 = root / "Client" / "Binaries" / "Win64"
    win64.mkdir(parents=True)
    (root / "Engine").mkdir()
    (root / "Client" / "Content" / "HD").mkdir(parents=True)
    (root / "Wuthering Waves.exe").write_bytes(b"MZ")
    (win64 / "dxgi.dll").write_bytes(b"old-dxgi")
    (win64 / "d3d12.dll").write_bytes(b"old-d3d12")
    (win64 / "dxcompiler.dll").write_bytes(b"dxc")
    (win64 / "overtone.settings.json").write_bytes(b"{}")
    engine = root / "Client" / "Saved" / "Config" / "WindowsNoEditor" / "Engine.ini"
    engine.parent.mkdir(parents=True)
    engine.write_text("[SystemSettings]\nOld=1\n", encoding="utf-8")
    user = root / "Client" / "Config" / "UserEngine.ini"
    user.parent.mkdir(parents=True)
    user.write_text("[ConsoleVariables]\nOld=1\n", encoding="utf-8")

    xxmi = base / "XXMI"
    wwmi = xxmi / "WWMI"
    (wwmi / "reshade").mkdir(parents=True)
    loader_dir = xxmi / "Resources" / "Packages" / "XXMI"
    loader_dir.mkdir(parents=True)
    (loader_dir / "3dmloader.dll").write_bytes(b"3dmloader")
    (xxmi / "Resources" / "Bin").mkdir(parents=True)
    (xxmi / "Resources" / "Bin" / "XXMI Launcher.exe").write_bytes(b"MZ")
    (wwmi / "d3dx.ini").write_text(
        "[Loader]\nloader = XXMI Launcher.exe\n", encoding="utf-8"
    )
    (wwmi / "d3dx_user.ini").write_text("[Constants]\n", encoding="utf-8")
    (wwmi / "d3d11.dll").write_bytes(b"wwmi-main")
    (wwmi / "reshade" / "d3d12.dll").write_bytes(b"reshade-proxy")
    (wwmi / "reshade" / "renodx-dlss5.addon64").write_bytes(b"addon")
    (wwmi / "reshade" / "ReShade.log").write_text("", encoding="utf-8")
    (xxmi / "XXMI Launcher Config.json").write_text(
        json.dumps(
            {
                "Importers": {
                    "WWMI": {
                        "Importer": {
                            "extra_libraries_enabled": True,
                            "extra_libraries": (
                                "F:\\XXMI\\WWMI\\reshade\\d3d12.dll\n"
                                "F:\\XXMI\\WWMI\\d3d11.dll"
                            ),
                            "xxmi_dll_inject_mode": "DIRECT",
                        }
                    }
                }
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    pre = base / "app" / "backups" / "pre-restore-test" / "Win64"
    pre.mkdir(parents=True)
    (pre / "dxgi.dll").write_bytes(b"reshade-dxgi")
    (pre / "wwmi_dx12.addon64").write_bytes(b"addon")
    (pre / "wwmi_dx12").mkdir()
    (pre / "wwmi_dx12" / "IbVbHash.cso").write_bytes(b"cso")
    (pre / "wwmi_dx12" / "dxc").mkdir()
    (pre / "wwmi_dx12" / "dxc" / "dxcompiler.dll").write_bytes(b"dxc")
    return root, wwmi, xxmi


class ModeAssetTests(unittest.TestCase):
    def test_baseline_and_plans(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            root, wwmi, _ = make_state(base)
            game = build_game_paths(root)
            store = ModeAssetStore(base / "app", game, wwmi)
            with patch(
                "wuwa_dx12_launcher.core.mode_assets.get_file_version_info",
                return_value={"ProductName": "ReShade", "FileVersion": "6.8.0.3"},
            ):
                store.ensure()
            self.assertEqual(store.detect_mode(), "dx11")
            self.assertEqual((store.baseline / "dxgi.dll").read_bytes(), b"old-dxgi")
            self.assertTrue((store.dx12 / "wwmi_dx12.addon64").is_file())

            plan11 = store.dx11_plan()
            store.install_plan(plan11)
            self.assertEqual(store.verify_plan(plan11), [])
            self.assertEqual(store.detect_mode(), "dx11")

            plan12 = store.dx12_plan()
            store.install_plan(plan12)
            self.assertEqual(store.verify_plan(plan12), [])
            self.assertEqual(store.detect_mode(), "dx12")
            self.assertEqual(
                (game.win64 / "dxgi.dll").read_bytes(), b"reshade-dxgi"
            )
            self.assertFalse((game.win64 / "d3d12.dll").exists())

            store.install_plan(plan11)
            self.assertEqual(store.verify_plan(plan11), [])
            self.assertEqual(store.detect_mode(), "dx11")
            self.assertEqual((game.win64 / "dxgi.dll").read_bytes(), b"old-dxgi")


    def test_dx11_plan_removes_dx12_proxy_and_purges_baseline(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            root, wwmi, _ = make_state(base)
            game = build_game_paths(root)
            store = ModeAssetStore(
                base / "app", game, wwmi, require_legacy_proxy=False
            )
            store.dx12.mkdir(parents=True)
            (store.dx12 / "dxgi.dll").write_bytes(b"reshade-dxgi")
            store.baseline.mkdir(parents=True)
            (store.baseline / "dxgi.dll").write_bytes(b"reshade-dxgi")
            (game.win64 / "dxgi.dll").write_bytes(b"reshade-dxgi")
            (game.win64 / "wwmi_dx12.addon64").write_bytes(b"addon")

            with patch(
                "wuwa_dx12_launcher.core.mode_assets.get_file_version_info",
                return_value={"ProductName": "ReShade", "FileVersion": "6.8.0.3"},
            ):
                store.ensure()

            self.assertFalse((store.baseline / "dxgi.dll").exists())
            plan = store.dx11_plan()
            remove_targets = {
                str(item.target).lower()
                for item in plan.files
                if item.action == "remove"
            }
            self.assertIn(str(game.win64 / "dxgi.dll").lower(), remove_targets)

            store.install_plan(plan)
            self.assertFalse((game.win64 / "dxgi.dll").exists())
            self.assertEqual(store.verify_plan(plan), [])


class Dx11OvertoneBaselineTests(unittest.TestCase):
    """A baseline frozen while Overtone was deployed must not fake a switch."""

    @staticmethod
    def _looks_overtone(value) -> bool:
        if value is None:
            return False
        path = Path(value)
        try:
            return path.is_file() and path.read_bytes().startswith(b"overtone-")
        except OSError:
            return False

    def _store(self, base: Path, root: Path, wwmi: Path, freeze: bool):
        game = build_game_paths(root)
        store = ModeAssetStore(base / "app", game, wwmi, require_legacy_proxy=False)
        store.baseline.mkdir(parents=True, exist_ok=True)
        names = ("dxgi.dll", "d3d12.dll", "dxcompiler.dll", "overtone.settings.json")
        for name in names:
            (game.win64 / name).write_bytes(b"overtone-" + name.encode())
            if freeze:
                (store.baseline / name).write_bytes(b"overtone-" + name.encode())
        return game, store

    def _patches(self):
        return (
            patch(
                "wuwa_dx12_launcher.core.mode_assets.is_overtone_file",
                side_effect=lambda name, path: self._looks_overtone(path),
            ),
            patch(
                "wuwa_dx12_launcher.core.mode_assets.is_overtone_dxgi",
                side_effect=lambda path: self._looks_overtone(path),
            ),
        )

    def test_baseline_owned_host_is_left_in_win64(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            root, wwmi, _ = make_state(base)
            game, store = self._store(base, root, wwmi, freeze=True)
            file_patch, dxgi_patch = self._patches()
            with file_patch, dxgi_patch:
                plan = store.dx11_plan()
                actions = {str(item.target).lower(): item.action for item in plan.files}
                self.assertNotIn(str(game.win64 / "dxgi.dll").lower(), actions)
                # The legacy dxgi host may stay byte-identical to baseline,
                # but the other Overtone runtime files from a polluted
                # baseline must be removed from Win64.
                for name in (
                    "d3d12.dll",
                    "dxcompiler.dll",
                    "overtone.settings.json",
                ):
                    self.assertEqual(
                        actions[str(game.win64 / name).lower()],
                        "remove",
                        name,
                    )
                store.install_plan(plan)
                self.assertEqual(store.verify_plan(plan), [])
                # DX11 and a real Overtone deploy are byte-identical here; the
                # saved config.mode must decide instead of a forced switch.
                self.assertIsNone(store.detect_mode())
                self.assertTrue((game.win64 / "dxgi.dll").exists())
                for name in (
                    "d3d12.dll",
                    "dxcompiler.dll",
                    "overtone.settings.json",
                ):
                    self.assertFalse((game.win64 / name).exists(), name)

    def test_changed_host_is_still_removed(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            root, wwmi, _ = make_state(base)
            game, store = self._store(base, root, wwmi, freeze=True)
            (game.win64 / "dxgi.dll").write_bytes(b"overtone-dxgi.dll-newer")
            file_patch, dxgi_patch = self._patches()
            with file_patch, dxgi_patch:
                plan = store.dx11_plan()
                actions = {str(item.target).lower(): item.action for item in plan.files}
                self.assertEqual(actions[str(game.win64 / "dxgi.dll").lower()], "remove")
                store.install_plan(plan)
                self.assertFalse((game.win64 / "dxgi.dll").exists())
                self.assertEqual(store.verify_plan(plan), [])

    def test_normal_switch_does_not_restore_game_or_mod_configs(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            root, wwmi, _ = make_state(base)
            game, store = self._store(base, root, wwmi, freeze=True)
            for name in ("Engine.ini", "UserEngine.ini", "XXMI Launcher Config.json", "d3dx.ini", "d3dx_user.ini"):
                (store.baseline / name).write_text("[X]\nold=1\n", encoding="utf-8")
            plan = store.dx11_plan(
                restore_engine_configs=False, restore_mod_configs=False
            )
            targets = {str(item.target).lower() for item in plan.files}
            for target in (
                game.engine_ini,
                game.user_engine_ini,
                wwmi.parent / "XXMI Launcher Config.json",
                wwmi / "d3dx.ini",
                wwmi / "d3dx_user.ini",
            ):
                self.assertNotIn(str(target).lower(), targets)
            full = store.dx11_plan()
            full_targets = {str(item.target).lower() for item in full.files}
            self.assertIn(str(game.engine_ini).lower(), full_targets)

    def test_host_not_in_baseline_is_removed(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            root, wwmi, _ = make_state(base)
            game, store = self._store(base, root, wwmi, freeze=False)
            file_patch, dxgi_patch = self._patches()
            with file_patch, dxgi_patch:
                plan = store.dx11_plan()
                actions = {str(item.target).lower(): item.action for item in plan.files}
                self.assertEqual(actions[str(game.win64 / "dxgi.dll").lower()], "remove")
                self.assertEqual(store.detect_mode(), "overtone")


class _FakeGuard(ProcessGuard):
    def __init__(self) -> None:
        pass

    def stop(self):
        return []


class _FakeLauncher:
    def __init__(self, mode: str, error: Exception | None = None) -> None:
        self.mode = mode
        self.error = error

    def launch(self, *args, **kwargs):
        if self.error:
            raise self.error
        return {"mode": self.mode, "pid": 123}


class SwitcherTests(unittest.TestCase):
    def test_switch_and_rollback_to_baseline(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            root, wwmi, xxmi = make_state(base)
            game = build_game_paths(root)
            paths = AppPaths(base=base / "app")
            paths.ensure()
            config = AppConfig(
                game_root=str(root), wwmi_dir=str(wwmi), mode="dx11"
            )
            config.save(paths.config)
            backup = BackupService(paths.backups, keep=10)
            store = ModeAssetStore(paths.base, game, wwmi)
            with patch(
                "wuwa_dx12_launcher.core.mode_assets.get_file_version_info",
                return_value={"ProductName": "ReShade", "FileVersion": "6.8.0.3"},
            ):
                store.ensure()
            switcher = ModeSwitcher(
                config,
                paths,
                store,
                backup,
                _FakeGuard(),
                _FakeLauncher("dx11"),
                _FakeLauncher("dx12"),
                require_admin=False,
            )

            with patch(
                "wuwa_dx12_launcher.core.mode_assets.get_file_version_info",
                return_value={"ProductName": "ReShade", "FileVersion": "6.8.0.3"},
            ):
                result = switcher.switch("dx12", launch=True)
                self.assertTrue(result["switched"])
                self.assertEqual(config.mode, "dx12")
                self.assertTrue((game.win64 / "wwmi_dx12.addon64").is_file())

                result = switcher.switch("dx11", launch=True)
            self.assertTrue(result["switched"])
            self.assertEqual(config.mode, "dx11")
            self.assertEqual(
                (game.win64 / "dxgi.dll").read_bytes(), b"old-dxgi"
            )
            self.assertEqual(
                (xxmi / "XXMI Launcher Config.json").read_text(encoding="utf-8"),
                (store.baseline / "XXMI Launcher Config.json").read_text(
                    encoding="utf-8"
                ),
            )
            self.assertEqual(
                (wwmi / "d3dx.ini").read_text(encoding="utf-8"),
                "[Loader]\nloader = XXMI Launcher.exe\n",
            )

    def test_failed_dx12_launch_removes_new_files(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            root, wwmi, _ = make_state(base)
            game = build_game_paths(root)
            paths = AppPaths(base=base / "app")
            paths.ensure()
            config = AppConfig(game_root=str(root), wwmi_dir=str(wwmi), mode="dx11")
            config.save(paths.config)
            backup = BackupService(paths.backups, keep=10)
            store = ModeAssetStore(paths.base, game, wwmi)
            with patch(
                "wuwa_dx12_launcher.core.mode_assets.get_file_version_info",
                return_value={"ProductName": "ReShade", "FileVersion": "6.8.0.3"},
            ):
                store.ensure()
            switcher = ModeSwitcher(
                config,
                paths,
                store,
                backup,
                _FakeGuard(),
                _FakeLauncher("dx11"),
                _FakeLauncher("dx12", AppError("E032", "dx12 failed")),
                require_admin=False,
            )
            with patch(
                "wuwa_dx12_launcher.core.mode_assets.get_file_version_info",
                return_value={"ProductName": "ReShade", "FileVersion": "6.8.0.3"},
            ), self.assertRaises(AppError):
                switcher.switch("dx12", launch=True)
            self.assertEqual(config.mode, "dx11")
            self.assertEqual((game.win64 / "dxgi.dll").read_bytes(), b"old-dxgi")
            self.assertFalse((game.win64 / "wwmi_dx12.addon64").exists())
            self.assertFalse((game.win64 / "ReShade.ini").exists())
            self.assertTrue((game.win64 / "d3d12.dll").is_file())

    def test_failure_rolls_back_to_previous_mode(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            root, wwmi, _ = make_state(base)
            game = build_game_paths(root)
            paths = AppPaths(base=base / "app")
            paths.ensure()
            config = AppConfig(game_root=str(root), wwmi_dir=str(wwmi), mode="dx11")
            config.save(paths.config)
            backup = BackupService(paths.backups, keep=10)
            store = ModeAssetStore(paths.base, game, wwmi)
            with patch(
                "wuwa_dx12_launcher.core.mode_assets.get_file_version_info",
                return_value={"ProductName": "ReShade", "FileVersion": "6.8.0.3"},
            ):
                store.ensure()
            switcher = ModeSwitcher(
                config,
                paths,
                store,
                backup,
                _FakeGuard(),
                _FakeLauncher("dx11"),
                _FakeLauncher("dx12"),
                require_admin=False,
            )
            with patch(
                "wuwa_dx12_launcher.core.mode_assets.get_file_version_info",
                return_value={"ProductName": "ReShade", "FileVersion": "6.8.0.3"},
            ):
                switcher.switch("dx12", launch=True)
            failing = ModeSwitcher(
                config,
                paths,
                store,
                backup,
                _FakeGuard(),
                _FakeLauncher("dx11", AppError("E032", "inject failed")),
                _FakeLauncher("dx12"),
                require_admin=False,
            )
            with patch(
                "wuwa_dx12_launcher.core.mode_assets.get_file_version_info",
                return_value={"ProductName": "ReShade", "FileVersion": "6.8.0.3"},
            ), self.assertRaises(AppError):
                failing.switch("dx11", launch=True)
            self.assertEqual(config.mode, "dx12")
            self.assertTrue((game.win64 / "wwmi_dx12.addon64").is_file())
            self.assertEqual(
                (game.win64 / "dxgi.dll").read_bytes(), b"reshade-dxgi"
            )


class _AliveProcess:
    """Stand-in for psutil.Process while the game is still running."""

    returncode = None

    def wait(self, timeout=None):
        raise psutil.TimeoutExpired(timeout)


class _ExitedProcess:
    """Stand-in for a process that quit inside the liveness window."""

    returncode = 0

    def wait(self, timeout=None):
        return 0


class InjectorTests(unittest.TestCase):
    def test_launch_fails_fast_without_renodx_addon(self) -> None:
        """Missing add-on used to cost a 60 s E033 wait; report the file."""
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            root, wwmi, xxmi = make_state(base)
            (wwmi / "reshade" / "renodx-dlss5.addon64").unlink()
            game = build_game_paths(root)
            calls: list[int] = []
            launcher = Dx11Launcher(
                AppConfig(coexist=False),
                game,
                wwmi,
                _FakeGuard(),
                xxmi_exe=xxmi / "Resources" / "Bin" / "XXMI Launcher.exe",
                require_admin=False,
                shell_execute=lambda *args, **kwargs: calls.append(1) or 42,
            )
            with self.assertRaises(AppError) as caught:
                launcher.launch("hd")
            self.assertEqual(caught.exception.code, "E033")
            self.assertIn("renodx-dlss5.addon64", str(caught.exception))
            self.assertEqual(calls, [])

    def test_build_dx11_args(self) -> None:
        self.assertEqual(
            build_dx11_args("hd", "-dx12 -SkipSplash"),
            ["-krqlv=hd", "-dx11", "-SkipSplash"],
        )

    def test_launch_uses_xxmi_nogui_and_verifies_modules(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            root, wwmi, xxmi = make_state(base)
            game = build_game_paths(root)
            xxmi_exe = xxmi / "Resources" / "Bin" / "XXMI Launcher.exe"
            calls: list[tuple[str, list[str], str]] = []

            def fake_shell(exe, args, cwd):
                calls.append((str(exe), args, str(cwd)))
                return 42

            launcher = Dx11Launcher(
                AppConfig(coexist=False),
                game,
                wwmi,
                _FakeGuard(),
                xxmi_exe=xxmi_exe,
                require_admin=False,
                shell_execute=fake_shell,
            )

            with patch.object(launcher, "_wait_for_pid", return_value=1234), patch.object(
                launcher,
                "_wait_for_modules",
                return_value=[
                    str(wwmi / "d3d11.dll"),
                    str(wwmi / "reshade" / "d3d12.dll"),
                ],
            ), patch.object(
                launcher, "_wait_for_renodx", return_value="RenoDX DLSS"
            ), patch.object(
                launcher,
                "_probe_smooth_motion_settled",
                return_value=SmoothMotionStatus(),
            ), patch(
                "wuwa_dx12_launcher.core.dx11_injector.psutil.Process",
                return_value=_AliveProcess(),
            ):
                result = launcher.launch("uhd")
            self.assertEqual(result["pid"], 1234)
            self.assertEqual(calls[0][0], str(xxmi_exe))
            self.assertEqual(calls[0][1], ["-x", "WWMI", "-n"])
            self.assertEqual(
                (wwmi / "d3dx.ini").read_text(encoding="utf-8"),
                "[Loader]\nloader = XXMI Launcher.exe\n",
            )
            data = json.loads(
                (xxmi / "XXMI Launcher Config.json").read_text(encoding="utf-8")
            )
            importer = data["Importers"]["WWMI"]["Importer"]
            self.assertEqual(importer["resource_tier"], "UHD")
            self.assertEqual(importer["d3d11_mode_cmd_args"], "-dx11")
            self.assertEqual(importer["game_folder"], str(game.root))
            self.assertEqual(
                importer["extra_libraries"],
                str(wwmi / "reshade" / "d3d12.dll"),
            )
            self.assertTrue(importer["extra_libraries_enabled"])
            self.assertTrue(importer["extra_libraries_signature"])


    def test_reports_game_that_exits_before_first_frame(self) -> None:
        """A process that quits during ReShade teardown must be E021, not
        “已启动”: the old pid_exists() sample raced the unload and skipped the
        bundled-XXMI/runtime fallback."""
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            root, wwmi, xxmi = make_state(base)
            game = build_game_paths(root)
            launcher = Dx11Launcher(
                AppConfig(coexist=False),
                game,
                wwmi,
                _FakeGuard(),
                xxmi_exe=xxmi / "Resources" / "Bin" / "XXMI Launcher.exe",
                require_admin=False,
                shell_execute=lambda *args, **kwargs: 42,
            )
            with patch.object(launcher, "_wait_for_pid", return_value=1234), patch.object(
                launcher,
                "_wait_for_modules",
                return_value=[
                    str(wwmi / "d3d11.dll"),
                    str(wwmi / "reshade" / "d3d12.dll"),
                ],
            ), patch.object(
                launcher, "_wait_for_renodx", return_value="RenoDX DLSS"
            ), patch.object(
                launcher,
                "_probe_smooth_motion_settled",
                return_value=SmoothMotionStatus(),
            ), patch(
                "wuwa_dx12_launcher.core.dx11_injector.psutil.Process",
                return_value=_ExitedProcess(),
            ), self.assertRaises(AppError) as caught:
                launcher.launch("hd")
            self.assertEqual(caught.exception.code, "E021")
            self.assertIn("游戏启动后立即退出", str(caught.exception))

    def test_reports_game_already_gone_when_lookup_fails(self) -> None:
        """If the PID is gone before the liveness check even starts, that is
        still an immediate exit, not a successful launch."""
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            root, wwmi, xxmi = make_state(base)
            game = build_game_paths(root)
            launcher = Dx11Launcher(
                AppConfig(coexist=False),
                game,
                wwmi,
                _FakeGuard(),
                xxmi_exe=xxmi / "Resources" / "Bin" / "XXMI Launcher.exe",
                require_admin=False,
                shell_execute=lambda *args, **kwargs: 42,
            )
            with patch.object(launcher, "_wait_for_pid", return_value=1234), patch.object(
                launcher,
                "_wait_for_modules",
                return_value=[
                    str(wwmi / "d3d11.dll"),
                    str(wwmi / "reshade" / "d3d12.dll"),
                ],
            ), patch.object(
                launcher, "_wait_for_renodx", return_value="RenoDX DLSS"
            ), patch.object(
                launcher,
                "_probe_smooth_motion_settled",
                return_value=SmoothMotionStatus(),
            ), patch(
                "wuwa_dx12_launcher.core.dx11_injector.psutil.Process",
                side_effect=psutil.NoSuchProcess(1234),
            ), self.assertRaises(AppError) as caught:
                launcher.launch("hd")
            self.assertEqual(caught.exception.code, "E021")


    def test_retry_once_on_renodx_1114(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            root, wwmi, xxmi = make_state(base)
            game = build_game_paths(root)
            launcher = Dx11Launcher(
                AppConfig(coexist=False),
                game,
                wwmi,
                _FakeGuard(),
                xxmi_exe=xxmi / "Resources" / "Bin" / "XXMI Launcher.exe",
                require_admin=False,
            )
            calls: list[int] = []

            def fake_once(*args, **kwargs):
                calls.append(1)
                if len(calls) == 1:
                    raise AppError(
                        "E033",
                        "RenoDX DLSS add-on 加载失败",
                        detail="Failed to load add-on ... error code 1114",
                    )
                return {"mode": "dx11", "pid": 42}

            launcher._launch_once = fake_once  # type: ignore[method-assign]
            with patch("wuwa_dx12_launcher.core.dx11_injector.time.sleep"):
                result = launcher.launch("hd")
            self.assertEqual(result["pid"], 42)
            self.assertEqual(len(calls), 2)

    def test_smooth_motion_without_migoto_init_is_e043(self) -> None:
        """NvPresent present + no d3d11_log means the swap chain was stolen.

        The old check required >100 ``Hooking Quirk`` lines, which can never
        appear when XXMI regenerated d3dx.ini with log_level=disabled.
        """
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            root, wwmi, xxmi = make_state(base)
            game = build_game_paths(root)
            launcher = Dx11Launcher(
                AppConfig(coexist=False),
                game,
                wwmi,
                _FakeGuard(),
                xxmi_exe=xxmi / "Resources" / "Bin" / "XXMI Launcher.exe",
                require_admin=False,
                shell_execute=lambda *args, **kwargs: 42,
            )
            status = SmoothMotionStatus(
                active=True,
                windows=["InvisibleWindowClassNvPresent"],
                detail="窗口类=InvisibleWindowClassNvPresent",
            )
            with patch.object(launcher, "_wait_for_pid", return_value=1234), patch.object(
                launcher,
                "_wait_for_modules",
                return_value=[
                    str(wwmi / "d3d11.dll"),
                    str(wwmi / "reshade" / "d3d12.dll"),
                ],
            ), patch.object(
                launcher, "_wait_for_renodx", return_value="RenoDX DLSS"
            ), patch.object(
                launcher, "_probe_smooth_motion_settled", return_value=status
            ), patch.object(
                launcher, "_wait_for_migoto", return_value=False
            ), self.assertRaises(AppError) as caught:
                launcher.launch("hd")
            self.assertEqual(caught.exception.code, "E043")
            self.assertIn("插帧", str(caught.exception))

    def test_coexist_adds_swapchain_proxy_to_extra_libraries(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            root, wwmi, xxmi = make_state(base)
            (wwmi / "WuWaSwapchainProxy.dll").write_bytes(b"proxy")
            game = build_game_paths(root)
            launcher = Dx11Launcher(
                AppConfig(coexist=True),
                game,
                wwmi,
                _FakeGuard(),
                xxmi_exe=xxmi / "Resources" / "Bin" / "XXMI Launcher.exe",
                require_admin=False,
                shell_execute=lambda *args, **kwargs: 42,
            )
            with patch.object(launcher, "_wait_for_pid", return_value=1234), patch.object(
                launcher,
                "_wait_for_modules",
                return_value=[
                    str(wwmi / "d3d11.dll"),
                    str(wwmi / "reshade" / "d3d12.dll"),
                ],
            ), patch.object(
                launcher, "_wait_for_renodx", return_value="RenoDX DLSS"
            ), patch.object(
                launcher,
                "_probe_smooth_motion_settled",
                return_value=SmoothMotionStatus(),
            ), patch(
                "wuwa_dx12_launcher.core.dx11_injector.psutil.Process",
                return_value=_AliveProcess(),
            ):
                launcher.launch("hd")
            data = json.loads(
                (xxmi / "XXMI Launcher Config.json").read_text(encoding="utf-8")
            )
            importer = data["Importers"]["WWMI"]["Importer"]
            self.assertEqual(
                importer["extra_libraries"].splitlines(),
                [
                    str(wwmi / "WuWaSwapchainProxy.dll"),
                    str(wwmi / "reshade" / "d3d12.dll"),
                ],
            )
            from wuwa_dx12_launcher.core.xxmi_security import verify

            public = xxmi / "Resources" / "Security" / "public_key.der"
            self.assertTrue(
                verify(
                    public,
                    importer["extra_libraries_signature"],
                    importer["extra_libraries"].encode("utf-8"),
                )
            )

    def test_migoto_log_truncation_counts_as_started(self) -> None:
        """3DMigoto recreates d3d11_log.txt, so the new file is smaller than
        the old one; comparing sizes only ("new > old") missed that."""
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            root, wwmi, xxmi = make_state(base)
            game = build_game_paths(root)
            launcher = Dx11Launcher(
                AppConfig(coexist=False),
                game,
                wwmi,
                _FakeGuard(),
                xxmi_exe=xxmi / "Resources" / "Bin" / "XXMI Launcher.exe",
                require_admin=False,
            )
            log = wwmi / "d3d11_log.txt"
            log.write_text("old session\n" * 100, encoding="utf-8")
            stat = log.stat()
            mark = (stat.st_size, stat.st_mtime_ns)
            self.assertFalse(launcher._migoto_wrote_since(mark))
            log.write_text("D3D11 DLL starting init\n", encoding="utf-8")
            self.assertTrue(launcher._migoto_wrote_since(mark))

    def test_smooth_motion_with_log_disabled_is_not_a_hard_error(self) -> None:
        """A working machine may also run with log_level=disabled.

        Without a log there is no proof either way, so the launcher must not
        fail a launch that may well have loaded its mods; it reports that the
        state is unconfirmed instead.
        """
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            root, wwmi, xxmi = make_state(base)
            game = build_game_paths(root)
            launcher = Dx11Launcher(
                AppConfig(coexist=False),
                game,
                wwmi,
                _FakeGuard(),
                xxmi_exe=xxmi / "Resources" / "Bin" / "XXMI Launcher.exe",
                require_admin=False,
                shell_execute=lambda *args, **kwargs: 42,
            )
            status = SmoothMotionStatus(
                active=True,
                windows=["InvisibleWindowClassNvPresent"],
                detail="窗口类=InvisibleWindowClassNvPresent",
            )
            messages: list[str] = []

            def xxmi_rewrite(*args, **kwargs):
                # XXMI regenerates d3dx.ini about a second after launch.
                (wwmi / "d3dx.ini").write_text(
                    "[Loader]\nloader = XXMI Launcher.exe\n\n"
                    "[Logging]\nlog_level = disabled\n",
                    encoding="utf-8",
                )
                return "RenoDX DLSS"

            with patch.object(launcher, "_wait_for_pid", return_value=1234), patch.object(
                launcher,
                "_wait_for_modules",
                return_value=[
                    str(wwmi / "d3d11.dll"),
                    str(wwmi / "reshade" / "d3d12.dll"),
                ],
            ), patch.object(
                launcher, "_wait_for_renodx", side_effect=xxmi_rewrite
            ), patch.object(
                launcher, "_probe_smooth_motion_settled", return_value=status
            ), patch.object(
                launcher, "_wait_for_migoto", return_value=False
            ), patch(
                "wuwa_dx12_launcher.core.dx11_injector.psutil.Process",
                return_value=_AliveProcess(),
            ):
                result = launcher.launch("hd", on_status=messages.append)
            self.assertEqual(result["pid"], 1234)
            self.assertTrue(any("无法确认" in item for item in messages))

    def test_smooth_motion_with_migoto_running_is_ok(self) -> None:
        """When 3DMigoto did own the swap chain the launch still succeeds."""
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            root, wwmi, xxmi = make_state(base)
            game = build_game_paths(root)
            launcher = Dx11Launcher(
                AppConfig(coexist=False),
                game,
                wwmi,
                _FakeGuard(),
                xxmi_exe=xxmi / "Resources" / "Bin" / "XXMI Launcher.exe",
                require_admin=False,
                shell_execute=lambda *args, **kwargs: 42,
            )
            status = SmoothMotionStatus(
                active=True,
                windows=["InvisibleWindowClassNvPresent"],
                detail="窗口类=InvisibleWindowClassNvPresent",
            )

            def renodx(*args, **kwargs):
                (wwmi / "d3d11_log.txt").write_text(
                    "CreateSwapChainForHwnd hooked\n", encoding="utf-8"
                )
                return "RenoDX DLSS"

            with patch.object(launcher, "_wait_for_pid", return_value=1234), patch.object(
                launcher,
                "_wait_for_modules",
                return_value=[
                    str(wwmi / "d3d11.dll"),
                    str(wwmi / "reshade" / "d3d12.dll"),
                ],
            ), patch.object(
                launcher, "_wait_for_renodx", side_effect=renodx
            ), patch.object(
                launcher, "_probe_smooth_motion_settled", return_value=status
            ), patch(
                "wuwa_dx12_launcher.core.dx11_injector.psutil.Process",
                return_value=_AliveProcess(),
            ):
                result = launcher.launch("hd")
            self.assertEqual(result["pid"], 1234)
            self.assertTrue(result["smooth_motion"]["active"])


class Dx12LauncherTests(unittest.TestCase):
    def test_wait_for_addon(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            root, wwmi, _ = make_state(base)
            game = build_game_paths(root)
            log = game.win64 / "ReShade.log"
            log.write_text(
                "Loading add-on from 'x\\wwmi_dx12.addon64' ...\n"
                'Registered add-on "wwmi-dx12" using ReShade API version 20\n',
                encoding="utf-8",
            )

            class FakeLaunchService:
                def launch_dx12(self, *args, **kwargs):
                    return {"pid": 1}

            launcher = Dx12Launcher(AppConfig(), game, FakeLaunchService())
            text = launcher._wait_for_addon(0, timeout=1)
            self.assertIn("wwmi_dx12.addon64", text)


if __name__ == "__main__":
    unittest.main()
