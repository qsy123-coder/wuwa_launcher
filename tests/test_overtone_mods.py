from __future__ import annotations

import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from wuwa_dx12_launcher.core.config import AppConfig
from wuwa_dx12_launcher.core.errors import AppError
from wuwa_dx12_launcher.core.overtone_mods import (
    DISABLED_PREFIX,
    MIN_DESCRIPTION_FORMAT,
    OvertoneModLibrary,
    OvertoneModWatcher,
    description_file_is_too_new,
    description_is_current,
    disabled_folder_name,
    enabled_folder_name,
    ensure_disabled_description_name,
    iter_mod_roots,
    normalize_library_marker,
    quarantine_newer_metadata,
    recover_quarantined_descriptions,
    set_official_mode,
    upgrade_legacy_descriptions,
    parse_profile_text,
    split_disabled,
    sync_overtone_mods,
)

PROFILE = """# Which mods Overtone draws, and the presets kept for this library. Safe to edit.
# Deleted, it comes back from its newest copy in .overtone/backups/, or draws nothing.
version = 2
serial  = 8

[drawn]
selected = [
  { id = "aaa", was = "character/lily/Alpha" },
  { id = "bbb", was = "character/hsin/DISABLED_Beta" },
]

[preset.Default]
slot     = 1
selected = [
  { id = "bbb", was = "character/hsin/DISABLED_Beta", look = "LinoGUIMouse" },
]
"""


def write_profile(root: Path, text: str = PROFILE) -> Path:
    path = root / "overtone.profile.toml"
    path.write_text(text, encoding="utf-8")
    return path


def add_mod(
    root: Path,
    relative: str,
    mod_id: str = "",
    disabled: bool = False,
    converted: bool = True,
    name: str = "",
) -> Path:
    """Create ``character/<char>/<folder>`` with the usual markers."""
    parts = relative.split("/")
    folder = parts[-1]
    if disabled:
        folder = DISABLED_PREFIX + folder
    path = root.joinpath(*parts[:-1]) / folder
    path.mkdir(parents=True)
    (path / ".JASM_ModConfig.json").write_text("{}", encoding="utf-8")
    if converted:
        display = name or split_disabled(folder)[0]
        (path / "overtone.mod.toml").write_text(
            "format = 98\n"
            f'id     = "{mod_id}"\n'
            f'name   = "{display}"\n'
            'object = "lily"\n',
            encoding="utf-8",
        )
    return path


def profile_ids(path: Path) -> list[str]:
    doc = parse_profile_text(path, path.read_text(encoding="utf-8"))
    return [entry.get_str("id") for entry in doc.entries]


def profile_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


class FolderNameTests(unittest.TestCase):
    def test_prefix_round_trip(self) -> None:
        self.assertEqual(split_disabled("DISABLED_Foo"), ("Foo", True))
        self.assertEqual(split_disabled("disabled_Foo"), ("Foo", True))
        self.assertEqual(split_disabled("DISABLED-Foo"), ("Foo", True))
        self.assertEqual(split_disabled("Foo"), ("Foo", False))
        self.assertEqual(enabled_folder_name("DISABLED_Foo"), "Foo")
        self.assertEqual(disabled_folder_name("Foo"), "DISABLED_Foo")
        self.assertEqual(disabled_folder_name("DISABLED_Foo"), "DISABLED_Foo")


class ProfileParseTests(unittest.TestCase):
    def test_preset_is_separate_from_drawn(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = write_profile(root)
            doc = parse_profile_text(path, path.read_text(encoding="utf-8"))
            self.assertEqual(doc.serial, 8)
            self.assertEqual([entry.get_str("id") for entry in doc.entries], ["aaa", "bbb"])
            self.assertEqual(doc.entries[1].get_str("was"), "character/hsin/DISABLED_Beta")

    def test_missing_drawn_is_an_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "overtone.profile.toml"
            with self.assertRaises(AppError):
                parse_profile_text(path, "version = 2\n")


class DisplayNameTests(unittest.TestCase):
    """Home shows the description's name; a disabled folder must stay clean."""

    def test_disabled_mod_without_name_gets_a_clean_one(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mod = add_mod(root, "character/lily/DISABLED_Beta", "bbb")
            (mod / "overtone.mod.toml").write_text(
                'format = 98\nid = "bbb"\nobject = "lily"\n', encoding="utf-8"
            )
            self.assertTrue(ensure_disabled_description_name(mod))
            text = (mod / "overtone.mod.toml").read_text(encoding="utf-8")
            self.assertIn('name   = "Beta"', text)
            self.assertTrue(text.startswith("format = 98\nid"))

    def test_prefixed_name_is_stripped(self) -> None:
        for prefixed in ("DISABLED_Beta", "DISABLED-Beta", "DISABLEDBeta"):
            with self.subTest(prefixed=prefixed):
                with tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    mod = add_mod(root, "character/lily/DISABLED_Beta", "bbb")
                    (mod / "overtone.mod.toml").write_text(
                        f'format = 98\nid = "bbb"\nname = "{prefixed}"\n',
                        encoding="utf-8",
                    )
                    self.assertTrue(ensure_disabled_description_name(mod))
                    text = (mod / "overtone.mod.toml").read_text(encoding="utf-8")
                    self.assertIn('name = "Beta"', text)
                    self.assertNotIn(prefixed, text)

    def test_enabled_mod_and_custom_name_are_left_alone(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            enabled = add_mod(root, "character/lily/Alpha", "aaa")
            (enabled / "overtone.mod.toml").write_text(
                'format = 98\nid = "aaa"\n', encoding="utf-8"
            )
            self.assertFalse(ensure_disabled_description_name(enabled))
            custom = add_mod(root, "character/lily/DISABLED_Gamma", "ccc")
            (custom / "overtone.mod.toml").write_text(
                'format = 98\nid = "ccc"\nname = "My Skin"\n', encoding="utf-8"
            )
            self.assertFalse(ensure_disabled_description_name(custom))
            self.assertIn(
                'name = "My Skin"',
                (custom / "overtone.mod.toml").read_text(encoding="utf-8"),
            )

    def test_sync_applies_it_before_writing_the_profile(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_profile(root)
            mod = add_mod(root, "character/lily/DISABLED_Beta", "bbb")
            (mod / "overtone.mod.toml").write_text(
                'format = 98\nid = "bbb"\n', encoding="utf-8"
            )
            report = OvertoneModLibrary(root).sync_from_prefix()
            self.assertTrue(report.written)
            self.assertGreater(report.serial_after, 0)
            self.assertIn(
                'name   = "Beta"',
                (mod / "overtone.mod.toml").read_text(encoding="utf-8"),
            )


class SyncTests(unittest.TestCase):
    def test_adds_enabled_keeps_home_selected_disabled_and_keeps_preset(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            profile = write_profile(root)
            add_mod(root, "character/lily/Alpha", "aaa")
            add_mod(root, "character/hsin/Beta", "bbb", disabled=True)
            add_mod(root, "character/hsin/Gamma", "ccc")

            report = OvertoneModLibrary(root).sync_from_prefix()

            self.assertTrue(report.written)
            self.assertIn("Gamma", report.added)
            # Beta's entry already named its disabled folder: the prefix did
            # not change since it was written, so it is a Home selection.
            self.assertNotIn("Beta", report.removed)
            self.assertEqual(sorted(profile_ids(profile)), ["aaa", "bbb", "ccc"])
            # Still reported: the folder prefix and the profile differ.
            self.assertEqual(report.inconsistent, ["Beta"])
            text = profile_text(profile)
            # The preset block must be untouched, including its look key.
            self.assertIn('[preset.Default]', text)
            self.assertIn('look = "LinoGUIMouse"', text)
            self.assertIn('was = "character/hsin/DISABLED_Beta"', text.split("[preset.Default]")[1])
            # Serial moved on and the old profile was backed up.
            self.assertIn("serial  = 9", text)
            backups = list((root / ".overtone" / "backups").glob("overtone.profile.toml.*"))
            self.assertEqual(len(backups), 1)

    def test_folder_disabled_after_enable_is_removed(self) -> None:
        """A prefix change after the entry was written still wins."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            profile = write_profile(root)  # aaa was = "character/lily/Alpha"
            add_mod(root, "character/lily/Alpha", "aaa", disabled=True)

            report = OvertoneModLibrary(root).sync_from_prefix()

            self.assertIn("Alpha", report.removed)
            self.assertNotIn("aaa", profile_ids(profile))

    def test_refreshes_stale_was_by_id(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            text = PROFILE.replace("character/lily/Alpha", "character/lily/OldName")
            profile = write_profile(root, text)
            add_mod(root, "character/lily/Alpha", "aaa")
            add_mod(root, "character/hsin/Beta", "bbb", disabled=True)

            report = OvertoneModLibrary(root).sync_from_prefix()

            self.assertIn("Alpha", report.refreshed)
            self.assertIn('was = "character/lily/Alpha"', profile_text(profile))

    def test_second_sync_is_a_noop(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_profile(root)
            add_mod(root, "character/lily/Alpha", "aaa")
            add_mod(root, "character/hsin/Beta", "bbb", disabled=True)
            library = OvertoneModLibrary(root)
            library.sync_from_prefix()
            before = profile_text(root / "overtone.profile.toml")
            report = library.sync_from_prefix()
            self.assertFalse(report.written)
            self.assertEqual(before, profile_text(root / "overtone.profile.toml"))

    def test_deleted_mod_is_removed_from_the_drawn_list(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            text = PROFILE.replace(
                '{ id = "aaa", was = "character/lily/Alpha" },',
                '{ id = "aaa", was = "character/lily/Alpha" },\n'
                '  { id = "zzz", was = "character/ghost/Gone" },',
            )
            profile = write_profile(root, text)
            add_mod(root, "character/lily/Alpha", "aaa")

            report = OvertoneModLibrary(root).sync_from_prefix()

            self.assertIn("character/ghost/Gone", report.unmatched)
            self.assertIn("character/ghost/Gone", report.removed)
            self.assertNotIn("zzz", profile_ids(profile))

    def test_unconverted_mod_is_reported_not_added(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            profile = write_profile(root)
            add_mod(root, "character/others/FX", converted=False)

            report = OvertoneModLibrary(root).sync_from_prefix()

            self.assertIn("FX", report.unconverted)
            self.assertNotIn("FX", report.added)
            # aaa/bbb have no folder in this library: their entries are dead
            # and are dropped (that is what makes deleting a Mod hot).
            self.assertEqual(profile_ids(profile), [])

    def test_unreadable_description_is_reported_not_added(self) -> None:
        """A format the runtime refuses must not enter ``[drawn]``."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            profile = write_profile(root)
            mod = add_mod(root, "character/lily/Newer", "nnn")
            (mod / "overtone.mod.toml").write_text(
                'format = 120\nid = "nnn"\n', encoding="utf-8"
            )

            report = OvertoneModLibrary(root).sync_from_prefix()

            self.assertIn("Newer", report.unreadable)
            self.assertNotIn("Newer", report.added)
            self.assertNotIn("nnn", profile_ids(profile))

    def test_missing_profile_skips_without_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            report = OvertoneModLibrary(Path(tmp)).sync_from_prefix()
            self.assertTrue(report.skipped)
            self.assertFalse(report.written)

    def test_sync_helper_skips_missing_library(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "nope"
            report = sync_overtone_mods(None, explicit=missing)
            self.assertTrue(report.skipped)


class ToggleTests(unittest.TestCase):
    def test_disable_then_enable_renames_and_updates_profile(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            profile = write_profile(root)
            add_mod(root, "character/lily/Alpha", "aaa")
            add_mod(root, "character/hsin/Beta", "bbb", disabled=True)
            library = OvertoneModLibrary(root)

            result = library.set_enabled("Alpha", False)
            self.assertTrue(result.written)
            self.assertTrue((root / "character/lily/DISABLED_Alpha").is_dir())
            self.assertNotIn("aaa", profile_ids(profile))

            result = library.set_enabled("DISABLED_Alpha", True)
            self.assertTrue(result.written)
            self.assertTrue((root / "character/lily/Alpha").is_dir())
            self.assertIn("aaa", profile_ids(profile))
            self.assertIn('was = "character/lily/Alpha"', profile_text(profile))

    def test_unconverted_mod_only_renames_folder(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            profile = write_profile(root)
            add_mod(root, "character/others/FX", converted=False)
            library = OvertoneModLibrary(root)

            result = library.set_enabled("FX", False)

            self.assertFalse(result.written)
            self.assertTrue((root / "character/others/DISABLED_FX").is_dir())
            self.assertIn("Overtone 尚未入库", result.changes[0].skipped)
            self.assertEqual(profile_ids(profile), ["aaa", "bbb"])

    def test_rename_conflict_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            profile = write_profile(root)
            add_mod(root, "character/lily/Alpha", "aaa")
            add_mod(root, "character/lily/Alpha", "dup", disabled=True)
            library = OvertoneModLibrary(root)

            with self.assertRaises(AppError) as ctx:
                library.set_enabled("character/lily/Alpha", False)
            self.assertEqual(ctx.exception.code, "E048")
            self.assertIn("aaa", profile_ids(profile))

    def test_apply_all_enables_every_converted_mod_in_one_write(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            profile = write_profile(root)
            add_mod(root, "character/lily/Alpha", "aaa")
            add_mod(root, "character/hsin/Beta", "bbb", disabled=True)
            add_mod(root, "character/hsin/Gamma", "ccc", disabled=True)
            library = OvertoneModLibrary(root)

            mods = library.scan()
            result = library.apply([(mod, True) for mod in mods])

            self.assertTrue(result.written)
            self.assertFalse((root / "character/hsin/DISABLED_Beta").exists())
            self.assertFalse((root / "character/hsin/DISABLED_Gamma").exists())
            self.assertEqual(sorted(profile_ids(profile)), ["aaa", "bbb", "ccc"])
            self.assertIn("serial  = 9", profile_text(profile))

    def test_profile_write_failure_rolls_back_rename(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            profile = write_profile(root)
            add_mod(root, "character/lily/Alpha", "aaa")
            library = OvertoneModLibrary(root)
            original = profile_text(profile)

            def boom(doc, entries):
                raise AppError("E046", "磁盘写入失败")

            library._write_entries = boom  # type: ignore[method-assign]
            with self.assertRaises(AppError):
                library.set_enabled("Alpha", False)

            self.assertTrue((root / "character/lily/Alpha").is_dir())
            self.assertFalse((root / "character/lily/DISABLED_Alpha").exists())
            self.assertEqual(profile_text(profile), original)

    def test_cjk_and_quoting_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_profile(root)
            name = "心-大招形态-悦月之月v3.8.1（0）by nom"
            add_mod(root, f"character/hsin/{name}", "cjk")
            add_mod(root, "character/hsin/Beta", "bbb", disabled=True)
            library = OvertoneModLibrary(root)

            library.sync_from_prefix()
            text = profile_text(root / "overtone.profile.toml")
            self.assertIn(name, text)
            doc = parse_profile_text(root / "overtone.profile.toml", text)
            self.assertIn("cjk", [entry.get_str("id") for entry in doc.entries])


class WatcherTests(unittest.TestCase):
    def test_rename_is_picked_up_and_synced(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            profile = write_profile(root)
            add_mod(root, "character/lily/Alpha", "aaa")
            library = OvertoneModLibrary(root)
            watcher = OvertoneModWatcher(lambda: library, interval=0.2, settle=0.0)
            self.assertIsNone(watcher.check())  # initial snapshot only

            (root / "character/lily/Alpha").rename(
                root / "character/lily/DISABLED_Alpha"
            )
            report = watcher.check()
            self.assertIsNotNone(report)
            assert report is not None
            self.assertTrue(report.written)
            self.assertNotIn("aaa", profile_ids(profile))
            self.assertIsNone(watcher.check())  # unchanged tree -> no write

    def test_home_state_write_does_not_resync_the_profile(self) -> None:
        """Overtone's per-part state must not disable a Home-selected Mod."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            profile = write_profile(
                root,
                """version = 2
serial  = 9

[drawn]
selected = [
  { id = "aaa", was = "character/lily/DISABLED_Alpha" },
]
""",
            )
            mod = add_mod(root, "character/lily/Alpha", "aaa", disabled=True)
            library = OvertoneModLibrary(root)
            watcher = OvertoneModWatcher(lambda: library, interval=0.2, settle=0.0)
            self.assertIsNone(watcher.check())  # initial snapshot only

            state = mod / ".overtone"
            state.mkdir(parents=True)
            (state / "state.toml").write_text("x = 1\n", encoding="utf-8")
            self.assertIsNone(watcher.check())  # mtime-only -> no sync
            self.assertIn("aaa", profile_ids(profile))

            # A real rename still syncs, and the old name no longer matches
            # the entry, so the prefix wins.
            mod.rename(mod.with_name("DISABLED_Alpha~2"))
            report = watcher.check()
            self.assertIsNotNone(report)
            assert report is not None
            self.assertTrue(report.written)
            self.assertNotIn("aaa", profile_ids(profile))

    def test_vanished_library_is_not_treated_as_empty_mods(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            profile = write_profile(root)
            add_mod(root, "character/lily/Alpha", "aaa")
            library = OvertoneModLibrary(root)
            watcher = OvertoneModWatcher(lambda: library, interval=0.2, settle=0.0)
            watcher.check()
            before = profile_text(profile)

            gone = Path(tempfile.mkdtemp()) / "gone"
            root.rename(gone)
            self.assertIsNone(watcher.check())
            self.assertEqual(profile_text(gone / profile.name), before)

    def test_intake_runs_before_profile_sync(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            profile = write_profile(root)
            add_mod(root, "character/lily/Alpha", "aaa")
            library = OvertoneModLibrary(root)
            calls: list[Path] = []
            described: list[Path] = []

            def intake(lib: OvertoneModLibrary) -> None:
                calls.append(lib.root)
                for path in described:
                    (path / "overtone.mod.toml").write_text(
                        'format = 98\nid = "bbb"\nname = "Beta"\nobject = "lily"\n',
                        encoding="utf-8",
                    )

            watcher = OvertoneModWatcher(
                lambda: library, interval=0.2, settle=0.0, intake=intake
            )
            self.assertIsNone(watcher.check())  # initial snapshot only
            described.append(add_mod(root, "character/lily/Beta", converted=False))
            report = watcher.check()  # new folder -> intake -> sync
            self.assertEqual(calls, [root])
            self.assertIsNotNone(report)
            assert report is not None
            self.assertTrue(report.written)
            self.assertIn("bbb", profile_ids(profile))

    def test_deleted_folder_is_removed_live(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            profile = write_profile(root)
            mod = add_mod(root, "character/lily/Alpha", "aaa")
            library = OvertoneModLibrary(root)
            watcher = OvertoneModWatcher(lambda: library, interval=0.2, settle=0.0)
            self.assertIsNone(watcher.check())  # initial snapshot only

            shutil.rmtree(mod)
            report = watcher.check()

            self.assertIsNotNone(report)
            assert report is not None
            self.assertTrue(report.written)
            self.assertNotIn("aaa", profile_ids(profile))

    def test_vault_callback_runs_periodically_without_changes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_profile(root)
            add_mod(root, "character/lily/Alpha", "aaa")
            library = OvertoneModLibrary(root)
            calls: list[int] = []
            watcher = OvertoneModWatcher(
                lambda: library,
                interval=0.2,
                settle=0.0,
                vault=lambda _lib: calls.append(1),
            )
            watcher.check()  # tick 1
            watcher.check()  # tick 2
            watcher.check()  # tick 3
            self.assertEqual(len(calls), 1)
            watcher.check()  # tick 4
            self.assertEqual(len(calls), 2)

    def test_thread_starts_and_stops(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            library = OvertoneModLibrary(Path(tmp))
            watcher = OvertoneModWatcher(
                lambda: library, interval=0.2, settle=0.0
            )
            watcher.start()
            self.assertTrue(watcher.running)
            watcher.stop()
            self.assertFalse(watcher.running)


class DiscoveryTests(unittest.TestCase):
    def test_reads_library_from_overtone_settings_ini(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            appdata = Path(tmp) / "appdata"
            library_root = Path(tmp) / "WWMI" / "Mods"
            library_root.mkdir(parents=True)
            write_profile(library_root)
            (appdata / "Overtone").mkdir(parents=True)
            (appdata / "Overtone" / "settings.ini").write_text(
                "[Overtone]\nSettings=2\n\n[Game.wuwa]\n"
                f"Library={library_root}\nOrganize=1\n",
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {"APPDATA": str(appdata)}):
                found = OvertoneModLibrary.discover()
            self.assertIsNotNone(found)
            assert found is not None
            self.assertEqual(found.root, library_root)

    def test_config_override_wins(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            appdata = Path(tmp) / "appdata"
            appdata.mkdir()
            chosen = Path(tmp) / "custom" / "Mods"
            chosen.mkdir(parents=True)
            write_profile(chosen)
            config = AppConfig()
            config.overtone_library = str(chosen)
            with mock.patch.dict(os.environ, {"APPDATA": str(appdata)}):
                found = OvertoneModLibrary.discover(config)
            self.assertIsNotNone(found)
            assert found is not None
            self.assertEqual(found.root, chosen)

    def test_wwmi_mods_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            appdata = Path(tmp) / "appdata"
            appdata.mkdir()
            wwmi = Path(tmp) / "WWMI"
            mods = wwmi / "Mods"
            mods.mkdir(parents=True)
            write_profile(mods)
            with mock.patch.dict(os.environ, {"APPDATA": str(appdata)}):
                found = OvertoneModLibrary.discover(None, wwmi_dir=wwmi)
            self.assertIsNotNone(found)
            assert found is not None
            self.assertEqual(found.root, mods)


MARKER = """# The numbers of the newest build that wrote this library. Written by Overtone and Timbre; not for editing.
# A build whose number for any of them is lower leaves the library alone until it is updated.
description = {description}
export = 35
import = 24
state = 1
profile = 2
observed = 4
facts = 35
hashes = 17
paint = 2
tune = 4
derive = {derive}
model = 11
grouping = 1
"""


def marker_mod(root: Path, relative: str, fmt: int, derive: int = 506) -> Path:
    path = root / relative
    path.mkdir(parents=True)
    (path / ".JASM_ModConfig.json").write_text("{}", encoding="utf-8")
    (path / "overtone.mod.toml").write_text(
        f'format = {fmt}\nid = "x"\n', encoding="utf-8"
    )
    state = path / ".overtone"
    state.mkdir()
    (state / "import.toml").write_text(
        f"version = 13\nderive  = {derive}\n", encoding="utf-8"
    )
    return path


def write_marker(root: Path, description: int, derive: int = 506) -> Path:
    state = root / ".overtone"
    state.mkdir(parents=True, exist_ok=True)
    path = state / "library.toml"
    path.write_text(
        MARKER.format(description=description, derive=derive), encoding="utf-8"
    )
    return path


class InstallerWrapperTests(unittest.TestCase):
    """JASM download folders can wrap the real 3DMigoto Mod under Mods\\."""

    def test_wrapper_with_nested_mods_is_not_a_mod_root(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wrapper = root / "character" / "feixue" / "御锦 v1.1"
            (wrapper / "Mods" / "feixue").mkdir(parents=True)
            (wrapper / ".JASM_ModConfig.json").write_text("{}", encoding="utf-8")
            nested = wrapper / "Mods" / "feixue"
            (nested / "feixue.ini").write_text(
                "[TextureOverrideF]\n", encoding="utf-8"
            )
            (nested / "overtone.mod.toml").write_text(
                'format = 98\nid = "x"\n', encoding="utf-8"
            )
            self.assertEqual(iter_mod_roots(root), [nested])

    def test_wrapper_with_native_glb_mods_is_not_a_mod_root(self) -> None:
        """A GLB-only native Mod under a JASM wrapper must still be found."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wrapper = root / "character" / "feixue" / "皇家织锦"
            nested = wrapper / "Mods" / "character" / "feixue" / "NativeMod"
            nested.mkdir(parents=True)
            (wrapper / ".JASM_ModConfig.json").write_text("{}", encoding="utf-8")
            (nested / "model.glb").write_bytes(b"glTF")
            (nested / "textures").mkdir()
            self.assertEqual(iter_mod_roots(root), [nested])

    def test_native_glb_root_with_mods_subfolder_is_a_mod_root(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mod = root / "character" / "feixue" / "NativeMod"
            (mod / "Mods" / "extra").mkdir(parents=True)
            (mod / ".JASM_ModConfig.json").write_text("{}", encoding="utf-8")
            (mod / "model.glb").write_bytes(b"glTF")
            self.assertEqual(iter_mod_roots(root), [mod])

    def test_nested_glb_mod_without_any_ini_is_a_root(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mod = root / "Pack" / "NativeMod"
            mod.mkdir(parents=True)
            (mod / "model.glb").write_bytes(b"glTF")
            self.assertEqual(iter_mod_roots(root), [mod])

    def test_helper_folder_without_mods_stays_a_root(self) -> None:
        """RabbitFX/UID helpers are roots; Timbre reports them undescribable."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            helper = root / "character" / "others" / "RabbitFX"
            (helper / "RabbitFX").mkdir(parents=True)
            (helper / ".JASM_ModConfig.json").write_text("{}", encoding="utf-8")
            (helper / "RabbitFX" / "RabbitFX.ini").write_text(
                "[TextureOverrideR]\n", encoding="utf-8"
            )
            self.assertEqual(iter_mod_roots(root), [helper])


class ProfileIdRemapTests(unittest.TestCase):
    """Re-describing mints a new id; the profile follows the ``was`` path."""

    def test_drawn_and_presets_follow_the_new_id(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            profile = write_profile(root)
            alpha = add_mod(root, "character/lily/Alpha", mod_id="new-alpha")
            beta = add_mod(
                root, "character/hsin/Beta", mod_id="new-beta", disabled=True
            )
            library = OvertoneModLibrary(root)
            # Two drawn entries plus the preset's entry for Beta.
            self.assertEqual(library.remap_profile_ids(), 3)

            text = profile_text(profile)
            self.assertIn('new-alpha', text)
            self.assertIn('new-beta', text)
            self.assertNotIn('"aaa"', text)
            self.assertNotIn('"bbb"', text)
            # The preset carries the same old id; it is remapped too.
            self.assertEqual(text.count("new-beta"), 2)
            self.assertIn("serial  = 9", text)
            # Idempotent: nothing left to follow.
            self.assertEqual(library.remap_profile_ids(), 0)

    def test_sync_keeps_the_remapped_entries(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_profile(root)
            add_mod(root, "character/lily/Alpha", mod_id="new-alpha")
            add_mod(root, "character/hsin/Beta", mod_id="new-beta", disabled=True)
            report = OvertoneModLibrary(root).sync_from_prefix()
            self.assertEqual(report.remapped, 3)
            self.assertFalse(report.written)
            self.assertEqual(report.removed, [])
            self.assertEqual(report.unmatched, [])


class OfficialModeTests(unittest.TestCase):
    """Follow-official trusts the official Timbre's own generation."""

    def tearDown(self) -> None:
        set_official_mode(False)

    def test_official_mode_trusts_a_newer_description(self) -> None:
        from wuwa_dx12_launcher.core.overtone_import import undescribed_mods

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Mods"
            mod = root / "character" / "lily" / "Newer"
            mod.mkdir(parents=True)
            (mod / "mod.ini").write_text("[TextureOverride]\n", encoding="utf-8")
            (mod / "overtone.mod.toml").write_text(
                'format = 120\nid = "x"\n', encoding="utf-8"
            )
            # Pinned mode: 90 (a newer build's format) is unreadable and must go through
            # Timbre again.
            self.assertFalse(description_is_current(mod))
            self.assertTrue(
                description_file_is_too_new(mod / "overtone.mod.toml")
            )
            self.assertEqual(undescribed_mods(root), [mod])

            set_official_mode(True)
            self.assertTrue(description_is_current(mod))
            self.assertFalse(
                description_file_is_too_new(mod / "overtone.mod.toml")
            )
            # Nothing is quarantined and nothing is pending.
            self.assertEqual(quarantine_newer_metadata(root), [])
            self.assertEqual(undescribed_mods(root), [])

    def test_official_mode_leaves_the_library_marker_alone(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            marker = root / ".overtone" / "library.toml"
            marker.parent.mkdir(parents=True)
            marker.write_text(
                "description = 120\nderive = 600\n", encoding="utf-8"
            )
            set_official_mode(True)
            self.assertEqual(normalize_library_marker(root), "")
            self.assertEqual(
                marker.read_text(encoding="utf-8"),
                "description = 120\nderive = 600\n",
            )


class LibraryMarkerTests(unittest.TestCase):
    """A newer Overtone leaves a newer description; this build then writes nothing.

    The symptom is in-game only: Home toggles flip back and face/preset saves
    fail, because the runtime refuses every write to a "newer" library.
    """

    def test_newer_marker_is_lowered_when_every_mod_is_readable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_profile(root)
            marker_mod(root, "character/lily/Alpha", MIN_DESCRIPTION_FORMAT)
            marker = write_marker(root, 120)
            lowered = normalize_library_marker(root)
            self.assertIn("description", lowered)
            self.assertIn(f"description = {MIN_DESCRIPTION_FORMAT}",
                          marker.read_text(encoding="utf-8"))
            backups = list(marker.parent.glob("library.toml.before-*.bak"))
            self.assertEqual(len(backups), 1)
            self.assertIn("description = 120", backups[0].read_text(encoding="utf-8"))
            # Idempotent: a second pass has nothing to do.
            self.assertEqual(normalize_library_marker(root), "")

    def test_marker_stays_when_a_mod_really_is_newer(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_profile(root)
            marker_mod(root, "character/lily/Alpha", 120)
            marker = write_marker(root, 120)
            self.assertEqual(normalize_library_marker(root), "")
            self.assertIn("description = 120", marker.read_text(encoding="utf-8"))

    def test_newer_derive_is_lowered_when_imports_are_readable(self) -> None:
        """A newer build also leaves a newer derive; the runtime then names it next."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_profile(root)
            marker_mod(root, "character/lily/Alpha", MIN_DESCRIPTION_FORMAT)
            marker = write_marker(root, MIN_DESCRIPTION_FORMAT, derive=600)
            lowered = normalize_library_marker(root)
            self.assertIn("derive", lowered)
            text = marker.read_text(encoding="utf-8")
            self.assertIn("derive = 506", text)
            self.assertNotIn("derive = 600", text)

    def test_nested_stale_import_keeps_the_marker(self) -> None:
        """A nested installer Mod's import.toml is read by the runtime too."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_profile(root)
            marker_mod(root, "character/lily/Alpha", MIN_DESCRIPTION_FORMAT)
            nested = (
                root
                / "character"
                / "lily"
                / "DISABLED_Installer"
                / "Mods"
                / "lily"
            )
            nested.mkdir(parents=True)
            (nested / ".overtone").mkdir()
            (nested / ".overtone" / "import.toml").write_text(
                "version = 13\nderive  = 600\n", encoding="utf-8"
            )
            marker = write_marker(root, MIN_DESCRIPTION_FORMAT, derive=600)
            self.assertEqual(normalize_library_marker(root), "")
            self.assertIn("derive = 600", marker.read_text(encoding="utf-8"))

    def test_current_or_older_marker_is_left_alone(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_profile(root)
            marker = write_marker(root, MIN_DESCRIPTION_FORMAT)
            self.assertEqual(normalize_library_marker(root), "")
            self.assertIn(
                f"description = {MIN_DESCRIPTION_FORMAT}",
                marker.read_text(encoding="utf-8"),
            )


class LegacyDescriptionUpgradeTests(unittest.TestCase):
    """Old-format descriptions installed later are carried up to 98."""

    def _mod(self, root: Path, relative: str, fmt: int, content: bytes | None = None) -> Path:
        mod = root.joinpath(*relative.split("/"))
        mod.mkdir(parents=True)
        (mod / "model.glb").write_bytes(b"glTF")
        if content is None:
            content = (
                f"format = {fmt}\r\n"
                'id = "x"\r\n'
                'name = "Old Mod"\r\n'
            ).encode("utf-8")
        (mod / "overtone.mod.toml").write_bytes(content)
        return mod

    def test_missing_ids_are_unique_stable_and_backed_up(self):
        import tomllib

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = {}
            for fmt, slug in [(92, "hiyuki"), (98, "anna")]:
                raw = (f'format = {fmt}\r\nobject = "{slug}"\r\n'
                       '[part.0]\r\nid = "part"\r\n').encode()
                folder = self._mod(root, "character/" + slug, fmt, raw)
                paths[folder / "overtone.mod.toml"] = raw
            self.assertEqual(len(upgrade_legacy_descriptions(root)), 1)
            ids = set()
            for path, raw in paths.items():
                data = tomllib.loads(path.read_text(encoding="utf-8"))
                self.assertRegex(data["id"], r"^[0-9a-f]{20}$")
                self.assertEqual(data["format"], 98)
                self.assertEqual(data["part"]["0"]["id"], "part")
                self.assertEqual(next(path.parent.glob("*.bak")).read_bytes(), raw)
                ids.add(data["id"])
            self.assertEqual(len(ids), 2)
            before = [p.read_bytes() for p in paths]
            self.assertEqual(upgrade_legacy_descriptions(root), [])
            self.assertEqual([p.read_bytes() for p in paths], before)

    def test_missing_id_reuses_base_and_skips_invalid_or_newer_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = b'format = 98\nobject = "anna"\n'
            mod = self._mod(root, "Anna", 98, raw)
            base = mod / ".overtone/base/overtone.mod.toml"
            base.parent.mkdir(parents=True)
            base.write_bytes(raw + b'id = "existing"\n')
            bad = self._mod(root, "Bad", 98, raw + b"[bad")
            newer = self._mod(root, "Next", 99, raw.replace(b"98", b"99"))
            upgrade_legacy_descriptions(root)
            self.assertIn(b'id     = "existing"', (mod / base.name).read_bytes())
            self.assertEqual((bad / base.name).read_bytes(), raw + b"[bad")
            self.assertEqual((newer / base.name).read_bytes(), raw.replace(b"98", b"99"))

    def test_legacy_descriptions_are_bumped_with_backup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            anna = self._mod(root, "character/anna/Anna Old", 91)
            base = anna / ".overtone" / "base" / "overtone.mod.toml"
            base.parent.mkdir(parents=True)
            base.write_bytes(b'format = 79\nid = "x"\nobject = "anna"\n')
            current = self._mod(root, "character/lily/Current", 98)
            newer = self._mod(root, "character/lily/Newer", 120)
            changed = upgrade_legacy_descriptions(root)
            self.assertEqual(
                sorted((path, old) for path, old in changed),
                sorted(
                    [
                        (anna / "overtone.mod.toml", 91),
                        (base, 79),
                    ]
                ),
            )
            self.assertEqual(
                (anna / "overtone.mod.toml").read_bytes(),
                b'format = 98\r\nid = "x"\r\nname = "Old Mod"\r\n',
            )
            self.assertEqual(
                base.read_bytes(),
                b'format = 98\nid = "x"\nobject = "anna"\n',
            )
            backups = list(anna.glob("overtone.mod.toml.legacy-91-*.bak"))
            self.assertEqual(len(backups), 1)
            self.assertIn(b"format = 91", backups[0].read_bytes())
            self.assertIn(b"format = 98", (current / "overtone.mod.toml").read_bytes())
            self.assertIn(b"format = 120", (newer / "overtone.mod.toml").read_bytes())
            # Idempotent: nothing older is left.
            self.assertEqual(upgrade_legacy_descriptions(root), [])

    def test_official_mode_leaves_legacy_descriptions_alone(self) -> None:
        self.addCleanup(set_official_mode, False)
        set_official_mode(True)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mod = self._mod(root, "character/anna/Anna Old", 91)
            self.assertEqual(upgrade_legacy_descriptions(root), [])
            self.assertIn(
                b"format = 91", (mod / "overtone.mod.toml").read_bytes()
            )
            self.assertEqual(
                list(mod.glob("overtone.mod.toml.legacy-*.bak")), []
            )

    def test_sync_from_prefix_upgrades_and_reports_legacy_mod(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_profile(root)
            mod = self._mod(root, "character/lily/Alpha", 91)
            (mod / "overtone.mod.toml").write_text(
                'format = 91\nid = "aaa"\nname = "Alpha"\nobject = "lily"\n',
                encoding="utf-8",
            )
            report = OvertoneModLibrary(root).sync_from_prefix()
            self.assertTrue(report.legacy_upgraded)
            self.assertEqual(report.unreadable, [])
            self.assertTrue(description_is_current(mod))
            self.assertIn(
                "format = 98",
                (mod / "overtone.mod.toml").read_text(encoding="utf-8"),
            )


class QuarantineRecoveryTests(unittest.TestCase):
    """A description an older runtime quarantined is put back once readable."""

    def _mod_with_backup(self, root: Path, fmt: int, name: str = "overtone.mod.toml.newer-20261224-143907.bak") -> Path:
        mod = root / "character" / "anna" / "Native"
        mod.mkdir(parents=True)
        (mod / "model.glb").write_bytes(b"glTF")
        backup = mod / name
        backup.write_text(f'format = {fmt}\nid = "x"\n', encoding="utf-8")
        return mod

    def test_older_backup_is_restored_when_readable(self) -> None:
        """Format 92 (from a newer Timbre) <= 98: restore so Timbre sees the Mod."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mod = self._mod_with_backup(root, 92)
            restored = recover_quarantined_descriptions(root)
            self.assertEqual(restored, [mod / "overtone.mod.toml"])
            self.assertTrue((mod / "overtone.mod.toml").is_file())
            self.assertFalse(
                (mod / "overtone.mod.toml.newer-20261224-143907.bak").exists()
            )
            # 92 is still older than 98: Timbre must carry it to 98.
            self.assertFalse(description_is_current(mod))

    def test_newer_backup_is_left_alone(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mod = self._mod_with_backup(root, MIN_DESCRIPTION_FORMAT + 23)
            self.assertEqual(recover_quarantined_descriptions(root), [])
            self.assertFalse((mod / "overtone.mod.toml").exists())
            self.assertTrue(
                (mod / "overtone.mod.toml.newer-20261224-143907.bak").exists()
            )

    def test_existing_description_is_not_overwritten(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mod = self._mod_with_backup(root, 92)
            live = mod / "overtone.mod.toml"
            live.write_text('format = 98\nid = "live"\n', encoding="utf-8")
            self.assertEqual(recover_quarantined_descriptions(root), [])
            self.assertIn('id = "live"', live.read_text(encoding="utf-8"))
            self.assertTrue(
                (mod / "overtone.mod.toml.newer-20261224-143907.bak").exists()
            )

    def test_newest_compatible_backup_wins(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mod = self._mod_with_backup(
                root, 82, "overtone.mod.toml.newer-20261216-171744.bak"
            )
            (mod / "overtone.mod.toml.newer-20261224-143907.bak").write_text(
                'format = 92\nid = "newer"\n', encoding="utf-8"
            )
            (mod / "overtone.mod.toml.newer-20261225-000000.bak").write_text(
                'format = 120\nid = "future"\n', encoding="utf-8"
            )
            self.assertEqual(
                recover_quarantined_descriptions(root), [mod / "overtone.mod.toml"]
            )
            text = (mod / "overtone.mod.toml").read_text(encoding="utf-8")
            self.assertIn('id = "newer"', text)
            self.assertIn("format = 92", text)
            # The 82 backup and the unreadable 120 backup stay where they are.
            self.assertTrue(
                (mod / "overtone.mod.toml.newer-20261216-171744.bak").exists()
            )
            self.assertTrue(
                (mod / "overtone.mod.toml.newer-20261225-000000.bak").exists()
            )


if __name__ == "__main__":
    unittest.main()
