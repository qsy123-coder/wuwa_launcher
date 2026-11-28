from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from wuwa_dx12_launcher.core.backup import BackupService
from wuwa_dx12_launcher.core.conflict import find_conflict_files, move_conflicts
from wuwa_dx12_launcher.core.paths import build_game_paths


class ConflictTests(unittest.TestCase):
    def test_move_and_restore(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            root = base / "Wuthering Waves Game"
            win64 = root / "Client" / "Binaries" / "Win64"
            win64.mkdir(parents=True)
            (win64 / "dxgi.dll").write_bytes(b"proxy-dxgi")
            (win64 / "d3d12.dll").write_bytes(b"proxy-d3d12")

            game = build_game_paths(root)
            backup = BackupService(base / "backups", keep=3)
            self.assertEqual(len(find_conflict_files(game)), 2)

            result = move_conflicts(game, backup)
            self.assertEqual(len(result.moved), 2)
            self.assertFalse((win64 / "dxgi.dll").exists())
            self.assertFalse((win64 / "d3d12.dll").exists())
            self.assertIsNotNone(result.backup_dir)

            backup.restore(result.backup_dir)
            self.assertEqual((win64 / "dxgi.dll").read_bytes(), b"proxy-dxgi")
            self.assertEqual((win64 / "d3d12.dll").read_bytes(), b"proxy-d3d12")

    def test_reshade_dxgi_is_not_moved(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            root = base / "Wuthering Waves Game"
            win64 = root / "Client" / "Binaries" / "Win64"
            win64.mkdir(parents=True)
            (win64 / "dxgi.dll").write_bytes(b"reshade")
            (win64 / "d3d12.dll").write_bytes(b"other")

            game = build_game_paths(root)
            with patch(
                "wuwa_dx12_launcher.core.conflict.get_file_version_info",
                return_value={"ProductName": "ReShade", "FileVersion": "6.8.1"},
            ):
                self.assertEqual(find_conflict_files(game), [])
                result = move_conflicts(game, BackupService(base / "backups"))
            self.assertEqual(result.moved, [])
            self.assertTrue((win64 / "dxgi.dll").is_file())
            self.assertTrue((win64 / "d3d12.dll").is_file())


if __name__ == "__main__":
    unittest.main()
