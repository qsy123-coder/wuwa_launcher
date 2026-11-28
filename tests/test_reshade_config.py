from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from wuwa_dx12_launcher.core.reshade_config import sanitize_reshade_ini

SHIPPED = (
    "[ADDON]\r\n"
    "OverlayCollapsed=Generic Depth\r\n"
    "\r\n"
    "[GENERAL]\r\n"
    "EffectSearchPaths=F:\\XXMI\\WWMI\\reshade\\reshade-shaders\\Shaders\\**\r\n"
    "IntermediateCachePath=C:\\Users\\WINDOWS11\\AppData\\Local\\Temp\\ReShade\r\n"
    "NoDebugInfo=1\r\n"
    "PresetPath=F:\\BaiduNetdiskDownload\\pack\\3 best.ini\r\n"
    "StartupPresetPath=\r\n"
    "TextureSearchPaths=F:\\XXMI\\WWMI\\reshade\\reshade-shaders\\Textures\\**\r\n"
    "\r\n"
    "[SCREENSHOT]\r\n"
    "SavePath=.\\\r\n"
)


class ReshadeConfigTests(unittest.TestCase):
    def _write(self, temp: str, text: str = SHIPPED) -> Path:
        path = Path(temp) / "ReShade.ini"
        path.write_text(text, encoding="utf-8-sig", newline="")
        return path

    def test_force_relative_rewrites_every_absolute_value(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = self._write(temp)
            changes = sanitize_reshade_ini(path, force_relative=True)
            self.assertEqual(len(changes), 4)
            raw = path.read_bytes()
            text = raw.decode("utf-8-sig")
            self.assertIn(r"EffectSearchPaths=.\reshade-shaders\Shaders\**", text)
            self.assertIn(r"TextureSearchPaths=.\reshade-shaders\Textures\**", text)
            self.assertIn("IntermediateCachePath=\r\n", text)
            self.assertIn("PresetPath=\r\n", text)
            self.assertIn("NoDebugInfo=1", text)
            self.assertIn("OverlayCollapsed=Generic Depth", text)
            self.assertIn("SavePath=.\\", text)
            # CRLF and the BOM are preserved for ReShade.
            self.assertNotIn(b"\n", raw.replace(b"\r\n", b""))
            self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))
            # Idempotent.
            self.assertEqual(sanitize_reshade_ini(path, force_relative=True), [])

    def test_missing_absolute_replaced_existing_kept(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            shaders = Path(temp) / "my shaders"
            shaders.mkdir()
            path = Path(temp) / "ReShade.ini"
            path.write_text(
                "[GENERAL]\n"
                f"EffectSearchPaths={shaders}\\**,Z:\\does\\not\\exist\\Shaders\\**\n"
                "PresetPath=.\n",
                encoding="utf-8",
            )
            changes = sanitize_reshade_ini(path)
            self.assertEqual(len(changes), 1)
            text = path.read_text(encoding="utf-8")
            self.assertIn(f"EffectSearchPaths={shaders}\\**", text)
            self.assertNotIn("Z:\\does\\not\\exist", text)
            self.assertIn("PresetPath=.\n", text)

    def test_relative_values_are_not_touched(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "ReShade.ini"
            original = "[GENERAL]\nEffectSearchPaths=.\\reshade-shaders\\Shaders\\**\n"
            path.write_text(original, encoding="utf-8")
            self.assertEqual(sanitize_reshade_ini(path), [])
            self.assertEqual(path.read_text(encoding="utf-8"), original)

    def test_missing_file_is_a_noop(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            self.assertEqual(sanitize_reshade_ini(Path(temp) / "nope.ini"), [])

    def test_other_sections_are_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "ReShade.ini"
            original = "[OTHER]\nPresetPath=F:\\gone.ini\n"
            path.write_text(original, encoding="utf-8")
            self.assertEqual(sanitize_reshade_ini(path), [])
            self.assertEqual(path.read_text(encoding="utf-8"), original)


if __name__ == "__main__":
    unittest.main()
