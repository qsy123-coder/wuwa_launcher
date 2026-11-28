from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from wuwa_dx12_launcher.core.backup import BackupService
from wuwa_dx12_launcher.core.config import AppConfig, AppPaths
from wuwa_dx12_launcher.core.deployer import Deployer
from wuwa_dx12_launcher.core.errors import AppError
from wuwa_dx12_launcher.core.launcher import LaunchService, build_dx12_args, split_extra_args
from wuwa_dx12_launcher.core.paths import build_game_paths
from wuwa_dx12_launcher.core.win32 import is_readonly


class OpenFolderTests(unittest.TestCase):
    def test_open_folder_selects_file_in_explorer(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            archive = Path(temp) / "WuWaDiagnostics.zip"
            archive.write_bytes(b"zip")
            with patch(
                "wuwa_dx12_launcher.core.launcher.subprocess.Popen"
            ) as popen:
                LaunchService.open_folder(archive)
            popen.assert_called_once()
            command = popen.call_args[0][0]
            self.assertEqual(command[0], "explorer")
            self.assertIn(str(archive), command[1])


class ArgBuilderTests(unittest.TestCase):
    def test_build_dx12_args_filters_conflicting_flags(self) -> None:
        args = build_dx12_args("hd", "-dx11 -dx12 -d3d12 -krqlv=uhd -SkipSplash")
        self.assertEqual(args, ["-krqlv=hd", "-dx12", "-SkipSplash"])

    def test_build_dx12_args_rejects_unknown_tier(self) -> None:
        with self.assertRaises(AppError):
            build_dx12_args("4k")

    def test_split_extra_args_keeps_quoted_value(self) -> None:
        self.assertEqual(
            split_extra_args('"C:\\Program Files\\x" -SkipSplash'),
            ["C:\\Program Files\\x", "-SkipSplash"],
        )

    def test_launch_dx12_uses_runas_and_waits_for_shipping(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            root = base / "Wuthering Waves Game"
            (root / "Client" / "Binaries" / "Win64").mkdir(parents=True)
            (root / "Client" / "Saved" / "Config" / "WindowsNoEditor").mkdir(parents=True)
            (root / "Client" / "Config").mkdir(parents=True)
            (root / "Engine").mkdir()
            (root / "Wuthering Waves.exe").write_bytes(b"MZ")

            paths = AppPaths(base=base / "launcher")
            paths.ensure()
            config = AppConfig()
            deployer = Deployer(config, paths, BackupService(paths.backups))
            service = LaunchService(config, deployer)
            game = build_game_paths(root)

            with patch(
                "wuwa_dx12_launcher.core.launcher.shell_execute_runas",
                return_value=42,
            ), patch.object(
                LaunchService, "is_game_running", return_value=(False, "")
            ), patch.object(
                LaunchService,
                "_process_names",
                return_value={"client-win64-shipping.exe": "client-win64-shipping.exe"},
            ):
                result = service.launch_dx12(game, "hd")
            self.assertEqual(result["arguments"][1:], ["-krqlv=hd", "-dx12"])
            self.assertTrue(is_readonly(game.engine_ini))
            deployer.clear_engine_readonly(game)


if __name__ == "__main__":
    unittest.main()
