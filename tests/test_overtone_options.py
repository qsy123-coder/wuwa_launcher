from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from wuwa_dx12_launcher.core import overtone_options as options
from wuwa_dx12_launcher.core.errors import AppError
from wuwa_dx12_launcher.core.overtone_mods import OvertoneModLibrary
from wuwa_dx12_launcher.core.overtone_options import (
    KeyChord,
    active_mod_options,
    option_label,
    parse_key,
    parse_options,
)

PROFILE = """version = 2
serial  = 3

[drawn]
selected = [
  { id = "moda", was = "character/lily/Alpha" },
]
"""

MOD_TOML = """format = 43
id     = "moda"
name   = "Alpha"
object = "lily"

[part.0]
diffuse = "Textures/1.dds"

[option.belt]
key     = "["
on.show = ["Part 3.006"]

[option.hair]
choices = [0, 1]
key     = "'"
0.show  = ["Part 0.001"]
1.show  = ["Part 0"]

[option.Toggle3]
default = "off"
key     = "Left"
on.show = ["Part 5"]

[option.ice_draw]
choices = [0, 1]
kind    = "detected"

[look.JasmMenuToggle_abc]
key = "F7"
"""


def make_library(base: Path) -> tuple[OvertoneModLibrary, Path]:
    root = base / "Mods"
    root.mkdir()
    (root / "overtone.profile.toml").write_text(PROFILE, encoding="utf-8")
    mod = root / "character" / "lily" / "Alpha"
    mod.mkdir(parents=True)
    (mod / ".JASM_ModConfig.json").write_text("{}", encoding="utf-8")
    (mod / "overtone.mod.toml").write_text(MOD_TOML, encoding="utf-8")
    return OvertoneModLibrary(root), mod


class KeyParseTests(unittest.TestCase):
    def assert_chord(self, text: str, vk: int, modifiers: tuple[int, ...] = (), mouse: bool = False) -> None:
        chord = parse_key(text)
        self.assertTrue(chord.ok, msg=f"{text}: {chord.error}")
        self.assertEqual(chord.vk, vk, msg=text)
        self.assertEqual(chord.modifiers, modifiers, msg=text)
        self.assertEqual(chord.mouse, mouse, msg=text)

    def test_named_and_function_keys(self) -> None:
        self.assert_chord("F7", 0x76)
        self.assert_chord("Up", 0x26)
        self.assert_chord("Numpad4", 0x64)
        self.assert_chord("Escape", 0x1B)

    def test_characters(self) -> None:
        self.assert_chord("[", 0xDB)
        self.assert_chord("'", 0xDE)
        self.assert_chord("/", 0xBF)
        self.assert_chord("R", 0x52)

    def test_modifiers(self) -> None:
        self.assert_chord("Alt+R", 0x52, (options.VK_MENU,))
        self.assert_chord("Ctrl+Shift+M", 0x4D, (options.VK_CONTROL, options.VK_SHIFT))

    def test_mouse_buttons(self) -> None:
        self.assert_chord("VK_1", 0x01, mouse=True)
        self.assert_chord("Alt+VK_2", 0x02, (options.VK_MENU,), mouse=True)

    def test_none_and_unknown(self) -> None:
        for text in ("", "None", "BogusKey"):
            chord = parse_key(text)
            self.assertFalse(chord.ok, msg=text)
            self.assertTrue(chord.error)


class OptionParseTests(unittest.TestCase):
    def test_parses_all_forms(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            library, mod = make_library(Path(tmp))
            parsed = {item.name: item for item in parse_options(mod / "overtone.mod.toml")}
            self.assertEqual(list(parsed), ["belt", "hair", "Toggle3", "ice_draw"])
            self.assertEqual(parsed["hair"].choices, ["0", "1"])
            self.assertEqual(parsed["hair"].key, "'")
            self.assertEqual(parsed["belt"].key, "[")
            self.assertIsNone(parsed["belt"].choices)
            self.assertEqual(parsed["Toggle3"].default, "off")
            self.assertTrue(parsed["Toggle3"].has_key)
            self.assertEqual(parsed["belt"].mode, "开关")
            self.assertEqual(parsed["Toggle3"].mode, "开关")
            self.assertEqual(parsed["hair"].mode, "2 档")
            self.assertEqual(parsed["ice_draw"].kind, "detected")
            self.assertEqual(parsed["ice_draw"].mode, "自动检测")
            self.assertFalse(parsed["ice_draw"].has_key)

    def test_labels(self) -> None:
        self.assertEqual(option_label("hair"), "发型")
        self.assertEqual(option_label("skirt"), "裙子")
        self.assertEqual(option_label("LilyMD1_key_12"), "LilyMD1_key_12")

    def test_active_mods_follow_profile(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            library, _mod = make_library(Path(tmp))
            items = active_mod_options(library)
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0].mod.mod_id, "moda")
            self.assertEqual(items[0].actionable, 3)

    def test_disabled_mod_is_not_active(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            library, mod = make_library(Path(tmp))
            renamed = mod.parent / "DISABLED_Alpha"
            mod.rename(renamed)
            items = active_mod_options(library)
            self.assertEqual(items, [])


class SendTests(unittest.TestCase):
    def test_invalid_chord_is_refused(self) -> None:
        with self.assertRaises(AppError):
            options.send_key_chord(KeyChord(text="", error="没有绑定按键"))

    def test_non_admin_is_refused(self) -> None:
        chord = parse_key("F7")
        with mock.patch.object(options, "is_admin", return_value=False):
            with self.assertRaises(AppError) as ctx:
                options.send_key_chord(chord)
        self.assertEqual(ctx.exception.code, "E023")

    def test_missing_game_window_is_reported(self) -> None:
        chord = parse_key("F7")
        with mock.patch.object(options, "is_admin", return_value=True), mock.patch.object(
            options, "find_game_windows", return_value=[]
        ):
            with self.assertRaises(AppError) as ctx:
                options.send_key_chord(chord)
        self.assertEqual(ctx.exception.code, "E001")

    def test_events_are_sent_in_two_batches(self) -> None:
        chord = parse_key("Alt+R")
        user32 = mock.MagicMock()
        user32.GetForegroundWindow.return_value = 123
        user32.IsWindow.return_value = 1
        with mock.patch.object(options, "is_admin", return_value=True), mock.patch.object(
            options, "find_game_windows", return_value=[123]
        ), mock.patch.object(options, "_send", return_value=2) as send, mock.patch.object(
            options, "_user32", return_value=user32
        ):
            result = options.send_key_chord(chord)
        self.assertTrue(result["sent"])
        self.assertEqual(result["key"], "Alt+R")
        self.assertEqual(send.call_count, 2)
        # modifier down + key down = 2 events; modifier up + key up = 2 events
        self.assertEqual(len(send.call_args_list[0].args[0]), 2)
        self.assertEqual(len(send.call_args_list[1].args[0]), 2)


class HotkeyShapeTests(unittest.TestCase):
    def test_hotkey_is_a_thread_with_stop(self) -> None:
        hotkey = options.GlobalHotkey(0x76, lambda: None)
        self.assertTrue(hasattr(hotkey, "start"))
        self.assertTrue(hasattr(hotkey, "stop"))
        # Never start it here: registering F7 during tests would fight the
        # launcher and the game.
        hotkey.stop()


if __name__ == "__main__":
    unittest.main()
