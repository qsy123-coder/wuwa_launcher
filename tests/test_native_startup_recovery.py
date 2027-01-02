import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from wuwa_dx12_launcher.core import overtone_mode as mode
from wuwa_dx12_launcher.core.config import AppConfig
from wuwa_dx12_launcher.core.paths import build_game_paths
from wuwa_dx12_launcher.core.timbre_client import (
    TimbreClient, TimbreCommandError, TimbreUnavailable,
)
from wuwa_dx12_launcher.core.timbre_service import TimbreService
from wuwa_dx12_launcher.gui import launch_page
from tests.test_game_path_sync import make_game
from tests.test_timbre_client import make_client


class NativeRecoveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.game = make_game(self.base)
        self.client = make_client(self.base)
        self.service = TimbreService(self.client)
        self.launcher = mode.OvertoneLauncher(
            AppConfig(overtone_native_backend=True),
            build_game_paths(self.game),
        )

    def test_missing_admin_argv_never_falls_back_to_phantom_python(self):
        standard = self.base / "WuWaLauncher-Standard.exe"
        with mock.patch.object(sys, "argv", [str(self.base / "WuWaLauncher.exe")]):
            with self.assertRaises(TimbreUnavailable):
                TimbreClient._host_command_prefix()
            standard.touch()
            self.assertEqual(TimbreClient._host_command_prefix(), [str(standard.resolve())])

    @unittest.skipUnless(os.name == "nt", "Windows packaged executable")
    def test_compiled_image_wins_over_argv(self):
        import ctypes
        from wuwa_dx12_launcher.core import timbre_client

        def image(_, buffer, size):
            buffer.value = str(self.base / "启动器.exe")
            return len(buffer.value)

        standard = self.base / "WuWaLauncher-Standard.exe"
        standard.touch()
        with (
            mock.patch.object(timbre_client, "__compiled__", True, create=True),
            mock.patch.object(ctypes.windll.kernel32, "GetModuleFileNameW", image),
        ):
            self.assertEqual(TimbreClient._host_command_prefix(), [str(standard.resolve())])

    def test_only_missing_library_replaced(self):
        root = self.base / "new"
        root.mkdir()
        config = self.client.game_config_path
        config.parent.mkdir(parents=True, exist_ok=True)
        config.write_text(json.dumps({"mods_root": str(self.base / "missing"), "keep": 1}))
        self.assertTrue(self.client.ensure_game_provision(root))
        self.assertFalse(self.client.ensure_game_provision(self.base))
        self.assertEqual(self.service.game_config()["mods_root"], str(root))
        self.assertEqual(self.service.game_config()["keep"], 1)

    def test_provision_recovers_moved_wwmi_then_honors_user_switch(self):
        wwmi = self.base / "便携包" / "WWMI"
        wwmi.mkdir(parents=True)
        self.launcher.config.wwmi_dir = str(wwmi)
        self.client.set_game_library(self.base / "old" / "Mods")
        with (
            mock.patch.dict(os.environ, {"APPDATA": str(self.base / "roaming")}),
            mock.patch.object(self.launcher, "native_service", return_value=self.service),
            mock.patch.object(self.launcher, "_check_native_build"),
            mock.patch("wuwa_dx12_launcher.core.overtone_import.jasm_mods_dir", return_value=None),
            mock.patch.object(self.client, "stand_down") as restart,
        ):
            self.launcher.native_provision()
            self.assertTrue((wwmi / "Mods").is_dir())
            self.assertEqual(self.service.game_config()["mods_root"], str(wwmi / "Mods"))
            self.assertEqual(self.service.game_config()["game_folder"], str(self.game))
            restart.assert_called()
            custom = self.base / "Custom"
            mode.set_overtone_library(custom, self.game, self.service)
            self.launcher.native_provision()
            self.assertEqual(self.service.game_config()["mods_root"], str(custom))

    def test_invalid_choice_rejected_before_writes(self):
        for root in (self.game, self.base, self.game / "WWMI" / "Mods"):
            with self.assertRaises(mode.AppError) as caught:
                mode.set_overtone_library(root, self.game)
            self.assertTrue(caught.exception.context["choose_library"])
            self.assertFalse((root / "overtone.profile.toml").exists())

    def test_connection_reset_retries_only_once(self):
        client = mock.Mock()
        client.invoke.side_effect = TimbreUnavailable("WinError 10053")
        with self.assertRaises(TimbreUnavailable):
            TimbreService(client).rescan()
        self.assertEqual(client.invoke.call_count, 2)
        client.stand_down.assert_called_once()

    @unittest.skipUnless(os.name == "nt", "Windows read-only attribute")
    def test_readonly_index_preserves_contents(self):
        index = self.client.game_config_path.with_name("index.sqlite")
        index.parent.mkdir(parents=True, exist_ok=True)
        index.write_bytes(b"test index")
        index.chmod(0o444)
        error = TimbreCommandError("rescan", "Failed", "attempt to write a readonly database")
        with mock.patch.object(self.client, "invoke", side_effect=[error, {"ok": 1}]):
            self.assertEqual(self.service.rescan(), {"ok": 1})
        self.assertEqual(index.read_bytes(), b"test index")
        self.assertTrue(os.access(index, os.W_OK))

    def test_obsolete_release_url_offers_update(self):
        error = TimbreCommandError("deploy_runtime", "Failed", "The list of releases failed: 404")
        with (
            mock.patch.object(self.launcher, "native_provision"),
            mock.patch.object(self.launcher, "native_service"),
            mock.patch.object(self.launcher, "_prepare_native_library"),
            mock.patch.object(self.launcher, "ensure_native_runtime_ready"),
            mock.patch.object(self.launcher, "_call_native_deploy", side_effect=error),
            self.assertRaises(mode.AppError) as caught,
        ):
            self.launcher.native_deploy()
        self.assertTrue(caught.exception.context["runtime_update_required"])

    def test_confirmed_update_retries_once_and_respects_mode_change(self):
        for selected in ("overtone", "dx11"):
            page = mock.Mock(mode_cards={}, _busy=False, _retried_update=False)
            page.mode_var.get.return_value = selected
            page._start_update.return_value = True
            exc = mode.AppError("E030", "版本过旧", context={"runtime_update_required": True})
            with mock.patch.object(launch_page, "ask_confirm", return_value=True) as ask:
                launch_page.LaunchPage._dx_fallback_done(page, exc, "DX12 Overtone")
                launch_page.LaunchPage._update_done(page, {})
                launch_page.LaunchPage._dx_fallback_done(page, exc, "DX12 Overtone")
                ask.assert_called_once()
            self.assertEqual(page.start.call_count, int(selected == "overtone"))
