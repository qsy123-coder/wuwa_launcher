from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from wuwa_dx12_launcher.core.ini_manager import IniDocument, IniManager


class IniManagerTests(unittest.TestCase):
    def test_upsert_utf8_bom_preserves_unknown_keys_and_comments(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "Engine.ini"
            path.write_bytes(
                "\ufeff[Other]\nKey=1\n\n[SystemSettings]\n; keep me\n"
                "r.TextureStreaming=0\nUnknown=keep\n".encode("utf-8")
            )
            IniManager.upsert_file(
                path,
                "SystemSettings",
                {"r.TextureStreaming": "1", "r.Streaming.Boost": "30"},
            )
            text = path.read_text(encoding="utf-8-sig")
            self.assertIn("r.TextureStreaming=1", text)
            self.assertIn("r.Streaming.Boost=30", text)
            self.assertIn("Unknown=keep", text)
            self.assertIn("; keep me", text)
            self.assertTrue(path.read_bytes().startswith(b"\xef\xbb\xbf"))

    def test_upsert_utf16_bom(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "wwmi_dx12.ini"
            path.write_bytes(
                b"\xff\xfe" + "[wwmi-dx12]\nwwmi_dir =\ndebug = 0\n".encode("utf-16-le")
            )
            IniManager.upsert_file(
                path, "wwmi-dx12", {"wwmi_dir": r"D:\WWMI", "debug": "1"}
            )
            raw = path.read_bytes()
            self.assertTrue(raw.startswith(b"\xff\xfe"))
            text = raw.decode("utf-16-le")
            self.assertIn(r"wwmi_dir=D:\WWMI", text)
            self.assertIn("debug=1", text)

    def test_missing_section_is_appended(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "UserEngine.ini"
            path.write_text("[ConsoleVariables]\nOld=1\n", encoding="utf-8")
            IniManager.upsert_file(path, "SystemSettings", {"r.TextureStreaming": "1"})
            text = path.read_text(encoding="utf-8")
            self.assertIn("[SystemSettings]", text)
            self.assertIn("r.TextureStreaming=1", text)

    def test_case_insensitive_section_and_key(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "test.ini"
            path.write_text("[systemsettings]\nR.TEXTURESTREAMING=0\n", encoding="utf-8")
            IniManager.upsert_file(path, "SystemSettings", {"r.TextureStreaming": "1"})
            document = IniDocument.load(path)
            self.assertEqual(document.get("SYSTEMSETTINGS", "R.texturestreaming"), "1")
            self.assertEqual(
                path.read_text(encoding="utf-8").lower().count("r.texturestreaming"), 1
            )


if __name__ == "__main__":
    unittest.main()
