from __future__ import annotations

import tempfile
import unittest
import zipfile
from pathlib import Path

from wuwa_dx12_launcher.core.backup import BackupService
from wuwa_dx12_launcher.core.config import AppConfig, AppPaths
from wuwa_dx12_launcher.core.deployer import Deployer, safe_extract
from wuwa_dx12_launcher.core.errors import AppError
from wuwa_dx12_launcher.core.ini_manager import IniManager
from wuwa_dx12_launcher.core.paths import build_game_paths
from wuwa_dx12_launcher.core.win32 import is_readonly


def make_game(root: Path) -> None:
    (root / "Client" / "Binaries" / "Win64").mkdir(parents=True, exist_ok=True)
    (root / "Engine").mkdir(parents=True, exist_ok=True)
    (root / "Wuthering Waves.exe").write_bytes(b"MZ")


class SafeExtractTests(unittest.TestCase):
    def test_extract_only_whitelisted_files(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            archive = base / "addon.zip"
            with zipfile.ZipFile(archive, "w") as bundle:
                bundle.writestr("wwmi_dx12.addon64", b"addon")
                bundle.writestr("wwmi_dx12/IbVbHash.cso", b"cso")
                bundle.writestr("evil.txt", b"evil")
            extracted = safe_extract(archive, base / "out")
            self.assertIn("wwmi_dx12.addon64", extracted)
            self.assertIn("wwmi_dx12/IbVbHash.cso", extracted)
            self.assertNotIn("evil.txt", extracted)
            self.assertTrue((base / "out" / "wwmi_dx12.addon64").is_file())
            self.assertFalse((base / "out" / "evil.txt").exists())

    def test_reject_path_traversal(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            archive = base / "bad.zip"
            with zipfile.ZipFile(archive, "w") as bundle:
                bundle.writestr("../escape.txt", b"bad")
            with self.assertRaises(AppError):
                safe_extract(archive, base / "out")


class DeployerTests(unittest.TestCase):
    def test_write_engine_cvars_and_clear_readonly(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            root = base / "Wuthering Waves Game"
            make_game(root)
            (root / "Client" / "Saved" / "Config" / "WindowsNoEditor").mkdir(
                parents=True, exist_ok=True
            )
            (root / "Client" / "Config").mkdir(parents=True, exist_ok=True)
            paths = AppPaths(base=base / "launcher")
            paths.ensure()
            deployer = Deployer(AppConfig(), paths, BackupService(paths.backups))
            game = build_game_paths(root)

            deployer.write_engine_cvars(game)
            self.assertEqual(
                IniManager.read_value(
                    game.engine_ini, "SystemSettings", "r.TextureStreaming"
                ),
                "1",
            )
            self.assertEqual(
                IniManager.read_value(
                    game.user_engine_ini,
                    "ConsoleVariables",
                    "r.Kuro.SkeletalMesh.DistanceLODBaseFOV",
                ),
                "165",
            )
            self.assertTrue(is_readonly(game.engine_ini))
            deployer.clear_engine_readonly(game)
            self.assertFalse(is_readonly(game.engine_ini))


if __name__ == "__main__":
    unittest.main()
