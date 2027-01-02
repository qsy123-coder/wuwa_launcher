from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from wuwa_dx12_launcher.core.config import AppConfig, AppPaths
from wuwa_dx12_launcher.core.mode_assets import ModePlan
from wuwa_dx12_launcher.core.mode_switcher import ModeSwitcher
from wuwa_dx12_launcher.core import overtone_mode
from wuwa_dx12_launcher.core.overtone_mode import OvertoneLauncher
from wuwa_dx12_launcher.core.paths import build_game_paths

RUN_LINE = (
    "=== run started 2026-12-24 17:00:00 by overtone 26.1223.0 "
    "in Wuthering Waves, process 4321 ==="
)


def make_game(base: Path) -> Path:
    root = base / "Wuthering Waves Game"
    win64 = root / "Client" / "Binaries" / "Win64"
    win64.mkdir(parents=True)
    (root / "Engine").mkdir()
    (root / "Client" / "Content").mkdir(parents=True)
    (root / "Wuthering Waves.exe").write_bytes(b"MZ")
    (win64 / "Client-Win64-Shipping.exe").write_bytes(b"MZ")
    return root


class NativeConfigTests(unittest.TestCase):
    def test_native_backend_and_update_check_default_on(self) -> None:
        config = AppConfig()
        self.assertTrue(config.overtone_native_backend)
        self.assertTrue(config.overtone_update_check)

    def test_from_dict_coerces_bools(self) -> None:
        config = AppConfig.from_dict(
            {
                "overtone_native_backend": False,
                "overtone_update_check": 0,
                "overtone_elevated_direct": 1,
            }
        )
        self.assertIs(config.overtone_native_backend, False)
        self.assertIs(config.overtone_update_check, False)
        self.assertIs(config.overtone_elevated_direct, True)


class FakeService:
    def prepare_library(self, *, describe=False):
        return {}, {}, []

    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def provision(self, library=None, install=None):
        self.calls.append(("provision", library, install))
        return {}

    def play_tiers(self):
        return {
            "tiers": [
                {"tier": "sd", "has": "Ready"},
                {"tier": "hd", "has": "Absent"},
            ],
            "chosen": "sd",
            "launcher": False,
        }

    def set_tier(self, tier: str) -> None:
        self.calls.append(("set_tier", tier))

    def deploy(self):
        self.calls.append(("deploy",))
        return [{"id": "native", "label": "placed dxgi", "did": "Wrote"}]

    def play(self):
        self.calls.append(("play",))
        return [{"id": "play", "label": "started", "did": "Wrote"}]

    def runtime_launcher(self):
        return {
            "start_client_directly": False,
            "launch_arguments": "-krqlv=uhd",
            "keys_held": 0,
            "addon": None,
        }

    def update_runtime_launcher(self, **changes):
        self.calls.append(("update_runtime_launcher", changes))
        return self.runtime_launcher()


class NativeTierRecoveryTests(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.config = AppConfig(overtone_native_backend=True, resource_tier="hd",
                                resource_tier_user_set=True, overtone_tier_fallback=True)
        self.launcher = OvertoneLauncher(self.config, build_game_paths(make_game(base)))
        self.service = FakeService()
        self.tiers = {"chosen": "uhd", "tiers": [
            {"tier": "hd", "has": "Ready"}, {"tier": "uhd", "has": "Ready"}]}
        self.service.play_tiers = mock.Mock(return_value=self.tiers)
        self.refused = overtone_mode.TimbreCommandError(
            "play_game", "Refused", "setup required: update this texture tier in the game's launcher")
        self.service.play = mock.Mock(side_effect=[self.refused, []])
        self.enterContext(mock.patch.object(self.launcher, "native_service", return_value=self.service))
        self.enterContext(mock.patch.object(self.launcher, "native_provision"))
        self.enterContext(mock.patch("wuwa_dx12_launcher.core.launcher.LaunchService.is_game_running",
                                     return_value=(False, "")))
        for name, result in [
            ("_client_pids", []), ("_wait_native_game_process", (True, 123)),
            ("_log_game_process_snapshot", None), ("_ensure_game_process_watch", None),
            ("_wait_launch_run", {"version": "27.101.0", "pid": "123", "line": RUN_LINE}),
        ]:
            self.enterContext(mock.patch.object(overtone_mode, name, return_value=result))

    def test_refused_hd_retries_ready_uhd_once(self):
        result = self.launcher.launch(tier="hd")
        self.assertEqual((result["tier"], result["fallback_attempt"]), ("uhd", 1))
        self.assertEqual(self.service.play.call_count, 2)
        self.assertEqual([c[1] for c in self.service.calls if c[0]=="set_tier"], ["hd", "uhd"])
        self.assertEqual(self.config.resource_tier, "hd")

    def test_absent_hd_not_sent(self):
        self.tiers["tiers"][0]["has"] = "Absent"
        self.service.play.side_effect = [[]]
        self.assertEqual(self.launcher.launch(tier="hd")["tier"], "uhd")
        self.assertNotIn(("set_tier", "hd"), self.service.calls)

    def test_disabled_or_no_ready_alternative_stops_with_resource_error(self):
        for enabled in (False, True):
            self.config.overtone_tier_fallback = enabled
            self.tiers["tiers"][1]["has"] = "Outdated" if enabled else "Ready"
            self.service.play.side_effect = self.refused
            with self.assertRaises(overtone_mode.AppError) as ctx:
                self.launcher.launch(tier="hd")
            self.assertEqual(ctx.exception.code, overtone_mode.ErrorCode.TIER_NOT_INSTALLED)
            self.assertNotIn(("set_tier", "uhd"), self.service.calls)

    def test_second_refusal_does_not_loop(self):
        self.service.play.side_effect = self.refused
        with self.assertRaises(overtone_mode.AppError) as ctx:
            self.launcher.launch(tier="hd")
        self.assertEqual(ctx.exception.code, overtone_mode.ErrorCode.TIER_NOT_INSTALLED)
        self.assertEqual(self.service.play.call_count, 2)


class NativeLaunchTests(unittest.TestCase):
    def test_cannot_start_during_component_update(self):
        from wuwa_dx12_launcher.gui.launch_page import LaunchPage

        page = mock.Mock(_overtone_only=False, _updating=True, _busy=False, _ready=True)
        LaunchPage.start(page, "overtone")
        page._set_status.assert_called_once()
        page._needs_admin_for_start.assert_not_called()
        page._thread.assert_not_called()

    def test_play_access_denied_only_retries_without_a_live_client(self):
        for pids in ([], [4321]):
            with self.subTest(pids=pids), tempfile.TemporaryDirectory() as tmp:
                launcher = OvertoneLauncher(
                    AppConfig(overtone_native_backend=True),
                    build_game_paths(make_game(Path(tmp))),
                )
                service = FakeService()
                service.play = mock.Mock(side_effect=overtone_mode.TimbreCommandError(
                    "play_game", "Io", "拒绝访问。 (os error 5)"
                ))
                with (
                    mock.patch.object(launcher, "native_service", return_value=service),
                    mock.patch.object(launcher, "native_provision"),
                    mock.patch.object(launcher, "ensure_native_runtime_ready"),
                    mock.patch.object(launcher, "_ensure_runtime_deployed", return_value=[
                        {"id": "launcher-elevated-deploy", "did": "Wrote"}
                    ]),
                    mock.patch.object(launcher, "_runtime_files_missing", return_value=[]),
                    mock.patch.object(overtone_mode, "_client_pids", return_value=pids),
                    mock.patch.object(overtone_mode, "_ensure_game_process_watch"),
                    mock.patch.object(launcher, "_start_client_elevated", return_value={}) as start,
                    mock.patch.object(overtone_mode, "_wait_native_game_process", return_value=(False, 0)),
                    mock.patch.object(launcher, "_forget_elevated_direct"),
                    mock.patch(
                        "wuwa_dx12_launcher.core.launcher.LaunchService.is_game_running",
                        return_value=(False, ""),
                    ),
                ):
                    with self.assertRaises(overtone_mode.AppError):
                        launcher.launch(tier="uhd")
                    service.play.assert_called_once()
                    self.assertEqual(start.call_count, 0 if pids else 1)

    def test_launch_routes_to_native_and_uses_selected_tier(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = make_game(base)
            config = AppConfig(
                overtone_native_backend=True,
                resource_tier="uhd",
                resource_tier_user_set=True,
            )
            launcher = OvertoneLauncher(config, build_game_paths(root))
            service = FakeService()
            with (
                mock.patch.object(launcher, "native_service", return_value=service),
                mock.patch.object(launcher, "native_provision") as provision,
                mock.patch(
                    "wuwa_dx12_launcher.core.launcher.LaunchService.is_game_running",
                    return_value=(False, ""),
                ),
                mock.patch(
                    "wuwa_dx12_launcher.core.launcher.LaunchService._process_names",
                    return_value=["client-win64-shipping.exe"],
                ),
                mock.patch(
                    "wuwa_dx12_launcher.core.overtone_mode.psutil.process_iter",
                    return_value=[
                        SimpleNamespace(
                            info={"name": "client-win64-shipping.exe"},
                            as_dict=lambda attrs: {
                                "name": "client-win64-shipping.exe", "pid": 4321,
                            },
                        )
                    ],
                ),
                mock.patch(
                    "wuwa_dx12_launcher.core.overtone_mode.read_new_log",
                    return_value=(RUN_LINE, len(RUN_LINE)),
                ),
                mock.patch(
                    "wuwa_dx12_launcher.core.overtone_mode.parse_run_line",
                    return_value={
                        "version": "26.1223.0",
                        "pid": "4321",
                        "line": RUN_LINE,
                    },
                ),
                mock.patch("wuwa_dx12_launcher.core.overtone_mode.time.sleep"),
            ):
                payload = launcher.launch(tier="uhd")
            provision.assert_called_once()
            self.assertIn(("set_tier", "uhd"), service.calls)
            self.assertIn(("deploy",), service.calls)
            self.assertIn(("play",), service.calls)
            self.assertTrue(payload["native"])
            self.assertEqual(payload["tier"], "uhd")
            self.assertEqual(payload["pid"], 4321)
            self.assertEqual(payload["overtone_version"], "26.1223.0")

    def test_without_user_choice_does_not_force_tier(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = make_game(base)
            config = AppConfig(
                overtone_native_backend=True,
                resource_tier="hd",
                resource_tier_user_set=False,
            )
            launcher = OvertoneLauncher(config, build_game_paths(root))
            service = FakeService()
            with (
                mock.patch.object(launcher, "native_service", return_value=service),
                mock.patch.object(launcher, "native_provision"),
                mock.patch(
                    "wuwa_dx12_launcher.core.launcher.LaunchService.is_game_running",
                    return_value=(False, ""),
                ),
                mock.patch(
                    "wuwa_dx12_launcher.core.launcher.LaunchService._process_names",
                    return_value=["client-win64-shipping.exe"],
                ),
                mock.patch(
                    "wuwa_dx12_launcher.core.overtone_mode.psutil.process_iter",
                    return_value=[
                        SimpleNamespace(
                            info={"name": "client-win64-shipping.exe"},
                            as_dict=lambda attrs: {
                                "name": "client-win64-shipping.exe", "pid": 4321,
                            },
                        )
                    ],
                ),
                mock.patch(
                    "wuwa_dx12_launcher.core.overtone_mode.read_new_log",
                    return_value=(RUN_LINE, len(RUN_LINE)),
                ),
                mock.patch(
                    "wuwa_dx12_launcher.core.overtone_mode.parse_run_line",
                    return_value={
                        "version": "26.1223.0",
                        "pid": "4321",
                        "line": RUN_LINE,
                    },
                ),
                mock.patch("wuwa_dx12_launcher.core.overtone_mode.time.sleep"),
            ):
                payload = launcher.launch(tier="hd")
            self.assertNotIn(("set_tier", "hd"), service.calls)
            self.assertIn(("play",), service.calls)
            self.assertEqual(payload["tier"], "sd")

    def test_saved_elevated_direct_skips_timbre_play(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = make_game(base)
            config = AppConfig(
                overtone_native_backend=True,
                resource_tier="hd",
                resource_tier_user_set=True,
                overtone_elevated_direct=True,
            )
            launcher = OvertoneLauncher(config, build_game_paths(root))
            service = FakeService()
            with (
                mock.patch.object(launcher, "native_service", return_value=service),
                mock.patch.object(launcher, "native_provision"),
                mock.patch(
                    "wuwa_dx12_launcher.core.launcher.LaunchService.is_game_running",
                    return_value=(False, ""),
                ),
                mock.patch(
                    "wuwa_dx12_launcher.core.launcher.shell_execute_runas",
                    return_value=42,
                ) as runas,
                mock.patch.object(
                    overtone_mode,
                    "_wait_native_game_process",
                    return_value=(True, 4321),
                ),
                mock.patch.object(
                    overtone_mode,
                    "_detect_client_restart_loop",
                    return_value=(False, [4321]),
                ),
                mock.patch.object(overtone_mode, "_ensure_game_process_watch"),
                mock.patch.object(overtone_mode, "_log_game_process_snapshot"),
                mock.patch(
                    "wuwa_dx12_launcher.core.overtone_mode.read_new_log",
                    return_value=(RUN_LINE, len(RUN_LINE)),
                ),
                mock.patch(
                    "wuwa_dx12_launcher.core.overtone_mode.parse_run_line",
                    return_value={
                        "version": "26.1223.0",
                        "pid": "4321",
                        "line": RUN_LINE,
                    },
                ),
                mock.patch("wuwa_dx12_launcher.core.overtone_mode.time.sleep"),
            ):
                payload = launcher.launch(tier="hd")
            self.assertNotIn(("play",), service.calls)
            self.assertIn(("deploy",), service.calls)
            runas.assert_called_once()
            args = runas.call_args[0]
            self.assertTrue(
                str(args[0]).endswith("Client-Win64-Shipping.exe")
            )
            self.assertEqual(list(args[1]), ["-dx12", "-krqlv=hd"])
            self.assertTrue(payload["direct"])
            self.assertEqual(payload["pid"], 4321)

    def test_remember_elevated_direct_persists_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = make_game(base)
            config_path = base / "config.json"
            config = AppConfig(overtone_elevated_direct=False)
            launcher = OvertoneLauncher(
                config, build_game_paths(root), config_path=config_path
            )
            launcher._remember_elevated_direct()
            self.assertTrue(config.overtone_elevated_direct)
            self.assertTrue(config_path.is_file())
            stored = AppConfig.load(config_path)
            self.assertTrue(stored.overtone_elevated_direct)
            launcher._forget_elevated_direct()
            self.assertFalse(config.overtone_elevated_direct)
            self.assertFalse(AppConfig.load(config_path).overtone_elevated_direct)


class SetOvertoneLibraryTests(unittest.TestCase):
    def test_set_library_updates_settings_profile_and_service(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            appdata = base / "roaming"
            overtone = appdata / "Overtone"
            overtone.mkdir(parents=True)
            ini = overtone / "settings.ini"
            ini.write_text(
                "[Overtone]\nSettings=3\n\n[Game.wuwa]\n"
                + "Library=C:\\old\\Mods\n"
                + "Install=C:\\game\n"
                + "Organize=1\n",
                encoding="utf-8",
            )
            newlib = base / "NewMods"
            newlib.mkdir()
            service = mock.MagicMock()
            with mock.patch.dict(
                os.environ, {"APPDATA": str(appdata)}
            ):
                info = overtone_mode.set_overtone_library(
                    newlib, install_dir=r"C:\game", service=service
                )
            text = ini.read_text(encoding="utf-8")
            self.assertIn(f"Library={newlib}", text)
            self.assertIn(r"Install=C:\game", text)
            self.assertTrue((newlib / "overtone.profile.toml").is_file())
            self.assertTrue(info["profile_created"])
            service.set_library.assert_called_once_with(newlib)

    def test_set_library_updates_timbre_config_without_service(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            appdata = base / "roaming"
            game_dir = appdata / "com.timbre.app" / "games" / "wuwa"
            game_dir.mkdir(parents=True)
            config = game_dir / "config.json"
            config.write_text(
                json.dumps(
                    {
                        "mods_root": r"C:\old\Mods",
                        "game_folder": r"C:\game",
                        "tint": [1, 2, 3, 255],
                    }
                ),
                encoding="utf-8",
            )
            newlib = base / "NewMods"
            newlib.mkdir()
            with mock.patch.dict(
                os.environ, {"APPDATA": str(appdata)}
            ):
                info = overtone_mode.set_overtone_library(newlib)
            data = json.loads(config.read_text(encoding="utf-8"))
            self.assertEqual(data["mods_root"], str(newlib))
            self.assertEqual(data["game_folder"], r"C:\game")
            self.assertEqual(data["tint"], [1, 2, 3, 255])
            self.assertEqual(info["timbre_config"], str(config))

    def test_preferred_library_honors_explicit_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = make_game(base)
            explicit = base / "ExplicitMods"
            explicit.mkdir()
            config = AppConfig(
                overtone_library=str(explicit),
                wwmi_dir=str(base / "WWMI"),
            )
            launcher = overtone_mode.OvertoneLauncher(
                config, build_game_paths(root)
            )
            self.assertEqual(launcher._preferred_library(), explicit)


class RefusedDeployService(FakeService):
    def deploy(self):
        self.calls.append(("deploy",))
        return [
            {
                "id": "dxcompiler.dll",
                "label": "dxcompiler.dll: 拒绝访问。 (os error 5)",
                "did": "Refused",
            }
        ]


class ElevatedDeployFallbackTests(unittest.TestCase):
    def test_overlapping_setup_does_not_write_game_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            launcher, _ = self._launcher(base, make_game(base))
            steps = [{
                "did": "Blocked",
                "label": "setup required: choose distinct game, library and state directories",
            }]
            with mock.patch.object(launcher, "_deploy_runtime_with_launcher") as deploy:
                with self.assertRaises(overtone_mode.AppError) as ctx:
                    launcher._ensure_runtime_deployed(steps)
            self.assertEqual(ctx.exception.code, overtone_mode.ErrorCode.OVERTONE_MOD_PROFILE)
            deploy.assert_not_called()

    def test_old_host_refusal_retries_after_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            launcher, _ = self._launcher(base, make_game(base))
            win64 = Path(launcher.game.win64)
            old = b"by overtone 26.1224.0 overtone.log"
            (win64 / "dxgi.dll").write_bytes(old)
            (win64 / "version.dll").write_bytes(b"third party")
            service = mock.Mock()
            refused = [{"did": "Refused", "label": "dxgi.dll is an older Overtone's, which would load beside this one."}]
            service.deploy.side_effect = [refused, [{"did": "Wrote"}]]
            with mock.patch.object(overtone_mode, "_client_pids", return_value=[]):
                self.assertEqual(launcher._call_native_deploy(service), [{"did": "Wrote"}])
            self.assertFalse((win64 / "dxgi.dll").exists())
            self.assertEqual((win64 / "version.dll").read_bytes(), b"third party")
            self.assertEqual(next((base / "cache").rglob("dxgi.dll")).read_bytes(), old)

    def test_live_game_or_backup_error_keeps_host(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            launcher, _ = self._launcher(base, make_game(base))
            host = Path(launcher.game.win64) / "version.dll"
            host.write_bytes(b"OvertoneStartStub")
            with (
                mock.patch.object(overtone_mode, "_client_pids", side_effect=[[42], []]),
                mock.patch.object(overtone_mode.shutil, "copy2", side_effect=OSError("disk full")) as copy,
            ):
                for _ in range(2):
                    with self.assertRaises(overtone_mode.AppError):
                        launcher._retire_old_hosts()
                    self.assertEqual(host.read_bytes(), b"OvertoneStartStub")
                copy.assert_called_once()

    def test_permission_fallback_uses_modern_layout(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            launcher, payload = self._launcher(base, make_game(base))
            (payload / "changes.toml").write_text(
                'product = "runtime"\nversion = "27.101.0"\n'
            )
            (payload / "overtone-d3d12-runtime.dll").write_bytes(b"modern")
            win64 = Path(launcher.game.win64)
            (win64 / "dxgi.dll").write_bytes(b"by overtone overtone.log")
            (win64 / "version.dll").write_bytes(b"OvertoneStartStub")
            with (
                mock.patch.object(overtone_mode, "_client_pids", return_value=[]),
                mock.patch.object(launcher, "_overtone_payload_dir", return_value=payload),
                mock.patch.object(overtone_mode, "is_overtone_d3d12_runtime", return_value=True),
                mock.patch("wuwa_dx12_launcher.core.win32.is_admin", return_value=True),
            ):
                launcher._ensure_runtime_deployed([{"did": "Refused", "label": "os error 5"}])
            win64 = Path(launcher.game.win64)
            self.assertEqual((win64 / "d3d12.dll").read_bytes(), b"modern")
            self.assertFalse((win64 / "dxgi.dll").exists())
            self.assertFalse((win64 / "version.dll").exists())

    def _launcher(self, base: Path, root: Path):
        payload = base / "payload"
        payload_dir = payload / "overtone"
        payload_dir.mkdir(parents=True)
        for source_name in overtone_mode.OVERTONE_FILES:
            (payload_dir / source_name).write_bytes(
                f"new-{source_name}".encode("ascii")
            )
        config = AppConfig(overtone_native_backend=True)
        launcher = overtone_mode.OvertoneLauncher(
            config,
            build_game_paths(root),
            payload_root=payload,
            cache_root=base / "cache",
        )
        return launcher, payload_dir

    def test_refused_deploy_is_copied_by_elevated_launcher(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = make_game(base)
            launcher, payload_dir = self._launcher(base, root)
            win64 = Path(launcher.game.win64)
            (win64 / "dxgi.dll").write_bytes(b"old-dxgi")
            service = RefusedDeployService()
            with (
                mock.patch.object(
                    launcher, "native_service", return_value=service
                ),
                mock.patch.object(launcher, "native_provision"),
                mock.patch.object(
                    launcher,
                    "_overtone_payload_dir",
                    return_value=payload_dir,
                ),
                mock.patch(
                    "wuwa_dx12_launcher.core.win32.is_admin",
                    return_value=True,
                ),
            ):
                steps = launcher.native_deploy()
            self.assertTrue(
                any(
                    isinstance(step, dict)
                    and step.get("id") == "launcher-elevated-deploy"
                    and step.get("did") == "Wrote"
                    for step in steps
                )
            )
            for source_name, (target_name, _pin) in (
                overtone_mode.OVERTONE_FILES.items()
            ):
                self.assertEqual(
                    (win64 / target_name).read_bytes(),
                    (payload_dir / source_name).read_bytes(),
                )
            backups = list(
                (base / "cache").rglob("dxgi.dll")
            )
            self.assertTrue(backups)
            self.assertEqual(backups[0].read_bytes(), b"old-dxgi")
            self.assertEqual(launcher._runtime_files_missing(), [])

    def test_refused_deploy_without_admin_asks_for_elevation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = make_game(base)
            launcher,payload_dir = self._launcher(base, root)
            refused = [
                {
                    "id": "dxcompiler.dll",
                    "label": "拒绝访问。 (os error 5)",
                    "did": "Refused",
                }
            ]
            with (
                mock.patch.object(
                    launcher,
                    "_overtone_payload_dir",
                    return_value=payload_dir,
                ),
                mock.patch(
                    "wuwa_dx12_launcher.core.win32.is_admin",
                    return_value=False,
                ),
            ):
                with self.assertRaises(overtone_mode.AppError) as ctx:
                    launcher._ensure_runtime_deployed(refused)
            self.assertEqual(
                ctx.exception.code, overtone_mode.ErrorCode.ELEVATION_REQUIRED
            )

    def test_older_native_build_requests_update_before_reading_library(self):
        from unittest.mock import patch
        from wuwa_dx12_launcher.core import update_network
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            launcher, _ = self._launcher(base, make_game(base))
            with (
                patch.object(launcher, "timbre_version", return_value="26.1224.0"),
                patch.object(launcher, "_local_release_index_text", return_value="index"),
                patch.object(update_network, "parse_latest_products",
                             return_value={"timbre": "27.101.1"}),
            ):
                with self.assertRaises(overtone_mode.AppError) as exc:
                    launcher._check_native_build()
                self.assertTrue(exc.exception.context["runtime_update_required"])

    def test_native_migration_reloads_old_export_without_rewriting_description(self):
        from wuwa_dx12_launcher.core.timbre_service import TimbreService
        from unittest.mock import Mock

        with tempfile.TemporaryDirectory() as tmp:
            library = Path(tmp)
            mod = library / "character/qingxiao/office"
            (mod / ".overtone").mkdir(parents=True)
            (library / ".overtone").mkdir()
            (library / ".overtone/library.toml").write_text("description = 98\nexport = 36")
            desc = mod / "overtone.mod.toml"
            desc.write_text('format = 98\nid = "keep"\n')
            export = mod / ".overtone/export.toml"
            export.write_text("export = 35")
            client = Mock()
            client.stand_down.side_effect = lambda: export.write_text("export = 36")
            service = TimbreService(client)
            service.rescan = Mock(return_value={})
            service.game_config = lambda: {"mods_root": str(library)}
            service.mod_index = lambda: [{"path": str(mod)}]
            self.assertEqual(service.prepare_library()[2], [mod.resolve()])
            self.assertEqual(service.prepare_library()[2], [])
            client.stand_down.assert_called_once()
            self.assertEqual(desc.read_text(), 'format = 98\nid = "keep"\n')
            desc.write_text("format = 92")
            service.prepare_library()
            service.prepare_library()
            self.assertEqual(client.stand_down.call_count, 2)
            self.assertEqual(desc.read_text(), "format = 92")

    def test_successful_deploy_does_not_copy_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = make_game(base)
            launcher, payload_dir = self._launcher(base, root)
            with mock.patch.object(
                launcher,
                "_overtone_payload_dir",
                return_value=payload_dir,
            ):
                steps = launcher._ensure_runtime_deployed(
                    [{"id": "native", "label": "placed", "did": "Wrote"}]
                )
            self.assertEqual(
                steps, [{"id": "native", "label": "placed", "did": "Wrote"}]
            )
            self.assertFalse((Path(launcher.game.win64) / "dxgi.dll").exists())


class RetryDeployService(FakeService):
    def __init__(self, responses):
        super().__init__()
        self.responses = list(responses)
        self.deploy_calls = 0

    def deploy(self):
        self.deploy_calls += 1
        self.calls.append(("deploy",))
        if not self.responses:
            return [{"id": "runtime", "label": "Runtime is current", "did": "Held"}]
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class NativeDeployRecoveryTests(unittest.TestCase):
    def _launcher(self, base: Path, root: Path):
        payload = base / "payload"
        payload_dir = payload / "overtone"
        payload_dir.mkdir(parents=True)
        for source_name in overtone_mode.OVERTONE_FILES:
            (payload_dir / source_name).write_bytes(
                f"new-{source_name}".encode("ascii")
            )
        launcher = overtone_mode.OvertoneLauncher(
            AppConfig(overtone_native_backend=True),
            build_game_paths(root),
            payload_root=payload,
            cache_root=base / "cache",
        )
        return launcher, payload_dir

    def test_target_is_held_is_retried(self) -> None:
        from wuwa_dx12_launcher.core.timbre_client import TimbreCommandError

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = make_game(base)
            launcher, payload_dir = self._launcher(base, root)
            service = RetryDeployService(
                [
                    TimbreCommandError(
                        "deploy_runtime",
                        "NotFound",
                        "not found: target is held (Unknown)",
                    ),
                    [{"id": "runtime", "label": "Runtime updated", "did": "Wrote"}],
                ]
            )
            with (
                mock.patch.object(
                    launcher, "native_service", return_value=service
                ),
                mock.patch.object(launcher, "native_provision"),
                mock.patch.object(
                    launcher,
                    "_overtone_payload_dir",
                    return_value=payload_dir,
                ),
                mock.patch.object(overtone_mode.time, "sleep"),
            ):
                steps = launcher.native_deploy()
            self.assertEqual(service.deploy_calls, 2)
            self.assertEqual(steps[0]["did"], "Wrote")

    def test_blocked_foreign_runtime_file_is_backed_up_cleared_and_retried(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = make_game(base)
            launcher, payload_dir = self._launcher(base, root)
            win64 = Path(launcher.game.win64)
            foreign = win64 / "d3d12.dll"
            foreign.write_bytes(b"old-overtone-baseline-stub")
            blocked = (
                f"{foreign} is another tool's, in the place Overtone needs. "
                "Rename or remove it."
            )
            service = RetryDeployService(
                [
                    [{"id": "runtime", "label": blocked, "did": "Blocked"}],
                    [{"id": "runtime", "label": "Runtime updated", "did": "Wrote"}],
                ]
            )
            with (
                mock.patch.object(
                    launcher, "native_service", return_value=service
                ),
                mock.patch.object(launcher, "native_provision"),
                mock.patch.object(
                    launcher,
                    "_overtone_payload_dir",
                    return_value=payload_dir,
                ),
                mock.patch.object(overtone_mode.time, "sleep"),
            ):
                steps = launcher.native_deploy()
            self.assertEqual(service.deploy_calls, 2)
            self.assertFalse(foreign.exists())
            backups = list((base / "cache").rglob("d3d12.dll"))
            self.assertEqual(len(backups), 1)
            self.assertEqual(backups[0].read_bytes(), b"old-overtone-baseline-stub")
            self.assertEqual(steps[0]["did"], "Wrote")

    def test_foreign_occupant_settings_is_backed_up_cleared_and_retried(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = make_game(base)
            launcher, payload_dir = self._launcher(base, root)
            win64 = Path(launcher.game.win64)
            foreign = win64 / "overtone.settings.json"
            foreign.write_bytes(b'{"old": true}')
            blocked = f"{foreign} — foreign_occupant"
            service = RetryDeployService(
                [
                    [{"id": "runtime", "label": blocked, "did": "Blocked"}],
                    [{"id": "runtime", "label": "Runtime updated", "did": "Wrote"}],
                ]
            )
            with (
                mock.patch.object(
                    launcher, "native_service", return_value=service
                ),
                mock.patch.object(launcher, "native_provision"),
                mock.patch.object(
                    launcher,
                    "_overtone_payload_dir",
                    return_value=payload_dir,
                ),
                mock.patch.object(overtone_mode.time, "sleep"),
            ):
                steps = launcher.native_deploy()
            self.assertEqual(service.deploy_calls, 2)
            self.assertFalse(foreign.exists())
            backups = list(
                (base / "cache").rglob("overtone.settings.json")
            )
            self.assertEqual(len(backups), 1)
            self.assertEqual(backups[0].read_bytes(), b'{"old": true}')
            self.assertEqual(steps[0]["did"], "Wrote")

    def test_pathless_deployment_conflict_clears_all_overtone_runtime_names(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = make_game(base)
            launcher, payload_dir = self._launcher(base, root)
            win64 = Path(launcher.game.win64)
            for name in (
                "d3d12.dll",
                "dxgi.dll",
                "version.dll",
                "dxcompiler.dll",
                "overtone.settings.json",
            ):
                (win64 / name).write_bytes(f"old-{name}".encode("ascii"))
            service = RetryDeployService(
                [
                    [
                        {
                            "id": "runtime",
                            "label": "resolve deployment conflicts first",
                            "did": "Blocked",
                        }
                    ],
                    [{"id": "runtime", "label": "Runtime updated", "did": "Wrote"}],
                ]
            )
            with (
                mock.patch.object(
                    launcher, "native_service", return_value=service
                ),
                mock.patch.object(launcher, "native_provision"),
                mock.patch.object(
                    launcher,
                    "_overtone_payload_dir",
                    return_value=payload_dir,
                ),
                mock.patch.object(overtone_mode.time, "sleep"),
            ):
                steps = launcher.native_deploy()
            self.assertEqual(service.deploy_calls, 2)
            for name in (
                "d3d12.dll",
                "dxgi.dll",
                "version.dll",
                "dxcompiler.dll",
                "overtone.settings.json",
            ):
                self.assertFalse((win64 / name).exists(), name)
                backups = list((base / "cache").rglob(name))
                self.assertEqual(
                    backups[0].read_bytes(),
                    f"old-{name}".encode("ascii"),
                )
            self.assertEqual(steps[0]["did"], "Wrote")

    def test_new_layout_counts_as_deployed_when_runtime_present(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = make_game(base)
            launcher, _payload_dir = self._launcher(base, root)
            win64 = Path(launcher.game.win64)
            (win64 / "d3d12.dll").write_bytes(
                b"MZ" + b"\x00" * 64 + b"by overtone" + b"overtone.log"
            )
            (win64 / "overtone.settings.json").write_bytes(b"{}")
            self.assertEqual(launcher._runtime_files_missing(), [])


class NativeRuntimePreflightTests(unittest.TestCase):
    def setUp(self):
        local = tempfile.TemporaryDirectory()
        self.addCleanup(local.cleanup)
        self.enterContext(mock.patch.dict(os.environ, LOCALAPPDATA=local.name))

    def test_consumed_runtime_restored_without_network(self):
        with tempfile.TemporaryDirectory() as tmp:
            launcher, payload, appdata, runtime = self._runtime_repair_fixture(
                Path(tmp), with_game_copy=False
            )
            dll = payload / "overtone-d3d12-runtime.dll"
            dll.write_bytes(runtime)
            with (
                mock.patch.dict(os.environ, APPDATA=str(appdata)),
                mock.patch.object(overtone_mode.update_network, "download_file") as download,
            ):
                launcher.ensure_native_runtime_ready()
                dll.unlink()
                launcher.ensure_native_runtime_ready()
                self.assertEqual(dll.read_bytes(), runtime)
                download.assert_not_called()

    def test_process_still_running_after_kill(self):
        from wuwa_dx12_launcher.core import process_guard

        process = mock.Mock(info={"name": process_guard.GAME_PROCESS, "pid": 17})
        process.wait.side_effect = process_guard.psutil.TimeoutExpired(5, pid=17)
        with mock.patch.object(process_guard.psutil, "process_iter", return_value=[process]):
            with self.assertRaises(overtone_mode.AppError) as ctx:
                process_guard.ProcessGuard().stop()
        self.assertEqual(ctx.exception.code, overtone_mode.ErrorCode.PROCESS_STOP_FAILED)
        self.assertEqual(process.wait.call_count, 2)

    INDEX = """format = 1
sequence = 70
[[release]]
product = "runtime"
version = "26.1224.0"
[[release.file]]
name = "overtone-dxgi.dll"
url = "https://example/old-dxgi.dll"
size = 4
sha256 = "oldhash"
[[release]]
product = "runtime"
version = "26.1231.0"
[[release.file]]
name = "overtone.settings.json"
url = "https://example/settings.json"
size = {settings_size}
sha256 = "{settings_hash}"
[[release.file]]
name = "dxcompiler.dll"
url = "https://example/dxcompiler.dll"
size = {dxc_size}
sha256 = "{dxc_hash}"
"""

    def _setup(self, tmp: Path, changes_version: str, *, settings: bytes | None):
        import hashlib

        base = tmp
        root = make_game(base)
        appdata = base / "appdata"
        payload = appdata / "Overtone" / "payload"
        payload.mkdir(parents=True)
        (payload / "changes.toml").write_text(
            f'product = "runtime"\nversion = "{changes_version}"\n',
            encoding="utf-8",
        )
        settings_bytes = settings if settings is not None else b"new-settings"
        dxc_bytes = b"new-dxc"
        if settings is not None:
            (payload / "overtone.settings.json").write_bytes(settings)
            (payload / "dxcompiler.dll").write_bytes(dxc_bytes)
        index = self.INDEX.format(
            settings_size=len(settings_bytes),
            settings_hash=hashlib.sha256(settings_bytes).hexdigest(),
            dxc_size=len(dxc_bytes),
            dxc_hash=hashlib.sha256(dxc_bytes).hexdigest(),
        )
        kept = appdata / "com.timbre.app" / "releases" / "kept.toml"
        kept.parent.mkdir(parents=True)
        # Timbre rewrites kept.toml with a 128-hex signature line first.
        kept.write_text(("cd" * 64) + chr(10) + index, encoding="utf-8")
        launcher = OvertoneLauncher(
            AppConfig(overtone_native_backend=True),
            build_game_paths(root),
        )
        return launcher, payload, appdata

    def test_old_runtime_is_blocked_with_update_hint(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            launcher, _payload, appdata = self._setup(
                Path(tmp), "26.1224.0", settings=b""
            )
            with mock.patch.dict(os.environ, {"APPDATA": str(appdata)}):
                with self.assertRaises(overtone_mode.AppError) as ctx:
                    launcher.ensure_native_runtime_ready()
            self.assertIn("尚未更新", str(ctx.exception))
            self.assertTrue(ctx.exception.context["runtime_update_required"])

    def test_update_is_offered_after_rollback_and_requires_confirmation(self):
        from wuwa_dx12_launcher.gui import launch_page

        exc = overtone_mode.AppError(
            overtone_mode.ErrorCode.MODE_ASSET_MISSING, "版本过旧",
            context={"runtime_update_required": True},
        )
        for accept in (True, False):
            page = mock.Mock(mode_cards={})
            with mock.patch.object(launch_page, "ask_confirm", return_value=accept):
                launch_page.LaunchPage._dx_fallback_done(page, exc, "DX12 Overtone")
            self.assertEqual(page._start_update.called, accept)

    def test_missing_settings_is_restored_from_mirror(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            launcher, payload, appdata = self._setup(
                Path(tmp), "26.1231.0", settings=None
            )
            calls = []

            def fake_download(url, dest, **kwargs):
                calls.append((url, Path(dest).name, kwargs.get("sha256")))
                Path(dest).write_bytes(b"new-settings")
                return "fake"

            route = overtone_mode.update_network.NetworkRoute(
                route="direct", ok=True, direct_ok=True
            )
            with (
                mock.patch.dict(os.environ, {"APPDATA": str(appdata)}),
                mock.patch.object(
                    overtone_mode.update_network,
                    "choose_network_route",
                    return_value=route,
                ),
                mock.patch.object(
                    overtone_mode.update_network,
                    "download_file",
                    side_effect=fake_download,
                ),
            ):
                # dxcompiler is also missing in this fixture; supply it in a
                # fake download too by creating the expected file first.
                (payload / "dxcompiler.dll").write_bytes(b"new-dxc")
                launcher.ensure_native_runtime_ready()
            self.assertEqual([c[1] for c in calls], ["overtone.settings.json"])
            self.assertEqual(
                (payload / "overtone.settings.json").read_bytes(),
                b"new-settings",
            )


    def test_updated_payload_runtime_beats_stale_game_dxgi(self) -> None:
        import hashlib

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = make_game(base)
            win64 = Path(root) / "Client" / "Binaries" / "Win64"
            old_dxgi = b"old-game-dxgi"
            new_dxgi = b"new-payload-dxgi"
            settings = b"new-settings"
            (win64 / "dxgi.dll").write_bytes(old_dxgi)
            index = (
                "format = 1" + chr(10)
                + "[[release]]" + chr(10)
                + 'product = "runtime"' + chr(10)
                + 'version = "26.1224.0"' + chr(10)
                + "[[release.file]]" + chr(10)
                + 'name = "overtone-dxgi.dll"' + chr(10)
                + 'url = "https://example/old-dxgi.dll"' + chr(10)
                + "size = 13" + chr(10)
                + 'sha256 = "' + hashlib.sha256(old_dxgi).hexdigest() + '"' + chr(10)
                + "[[release]]" + chr(10)
                + 'product = "runtime"' + chr(10)
                + 'version = "26.1231.0"' + chr(10)
                + "[[release.file]]" + chr(10)
                + 'name = "overtone-dxgi.dll"' + chr(10)
                + 'url = "https://example/new-dxgi.dll"' + chr(10)
                + "size = " + str(len(new_dxgi)) + chr(10)
                + 'sha256 = "' + hashlib.sha256(new_dxgi).hexdigest() + '"' + chr(10)
                + "[[release.file]]" + chr(10)
                + 'name = "overtone.settings.json"' + chr(10)
                + 'url = "https://example/settings.json"' + chr(10)
                + "size = " + str(len(settings)) + chr(10)
                + 'sha256 = "' + hashlib.sha256(settings).hexdigest() + '"' + chr(10)
            )
            appdata = base / "appdata"
            payload = appdata / "Overtone" / "payload"
            payload.mkdir(parents=True)
            (payload / "overtone-dxgi.dll").write_bytes(new_dxgi)
            kept = appdata / "com.timbre.app" / "releases" / "kept.toml"
            kept.parent.mkdir(parents=True)
            kept.write_text(("ef" * 64) + chr(10) + index, encoding="utf-8")
            launcher = OvertoneLauncher(
                AppConfig(overtone_native_backend=True),
                build_game_paths(root),
            )
            calls = []

            def fake_download(url, dest, **kwargs):
                calls.append(Path(dest).name)
                Path(dest).write_bytes(settings)
                return "fake"

            route = overtone_mode.update_network.NetworkRoute(
                route="direct", ok=True, direct_ok=True
            )
            with (
                mock.patch.dict(os.environ, {"APPDATA": str(appdata)}),
                mock.patch.object(
                    overtone_mode.update_network,
                    "choose_network_route",
                    return_value=route,
                ),
                mock.patch.object(
                    overtone_mode.update_network,
                    "download_file",
                    side_effect=fake_download,
                ),
            ):
                launcher.ensure_native_runtime_ready()
            self.assertEqual(calls, ["overtone.settings.json"])
            self.assertEqual(
                (payload / "overtone.settings.json").read_bytes(), settings
            )

    def test_changes_toml_newer_than_stale_game_dxgi_is_accepted(self) -> None:
        import hashlib

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = make_game(base)
            win64 = Path(root) / "Client" / "Binaries" / "Win64"
            old_dxgi = b"old-game-dxgi"
            (win64 / "dxgi.dll").write_bytes(old_dxgi)
            index = (
                "format = 1" + chr(10)
                + "[[release]]" + chr(10)
                + 'product = "runtime"' + chr(10)
                + 'version = "26.1224.0"' + chr(10)
                + "[[release.file]]" + chr(10)
                + 'name = "overtone-dxgi.dll"' + chr(10)
                + 'url = "https://example/old-dxgi.dll"' + chr(10)
                + "size = 13" + chr(10)
                + 'sha256 = "' + hashlib.sha256(old_dxgi).hexdigest() + '"' + chr(10)
                + "[[release]]" + chr(10)
                + 'product = "runtime"' + chr(10)
                + 'version = "26.1231.0"' + chr(10)
            )
            appdata = base / "appdata"
            payload = appdata / "Overtone" / "payload"
            payload.mkdir(parents=True)
            (payload / "changes.toml").write_text(
                'product = "runtime"' + chr(10) + 'version = "26.1231.0"' + chr(10),
                encoding="utf-8",
            )
            kept = appdata / "com.timbre.app" / "releases" / "kept.toml"
            kept.parent.mkdir(parents=True)
            kept.write_text(("ab" * 64) + chr(10) + index, encoding="utf-8")
            launcher = OvertoneLauncher(
                AppConfig(overtone_native_backend=True),
                build_game_paths(root),
            )
            with mock.patch.dict(os.environ, {"APPDATA": str(appdata)}):
                launcher.ensure_native_runtime_ready()


    def _runtime_repair_fixture(self, base: Path, *, with_game_copy: bool):
        import hashlib

        root = make_game(base)
        win64 = Path(root) / "Client" / "Binaries" / "Win64"
        runtime = b"MZ" + b" " * 64 + b"by overtone" + b"overtone.log"
        settings = b"new-settings"
        if with_game_copy:
            (win64 / "d3d12.dll").write_bytes(runtime)
        index = (
            "format = 1" + chr(10)
            + "[[release]]" + chr(10)
            + 'product = "runtime"' + chr(10)
            + 'version = "26.1231.0"' + chr(10)
            + "[[release.file]]" + chr(10)
            + 'name = "overtone-d3d12-runtime.dll"' + chr(10)
            + 'url = "https://example/runtime.dll"' + chr(10)
            + "size = " + str(len(runtime)) + chr(10)
            + 'sha256 = "' + hashlib.sha256(runtime).hexdigest() + '"' + chr(10)
            + "[[release.file]]" + chr(10)
            + 'name = "overtone.settings.json"' + chr(10)
            + 'url = "https://example/settings.json"' + chr(10)
            + "size = " + str(len(settings)) + chr(10)
            + 'sha256 = "' + hashlib.sha256(settings).hexdigest() + '"' + chr(10)
        )
        appdata = base / "appdata"
        payload = appdata / "Overtone" / "payload"
        payload.mkdir(parents=True)
        (payload / "overtone.settings.json").write_bytes(settings)
        (payload / "changes.toml").write_text(
            'product = "runtime"' + chr(10) + 'version = "26.1231.0"' + chr(10),
            encoding="utf-8",
        )
        kept = appdata / "com.timbre.app" / "releases" / "kept.toml"
        kept.parent.mkdir(parents=True)
        kept.write_text(("ab" * 64) + chr(10) + index, encoding="utf-8")
        launcher = OvertoneLauncher(
            AppConfig(overtone_native_backend=True),
            build_game_paths(root),
        )
        return launcher, payload, appdata, runtime

    def test_missing_runtime_dll_is_copied_from_game_copy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            launcher, payload, appdata, runtime = self._runtime_repair_fixture(
                Path(tmp), with_game_copy=True
            )
            with (
                mock.patch.dict(os.environ, {"APPDATA": str(appdata)}),
                mock.patch.object(
                    overtone_mode.update_network,
                    "download_file",
                ) as download,
            ):
                launcher.ensure_native_runtime_ready()
            self.assertFalse(download.called)
            self.assertEqual(
                (payload / "overtone-d3d12-runtime.dll").read_bytes(),
                runtime,
            )

    def test_missing_runtime_dll_is_downloaded_from_mirror(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            launcher, payload, appdata, runtime = self._runtime_repair_fixture(
                Path(tmp), with_game_copy=False
            )
            calls = []

            def fake_download(url, dest, **kwargs):
                calls.append(Path(dest).name)
                Path(dest).write_bytes(runtime)
                return "fake"

            route = overtone_mode.update_network.NetworkRoute(
                route="direct", ok=True, direct_ok=True
            )
            with (
                mock.patch.dict(os.environ, {"APPDATA": str(appdata)}),
                mock.patch.object(
                    overtone_mode.update_network,
                    "choose_network_route",
                    return_value=route,
                ),
                mock.patch.object(
                    overtone_mode.update_network,
                    "download_file",
                    side_effect=fake_download,
                ),
            ):
                launcher.ensure_native_runtime_ready()
            self.assertEqual(calls, ["overtone-d3d12-runtime.dll"])
            self.assertEqual(
                (payload / "overtone-d3d12-runtime.dll").read_bytes(),
                runtime,
            )


class FakeOvertoneLauncher:
    def __init__(self) -> None:
        self.deployed = False
        self.launched = False
        self.removed = False
        self.tier = ""

    def native_enabled(self) -> bool:
        return True

    def native_deploy(self, on_status=None):
        self.deployed = True
        return [{"id": "native", "label": "placed dxgi", "did": "Wrote"}]

    def launch(self, tier, extra_args="", on_status=None, **kwargs):
        self.launched = True
        self.tier = tier
        return {"mode": "overtone", "native": True, "tier": tier}

    def native_remove_runtime(self):
        self.removed = True
        return []


class NativeSwitchTests(unittest.TestCase):
    def _switcher(self, base: Path, current: str):
        config = AppConfig(mode=current, game_root=str(base), wwmi_dir=str(base))
        paths = AppPaths(base=base / "data")
        paths.ensure()
        store = mock.MagicMock()
        store.detect_mode.return_value = current
        store.all_switch_targets.return_value = []
        store.dx11_plan.return_value = ModePlan(mode="dx11", files=[])
        store.dx12_plan.return_value = ModePlan(mode="dx12", files=[])
        store.install_plan.return_value = None
        store.verify_plan.return_value = []
        backup = mock.MagicMock()
        backup.create.return_value = base / "backup"
        guard = mock.MagicMock()
        guard.stop.return_value = []
        dx11 = mock.MagicMock()
        dx11.launch.return_value = {"mode": "dx11"}
        dx12 = mock.MagicMock()
        dx12.launch.return_value = {"mode": "dx12"}
        overtone = FakeOvertoneLauncher()
        switcher = ModeSwitcher(
            config, paths, store, backup, guard, dx11, dx12,
            overtone_launcher=overtone, require_admin=False,
        )
        return switcher, config, store, backup, dx11, dx12, overtone

    def test_switch_to_overtone_uses_native_deploy_and_launch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            switcher, config, store, backup, dx11, dx12, ov = self._switcher(
                Path(tmp), "dx11"
            )
            with mock.patch(
                "wuwa_dx12_launcher.core.mode_switcher.is_admin", return_value=True
            ):
                result = switcher.switch("overtone", launch=True)
            self.assertTrue(ov.deployed)
            self.assertTrue(ov.launched)
            self.assertEqual(result["to"], "overtone")
            self.assertTrue(result["switched"])
            self.assertEqual(config.mode, "overtone")
            store.install_plan.assert_not_called()
            backup.create.assert_called_once()

    def test_switch_to_overtone_no_launch_only_deploys(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            switcher, config, store, backup, dx11, dx12, ov = self._switcher(
                Path(tmp), "dx11"
            )
            with mock.patch(
                "wuwa_dx12_launcher.core.mode_switcher.is_admin", return_value=True
            ):
                switcher.switch("overtone", launch=False)
            self.assertTrue(ov.deployed)
            self.assertFalse(ov.launched)

    def test_switch_away_from_overtone_removes_native_runtime(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            switcher, config, store, backup, dx11, dx12, ov = self._switcher(
                Path(tmp), "overtone"
            )
            with mock.patch(
                "wuwa_dx12_launcher.core.mode_switcher.is_admin", return_value=True
            ):
                result = switcher.switch("dx12", launch=False)
            self.assertTrue(ov.removed)
            self.assertEqual(result["to"], "dx12")
            store.install_plan.assert_called_once()


if __name__ == "__main__":
    unittest.main()
