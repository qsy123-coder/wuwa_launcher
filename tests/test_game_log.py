from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from wuwa_dx12_launcher.core.game_log import (
    client_log_path,
    decode_kuro_log,
    detect_tier_asset_crash,
    is_kuro_game_log,
    looks_obfuscated,
    read_kuro_log,
)


def obfuscate(plain: bytes) -> bytes:
    """The game's per-byte transform, written the other way round."""
    out = bytearray()
    for value in plain:
        out.append(value ^ (0xEF if value & 1 else 0xA5))
    return bytes(out)


ATLAS_LINE = (
    "[2026.12.08-21.40.28:335][461][GameThread]LogTemp: Error: "
    "[ULGUITexturePackerSpriteData] 未能正确找到AtlasTexture!, 请检查相关资产:"
    "/Game/Aki/UI/UIResources/Common/Atlas/SP_FrmBgA.SP_FrmBgA"
)
FATAL_LINE = (
    "[2026.12.08-21.40.32:957][461][GameThread]LogWindows: Error: Unhandled "
    "Exception: EXCEPTION_ACCESS_VIOLATION reading address 0x0000000000000178"
)
PREFAB_LINE = (
    "[2026.12.08-21.40.32:957][461][GameThread]LogWindows: Error: "
    "(wrapper managed-to-native) UnrealEngine.ULGUIBPLibrary:"
    "__LoadPrefabWithAsset_Internal (intptr,intptr,intptr)"
)


class DecodeTests(unittest.TestCase):
    def test_round_trip_ascii_and_chinese(self) -> None:
        plain = (
            "Log file open, [2026.12.08-21.39.55]\n"
            "热更完成\n未能正确找到AtlasTexture\n"
        ).encode("utf-8")
        self.assertEqual(decode_kuro_log(obfuscate(plain)), plain)

    def test_bom_is_recognised_as_obfuscated(self) -> None:
        plain = b"\xef\xbb\xbfLog file open, [2026.12.08-21.39.55]\n"
        data = obfuscate(plain)
        self.assertFalse(data.startswith(b"\xef\xbb\xbf"))
        self.assertTrue(looks_obfuscated(data))
        self.assertFalse(looks_obfuscated(plain))

    def test_plain_text_is_left_alone(self) -> None:
        plain = b"Log file open, [2026.12.08-21.39.55]\r\nnext\r\n"
        self.assertFalse(looks_obfuscated(plain))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "Client.log"
            path.write_bytes(plain)
            self.assertIn("Log file open", read_kuro_log(path))

    def test_reads_obfuscated_file(self) -> None:
        plain = (
            "﻿Log file open, [2026.12.08-21.39.55]\n热更完成\n"
        ).encode("utf-8")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "Client.log"
            path.write_bytes(obfuscate(plain))
            self.assertIn("热更完成", read_kuro_log(path))

    def test_empty_file(self) -> None:
        self.assertFalse(looks_obfuscated(b""))
        self.assertEqual(decode_kuro_log(b""), b"")


class CrashSignatureTests(unittest.TestCase):
    def test_detects_atlas_plus_access_violation(self) -> None:
        text = "\n".join([ATLAS_LINE, FATAL_LINE, PREFAB_LINE])
        crash = detect_tier_asset_crash(text)
        self.assertIsNotNone(crash)
        assert crash is not None
        self.assertIn("EXCEPTION_ACCESS_VIOLATION", crash.fatal)
        self.assertIn("SP_FrmBgA", crash.atlas)
        self.assertEqual(crash.when, "2026.12.08-21.40.32:957")
        self.assertIn("__LoadPrefabWithAsset_Internal", crash.prefab)

    def test_elapsed_comes_from_the_log_timestamps(self) -> None:
        text = "\n".join(
            [
                "﻿Log file open, [2026.12.08-21.39.55]",
                ATLAS_LINE,
                FATAL_LINE,
            ]
        )
        crash = detect_tier_asset_crash(text)
        self.assertIsNotNone(crash)
        assert crash is not None
        self.assertEqual(crash.started, "2026.12.08-21.39.55")
        self.assertAlmostEqual(crash.elapsed_s or 0.0, 37.957, places=3)

    def test_prefab_entry_alone_is_enough(self) -> None:
        text = "\n".join([FATAL_LINE, PREFAB_LINE])
        self.assertIsNotNone(detect_tier_asset_crash(text))

    def test_unrelated_fatal_is_ignored(self) -> None:
        self.assertIsNone(detect_tier_asset_crash(FATAL_LINE))
        self.assertIsNone(detect_tier_asset_crash(ATLAS_LINE))
        self.assertIsNone(
            detect_tier_asset_crash(
                "[2026.12.08-21.40.32:957][461]LogWindows: Error: "
                "EXCEPTION_ACCESS_VIOLATION reading address 0x0000000000000000"
            )
        )
        self.assertIsNone(detect_tier_asset_crash(""))


class PathTests(unittest.TestCase):
    def test_client_log_path(self) -> None:
        path = client_log_path(Path("D:/WuWa"))
        self.assertEqual(
            path, Path("D:/WuWa/Client/Saved/Logs/Client.log")
        )

    def test_names(self) -> None:
        self.assertTrue(is_kuro_game_log("Client.log"))
        self.assertTrue(is_kuro_game_log("Client-backup-null-2026.12.07-22.06.59.log"))
        self.assertFalse(is_kuro_game_log("d3d11_log.txt"))
        self.assertFalse(is_kuro_game_log("Client.log.bak"))


if __name__ == "__main__":
    unittest.main()
