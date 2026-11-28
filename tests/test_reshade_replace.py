from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from wuwa_dx12_launcher.core.backup import BackupService
from wuwa_dx12_launcher.core.paths import build_game_paths
from wuwa_dx12_launcher.core.reshade_replace import (
    replace_reshade_proxy,
    validate_reshade_dll,
)


class ReshadeReplaceTests(unittest.TestCase):
    def test_validate(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            dll = Path(temp) / "dxgi.dll"
            dll.write_bytes(b"dll")
            with patch(
                "wuwa_dx12_launcher.core.reshade_replace.get_file_version_info",
                return_value={"ProductName": "ReShade", "FileVersion": "6.8.1.0"},
            ):
                ok, detail = validate_reshade_dll(dll)
            self.assertTrue(ok)
            self.assertIn("6.8.1", detail)

            with patch(
                "wuwa_dx12_launcher.core.reshade_replace.get_file_version_info",
                return_value={"ProductName": "Other", "FileVersion": "1.0"},
            ):
                ok, _ = validate_reshade_dll(dll)
            self.assertFalse(ok)

            with patch(
                "wuwa_dx12_launcher.core.reshade_replace.get_file_version_info",
                return_value={"ProductName": "ReShade", "FileVersion": "6.7.0"},
            ):
                ok, _ = validate_reshade_dll(dll)
            self.assertFalse(ok)

    def test_replace_backs_up_and_copies(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            root = base / "Wuthering Waves Game"
            win64 = root / "Client" / "Binaries" / "Win64"
            win64.mkdir(parents=True)
            (win64 / "dxgi.dll").write_bytes(b"old")
            log = win64 / "ReShade.log"
            log.write_text("old log", encoding="utf-8")
            os.utime(log, (1000, 1000))
            source = base / "full.dll"
            source.write_bytes(b"new-full")
            os.utime(source, (1000, 1000))

            game = build_game_paths(root)
            backup = BackupService(base / "backups", keep=3)
            with patch(
                "wuwa_dx12_launcher.core.reshade_replace.get_file_version_info",
                return_value={"ProductName": "ReShade", "FileVersion": "6.8.0.3"},
            ):
                target = replace_reshade_proxy(game, source, backup)
            self.assertEqual(target.read_bytes(), b"new-full")
            self.assertGreater(target.stat().st_mtime, log.stat().st_mtime)
            backups = backup.list()
            self.assertTrue(backups)
            copied = backups[0].path / "Win64__dxgi.dll"
            self.assertEqual(copied.read_bytes(), b"old")


if __name__ == "__main__":
    unittest.main()
