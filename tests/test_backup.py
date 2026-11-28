from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from wuwa_dx12_launcher.core.backup import BackupService


class BackupTests(unittest.TestCase):
    def test_create_and_restore_file(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            source = base / "Engine.ini"
            source.write_text("original", encoding="utf-8")
            service = BackupService(base / "backups", keep=3)
            backup = service.create([source], tag="test")
            self.assertIsNotNone(backup)
            source.write_text("modified", encoding="utf-8")
            restored = service.restore(backup)
            self.assertIn(str(source), restored)
            self.assertEqual(source.read_text(encoding="utf-8"), "original")

    def test_directory_backup_ignores_cache(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            runtime = base / "wwmi_dx12"
            (runtime / "cache").mkdir(parents=True)
            (runtime / "cache" / "big.bin").write_bytes(b"x" * 16)
            (runtime / "IbVbHash.cso").write_bytes(b"cso")
            service = BackupService(base / "backups", keep=3)
            backup = service.create([runtime], tag="dir")
            self.assertIsNotNone(backup)
            copied = next(path for path in backup.iterdir() if path.is_dir())
            self.assertTrue((copied / "IbVbHash.cso").is_file())
            self.assertFalse((copied / "cache").exists())

    def test_prune_keeps_limit(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            source = base / "a.ini"
            source.write_text("x", encoding="utf-8")
            service = BackupService(base / "backups", keep=2)
            for _ in range(4):
                service.create([source], tag="x")
            self.assertLessEqual(len(service.list()), 2)


if __name__ == "__main__":
    unittest.main()
