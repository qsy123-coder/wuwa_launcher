from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path

from wuwa_dx12_launcher.core import coexist


def make_tree(base: Path) -> Path:
    wwmi = base / "XXMI" / "WWMI"
    wwmi.mkdir(parents=True)
    (wwmi / "d3dx.ini").write_text(
        "[Logging]\r\nlog_level=info\r\n\r\n[Include]\r\ndll_initialization_delay = 500\r\n",
        encoding="utf-8",
    )
    (base / "XXMI" / "XXMI Launcher Config.json").write_text(
        json.dumps(
            {"Importers": {"WWMI": {"Importer": {"xxmi_dll_init_delay": 500}}}},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return wwmi


class CoexistTests(unittest.TestCase):
    def test_lowers_both_delays(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wwmi = make_tree(Path(tmp))
            report = coexist.apply_low_latency_hooks(wwmi)
            self.assertEqual(len(report.changed), 2)
            text = (wwmi / "d3dx.ini").read_text(encoding="utf-8")
            self.assertIn("dll_initialization_delay = 150", text)
            config = json.loads(
                (wwmi.parent / "XXMI Launcher Config.json").read_text(encoding="utf-8")
            )
            self.assertEqual(config["Importers"]["WWMI"]["Importer"]["xxmi_dll_init_delay"], 150)

    def test_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wwmi = make_tree(Path(tmp))
            coexist.apply_low_latency_hooks(wwmi)
            report = coexist.apply_low_latency_hooks(wwmi)
            self.assertEqual(report.changed, [])

    def test_backup_and_restore(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wwmi = make_tree(Path(tmp))
            original = (wwmi / "d3dx.ini").read_bytes()
            coexist.apply_low_latency_hooks(wwmi)
            backup = wwmi / ("d3dx.ini" + coexist.BACKUP_SUFFIX)
            self.assertTrue(backup.is_file())
            coexist.restore(wwmi)
            self.assertEqual((wwmi / "d3dx.ini").read_bytes(), original)
            self.assertFalse(backup.exists())

    def test_missing_files_are_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            report = coexist.apply_low_latency_hooks(Path(tmp) / "nope")
            self.assertEqual(report.changed, [])

    def test_guard_rewrites_after_xxmi_regeneration(self) -> None:
        """XXMI puts its template values back ~1 s after launch; the guard
        has to win that rewrite, otherwise coexist never takes effect."""
        with tempfile.TemporaryDirectory() as tmp:
            wwmi = make_tree(Path(tmp))
            ini = wwmi / "d3dx.ini"
            ini.write_text(
                "[System]\r\ndll_initialization_delay = 500\r\n\r\n"
                "[Logging]\r\nlog_level = disabled\r\n",
                encoding="utf-8",
            )
            guard = coexist.start_delay_guard(
                wwmi, delay_ms=150, ttl=5.0, interval=0.02
            )
            try:
                deadline = time.time() + 2.0
                text = ""
                while time.time() < deadline:
                    text = ini.read_text(encoding="utf-8")
                    if (
                        "dll_initialization_delay = 150" in text
                        and "log_level = info" in text
                    ):
                        break
                    time.sleep(0.02)
            finally:
                guard.stop()
            self.assertIn("dll_initialization_delay = 150", text)
            self.assertIn("log_level = info", text)


if __name__ == "__main__":
    unittest.main()
