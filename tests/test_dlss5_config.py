from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from wuwa_dx12_launcher.core.dlss5_config import (
    SEED,
    clamp_performance,
    needs_seed,
    seed_dlss5_config,
)


class Dlss5ConfigTests(unittest.TestCase):
    def test_old_v10_section_is_replaced(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            ini = Path(temp) / "ReShade.ini"
            ini.write_text(
                "[GENERAL]\n"
                "EffectSearchPaths=.\\reshade-shaders\\Shaders\\**\n"
                "\n"
                "[RenoDX.DLSS5]\n"
                "ConfigVersion=10\n"
                "NRModelStyleGain=1\n"
                "NRPasses=3\n"
                "\n"
                "[SCREENSHOT]\n"
                "SavePath=.\\\n",
                encoding="utf-8",
            )
            self.assertTrue(needs_seed(ini))
            self.assertTrue(seed_dlss5_config(ini))
            text = ini.read_text(encoding="utf-8")
            self.assertNotIn("NRModel", text)
            self.assertNotIn("ConfigVersion=10", text)
            for key, value in SEED:
                self.assertIn(f"{key}={value}", text)
            self.assertIn("[GENERAL]", text)
            self.assertIn("[SCREENSHOT]", text)
            self.assertIn("EffectSearchPaths", text)
            self.assertFalse(needs_seed(ini))
            self.assertFalse(seed_dlss5_config(ini))

    def test_compatible_section_is_kept(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            ini = Path(temp) / "ReShade.ini"
            original = (
                "[RenoDX.DLSS5]\n"
                "ConfigVersion=8\n"
                "NeuralUplift=1\n"
                "NRPasses=2\n"
                "NRLookBrighten=1.3\n"
            )
            ini.write_text(original, encoding="utf-8")
            self.assertFalse(needs_seed(ini))
            self.assertFalse(seed_dlss5_config(ini))
            self.assertEqual(ini.read_text(encoding="utf-8"), original)

    def test_force_rewrites(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            ini = Path(temp) / "ReShade.ini"
            ini.write_text(
                "[RenoDX.DLSS5]\nConfigVersion=8\nNRLookBrighten=1.3\n",
                encoding="utf-8",
            )
            self.assertFalse(needs_seed(ini))
            self.assertTrue(seed_dlss5_config(ini, force=True))
            text = ini.read_text(encoding="utf-8")
            self.assertNotIn("NRLookBrighten", text)
            for key, value in SEED:
                self.assertIn(f"{key}={value}", text)

    def test_clamp_performance_lowers_watchdog_values(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            ini = Path(temp) / "ReShade.ini"
            ini.write_text(
                "[GENERAL]\nPerformanceMode=0\n"
                "[RenoDX.DLSS5]\nConfigVersion=8\nNRPasses=3\n"
                "NRResolutionScale=1\nNRLookStabilize=2\nNRLookBrighten=1.3\n",
                encoding="utf-8",
            )
            changes = clamp_performance(ini)
            self.assertEqual(len(changes), 3)
            text = ini.read_text(encoding="utf-8")
            self.assertIn("NRPasses=1", text)
            self.assertIn("NRResolutionScale=0.6", text)
            self.assertIn("NRLookStabilize=0", text)
            self.assertIn("NRLookBrighten=1.3", text)
            self.assertIn("[GENERAL]", text)
            self.assertEqual(clamp_performance(ini), [])

    def test_clamp_performance_adds_missing_keys(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            ini = Path(temp) / "ReShade.ini"
            ini.write_text("[RenoDX.DLSS5]\nConfigVersion=8\n", encoding="utf-8")
            changes = clamp_performance(ini)
            self.assertEqual(len(changes), 3)
            text = ini.read_text(encoding="utf-8")
            self.assertIn("NRPasses=1", text)
            self.assertIn("NRResolutionScale=0.6", text)
            self.assertIn("NRLookStabilize=0", text)

    def test_clamp_performance_appends_when_file_has_no_final_newline(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            ini = Path(temp) / "ReShade.ini"
            ini.write_bytes(
                b"[RenoDX.DLSS5]\nConfigVersion=8\n"
                b"NRPasses=1\nNRResolutionScale=0.6"
            )
            changes = clamp_performance(ini)
            self.assertEqual(len(changes), 1)
            lines = ini.read_text(encoding="utf-8").splitlines()
            self.assertEqual(lines[-1], "NRLookStabilize=0")
            self.assertIn("NRResolutionScale=0.6", lines)

    def test_clamp_performance_keeps_look_mode(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            ini = Path(temp) / "ReShade.ini"
            ini.write_text(
                "[RenoDX.DLSS5]\nConfigVersion=8\nNRLookMode=1\n"
                "NRLookStabilize=0\nNRPasses=1\nNRResolutionScale=0.6\n",
                encoding="utf-8",
            )
            self.assertEqual(clamp_performance(ini), [])
            text = ini.read_text(encoding="utf-8")
            self.assertIn("NRLookMode=1", text)

    def test_clamp_performance_noop_without_section(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            ini = Path(temp) / "ReShade.ini"
            ini.write_text("[GENERAL]\nPerformanceMode=0\n", encoding="utf-8")
            self.assertEqual(clamp_performance(ini), [])

    def test_missing_section_is_added(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            ini = Path(temp) / "ReShade.ini"
            ini.write_text("[GENERAL]\nPerformanceMode=0\n", encoding="utf-8")
            self.assertTrue(seed_dlss5_config(ini))
            text = ini.read_text(encoding="utf-8")
            self.assertIn("[GENERAL]", text)
            self.assertIn("[RenoDX.DLSS5]", text)


if __name__ == "__main__":
    unittest.main()
