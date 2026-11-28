from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from wuwa_dx12_launcher.core import migoto_log


def write_ini(base: Path, value: str) -> Path:
    path = base / "d3dx.ini"
    path.write_text(
        "[Logging]\r\nlog_level = %s\r\nunbuffered = 0\r\n\r\n[System]\r\nscreen_width = 2560\r\n"
        % value,
        encoding="utf-8",
    )
    return path


class MigotoLogTests(unittest.TestCase):
    def test_reads_level(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = write_ini(Path(tmp), "disabled")
            self.assertEqual(migoto_log.logging_level(path), "disabled")
            self.assertFalse(migoto_log.logging_enabled(path))

    def test_enables_logging_and_keeps_backup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = write_ini(Path(tmp), "disabled")
            note = migoto_log.ensure_logging(path)
            self.assertIn("info", note)
            self.assertEqual(migoto_log.logging_level(path), "info")
            self.assertEqual(
                migoto_log._logging_value(path, "unbuffered"), "1"
            )
            backup = path.with_name(path.name + migoto_log.BACKUP_SUFFIX)
            self.assertTrue(backup.is_file())
            self.assertIn("disabled", backup.read_text(encoding="utf-8"))

    def test_enables_unbuffered_even_when_level_is_info(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = write_ini(Path(tmp), "info")
            note = migoto_log.ensure_logging(path)
            self.assertIn("unbuffered", note)
            self.assertEqual(
                migoto_log._logging_value(path, "unbuffered"), "1"
            )

    def test_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = write_ini(Path(tmp), "disabled")
            migoto_log.ensure_logging(path)
            self.assertEqual(migoto_log.ensure_logging(path), "")

    def test_missing_file_is_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(migoto_log.logging_level(Path(tmp) / "nope.ini"), "")
            self.assertEqual(migoto_log.ensure_logging(Path(tmp) / "nope.ini"), "")


if __name__ == "__main__":
    unittest.main()
