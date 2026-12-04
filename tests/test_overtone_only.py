from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from wuwa_dx12_launcher.core import bootstrap as bootstrap_mod
from wuwa_dx12_launcher.core.config import AppConfig
from wuwa_dx12_launcher.core.errors import AppError
from wuwa_dx12_launcher.core.mode_assets import ModeAssetStore
from wuwa_dx12_launcher.core.paths import build_game_paths
from wuwa_dx12_launcher.core.portable_paths import PortablePaths


def make_game(base: Path) -> Path:
    root = base / "Wuthering Waves Game"
    win64 = root / "Client" / "Binaries" / "Win64"
    win64.mkdir(parents=True)
    (root / "Engine").mkdir()
    (root / "Client" / "Content").mkdir(parents=True)
    (root / "Wuthering Waves.exe").write_bytes(b"MZ")
    (win64 / "Client-Win64-Shipping.exe").write_bytes(b"MZ")
    return root


def make_slim(root: Path) -> PortablePaths:
    portable = PortablePaths.create(root)
    portable.ensure()
    (portable.payload / "overtone").mkdir(parents=True)
    (portable.payload / "overtone" / "overtone-dxgi.dll").write_bytes(b"dll")
    (portable.payload / "overtone-only.json").write_text("{}", encoding="utf-8")
    manifest = {
        "schema": 1,
        "version": "test-slim",
        "files": [
            {
                "path": "overtone/overtone-dxgi.dll",
                "sha256": "",
                "size": 3,
            }
        ],
    }
    (portable.payload / "manifest.json").write_text(
        json.dumps(manifest), encoding="utf-8"
    )
    return portable


class PortableMarkerTests(unittest.TestCase):
    def test_marker_selects_the_slim_payload(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            portable = PortablePaths.create(Path(tmp))
            portable.ensure()
            self.assertFalse(portable.overtone_only)
            with self.assertRaises(AppError):
                portable.require_payload()
            (portable.payload / "overtone-only.json").write_text(
                "{}", encoding="utf-8"
            )
            self.assertTrue(portable.overtone_only)
            with self.assertRaises(AppError):
                portable.require_payload()  # no overtone dir yet
            (portable.payload / "overtone").mkdir()
            portable.require_payload()  # now it is a valid slim payload


class SlimBootstrapTests(unittest.TestCase):
    def test_bootstrap_skips_xxmi_and_points_at_the_library(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            portable = make_slim(base / "app")
            game = make_game(base)
            config = AppConfig()
            service = bootstrap_mod.BootstrapService(portable, config)
            with mock.patch.object(service, "detect_game", return_value=game):
                result = service.run()
            self.assertEqual(config.mode, "overtone")
            self.assertTrue(config.bootstrapped)
            self.assertEqual(Path(config.wwmi_dir), portable.xxmi / "WWMI")
            self.assertTrue((portable.xxmi / "WWMI" / "Mods").is_dir())
            self.assertFalse((portable.payload / "XXMI").exists())
            self.assertEqual(result.payload_version, "test-slim")


class SlimBackupTargetTests(unittest.TestCase):
    def test_backup_targets_do_not_touch_dx12_plans(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            game = build_game_paths(make_game(base))
            wwmi = base / "data" / "XXMI" / "WWMI"
            wwmi.mkdir(parents=True)
            store = ModeAssetStore(
                base / "data",
                game,
                wwmi,
                require_legacy_proxy=False,
                overtone_only=True,
            )
            targets = {path.name for path in store.all_switch_targets()}
            self.assertIn("dxgi.dll", targets)
            self.assertIn("d3d12.dll", targets)
            self.assertIn("dxcompiler.dll", targets)
            self.assertIn("overtone.settings.json", targets)
            # A DX12 plan would raise on the absent payload; reaching here is
            # the assertion.


if __name__ == "__main__":
    unittest.main()
