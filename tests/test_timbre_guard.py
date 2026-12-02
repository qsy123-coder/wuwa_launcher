from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from wuwa_dx12_launcher.core import timbre_guard
from wuwa_dx12_launcher.core.overtone_bridge import bridge_command

TIMBRE = (
    Path(__file__).resolve().parents[1]
    / ".build"
    / "payload"
    / "timbre"
    / "timbre.exe"
)


class ProfilePatchTests(unittest.TestCase):
    def test_finds_both_game_names_in_bundled_timbre(self) -> None:
        if not TIMBRE.is_file():
            self.skipTest("bundled timbre.exe not present")
        patches = timbre_guard.game_string_patches(TIMBRE)
        labels = {patch.label: patch for patch in patches}
        self.assertIn("start", labels)
        self.assertIn("client", labels)
        self.assertEqual(labels["start"].expected, b"Wuthering Waves.exe")
        self.assertEqual(
            labels["client"].expected,
            b"Client/Binaries/Win64/Client-Win64-Shipping.exe",
        )
        # Replacement keeps the byte length so the surrounding TOML stays put.
        for patch in patches:
            self.assertEqual(len(patch.replacement), len(patch.expected))

    def test_non_pe_returns_no_patches(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "fake.exe"
            path.write_bytes(b"MZ" + b"\0" * 128)
            self.assertEqual(timbre_guard.game_string_patches(path), [])


class GatePatchTests(unittest.TestCase):
    def test_bundled_timbre_carries_the_gate_call(self) -> None:
        if not TIMBRE.is_file():
            self.skipTest("bundled timbre.exe not present")
        self.assertTrue(timbre_guard._has_gate_call(TIMBRE))

    def test_fake_exe_has_no_gate_call(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "fake.exe"
            path.write_bytes(b"MZ" + b"\0" * 128)
            self.assertFalse(timbre_guard._has_gate_call(path))

    def test_gate_patch_is_a_three_byte_skip(self) -> None:
        self.assertEqual(len(timbre_guard._GATE_CALL_EXPECTED), 3)
        self.assertEqual(len(timbre_guard._GATE_CALL_PATCH), 3)
        # xor eax, eax ; nop
        self.assertEqual(timbre_guard._GATE_CALL_PATCH, b"\x31\xc0\x90")


class EnvironmentBlockTests(unittest.TestCase):
    def test_block_is_utf16_double_null_terminated(self) -> None:
        buffer = timbre_guard._environment_block({"A": "1", "B": "2"})
        text = bytes(buffer).decode("utf-16-le")
        self.assertTrue(text.endswith("\0\0"))
        self.assertIn("A=1", text)
        self.assertIn("B=2", text)


class CommandTests(unittest.TestCase):
    def test_bridge_command_carries_every_option(self) -> None:
        command = bridge_command(
            Path(r"F:\Mods"),
            1234,
            r"F:\Game",
            Path(r"C:\state.json"),
            Path(r"C:\cache"),
            Path(r"C:\payload\timbre"),
            400,
            180.0,
            12.0,
        )
        self.assertIn("--overtone-bridge", command)
        self.assertIn("--bridge-library", command)
        self.assertIn(r"F:\Mods", command)
        self.assertIn("1234", command)
        self.assertIn("--bridge-timbre", command)


class RunnerFailureTests(unittest.TestCase):
    def test_missing_profile_reports_without_launching(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp) / "timbre.exe"
            fake.write_bytes(b"MZ" + b"\0" * 128)
            runner = timbre_guard.TimbreGuardRunner(fake)
            ok, text = runner.run(Path(tmp), {"LOCALAPPDATA": tmp}, 1.0)
            self.assertFalse(ok)
            self.assertIn("timbre_profile_missing", runner.last.reason)


if __name__ == "__main__":
    unittest.main()
