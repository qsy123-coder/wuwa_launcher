from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from wuwa_dx12_launcher.core.overtone_bridge import (
    BridgeOptions,
    _find_game_pid,
    _pending_from_snapshot,
    _process,
    _toolhelp_processes,
    _verify_reload,
    describe_new_mods,
    diff,
    snapshot,
    vault_pass,
)
from wuwa_dx12_launcher.core.overtone_mods import OvertoneModLibrary

PROFILE = """version = 2
serial  = 1

[drawn]
selected = [
]
"""


def make_mod(root: Path, relative: str) -> Path:
    mod = root / relative
    mod.mkdir(parents=True)
    (mod / "mod.ini").write_text("[TextureOverrideX]\n", encoding="utf-8")
    return mod


def make_library(base: Path) -> OvertoneModLibrary:
    root = base / "Mods"
    root.mkdir(parents=True)
    (root / "overtone.profile.toml").write_text(PROFILE, encoding="utf-8")
    return OvertoneModLibrary(root)


class SnapshotTests(unittest.TestCase):
    def test_pending_trusts_toml_restored_after_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            library = make_library(Path(tmp))
            mod = make_mod(library.root, "character/lily/Gamma")
            current = snapshot(library)
            self.assertIsNotNone(current)
            # The vault pass runs after the snapshot and restores a toml.
            (mod / "overtone.mod.toml").write_text(
                'format = 97\nid = "aaa"\n', encoding="utf-8"
            )
            pending = _pending_from_snapshot(library, current, None, None)
            self.assertNotIn(mod, pending)

    def test_pending_includes_a_disabled_mod(self) -> None:
        """A DISABLED_ Mod is still described; only the profile skips it."""
        with tempfile.TemporaryDirectory() as tmp:
            library = make_library(Path(tmp))
            disabled = make_mod(library.root, "character/lily/DISABLED_Beta")
            current = snapshot(library)
            pending = _pending_from_snapshot(library, current, None, None)
            self.assertIn(disabled, pending)

    def test_newer_format_description_is_pending(self) -> None:
        """A newer build's description (format 120) is unreadable for the runtime."""
        with tempfile.TemporaryDirectory() as tmp:
            library = make_library(Path(tmp))
            mod = make_mod(library.root, "character/lily/Gamma")
            (mod / "overtone.mod.toml").write_text(
                'format = 120\nid = "aaa"\n', encoding="utf-8"
            )
            current = snapshot(library)
            first = _pending_from_snapshot(library, current, None, None)
            self.assertIn(mod, first)
            # A rewritten 82 description makes it described and the snapshot
            # difference visible (identity change triggers the profile sync).
            (mod / "overtone.mod.toml").write_text(
                'format = 97\nid = "aaa"\n', encoding="utf-8"
            )
            second = snapshot(library)
            added, removed, changed = diff(current, second)
            self.assertEqual((added, removed), ([], []))
            self.assertEqual(changed, ["Gamma"])
            self.assertNotIn(
                mod, _pending_from_snapshot(library, second, first, None)
            )

    def test_older_format_description_is_pending(self) -> None:
        """A 26.1114 description (format 43) is refused by the 26.1223.0 runtime."""
        with tempfile.TemporaryDirectory() as tmp:
            library = make_library(Path(tmp))
            mod = make_mod(library.root, "character/lily/Gamma")
            (mod / "overtone.mod.toml").write_text(
                'format = 43\nid = "aaa"\n', encoding="utf-8"
            )
            current = snapshot(library)
            pending = _pending_from_snapshot(library, current, None, None)
            self.assertIn(mod, pending)

    def test_described_disabled_mod_is_not_pending(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            library = make_library(Path(tmp))
            disabled = make_mod(library.root, "character/lily/DISABLED_Beta")
            (disabled / "overtone.mod.toml").write_text(
                'format = 97\nid = "aaa"\n', encoding="utf-8"
            )
            current = snapshot(library)
            pending = _pending_from_snapshot(library, current, None, None)
            self.assertNotIn(disabled, pending)

    def test_snapshot_diff_new_removed_changed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            library = make_library(Path(tmp))
            mod = make_mod(library.root, "character/lily/Alpha")
            first = snapshot(library)
            self.assertIsNotNone(first)
            added, removed, changed = diff(None, first)
            self.assertEqual(added, ["Alpha"])

            # A description appearing counts as a change.
            (mod / "overtone.mod.toml").write_text('id = "aaa"\n', encoding="utf-8")
            # Windows 的文件时间戳按系统时钟 tick 更新，创建文件和上一次
            # 目录写入落在同一 tick 时 mtime 看起来没变，快照因此相等。
            # 显式把目录 mtime 往前推一秒，避免这条测试偶发失败。
            moment = mod.stat().st_mtime_ns
            os.utime(mod, ns=(moment, moment + 1_000_000_000))
            second = snapshot(library)
            self.assertIsNotNone(second)
            added, removed, changed = diff(first, second)
            self.assertEqual((added, removed), ([], []))
            self.assertEqual(changed, ["Alpha"])

            # Removing the folder is a deletion.
            (mod / "mod.ini").unlink()
            (mod / "overtone.mod.toml").unlink()
            mod.rmdir()
            third = snapshot(library)
            self.assertIsNotNone(third)
            added, removed, changed = diff(second, third)
            self.assertEqual(removed, ["Alpha"])

    def test_pending_restores_a_quarantined_readable_description(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            library = make_library(Path(tmp))
            mod = library.root / "character" / "anna" / "Native"
            mod.mkdir(parents=True)
            (mod / "model.glb").write_bytes(b"glTF")
            (mod / ".JASM_ModConfig.json").write_text("{}", encoding="utf-8")
            backup = mod / "overtone.mod.toml.newer-20261224-143907.bak"
            backup.write_text('format = 92\nid = "aaa"\n', encoding="utf-8")
            current = snapshot(library)
            pending = _pending_from_snapshot(library, current, None, None)
            self.assertIn(mod, pending)
            self.assertTrue((mod / "overtone.mod.toml").is_file())
            self.assertFalse(backup.exists())

    def test_missing_library_returns_none(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            library = OvertoneModLibrary(Path(tmp) / "gone")
            self.assertIsNone(snapshot(library))


class VaultTests(unittest.TestCase):
    def test_vault_restores_description_jasm_wiped(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            library = make_library(base)
            mod = make_mod(library.root, "character/lily/Alpha")
            (mod / "overtone.mod.toml").write_text('id = "aaa"\n', encoding="utf-8")
            cache = base / "cache"
            vault_pass(cache, library)

            (mod / "overtone.mod.toml").unlink()
            restored = vault_pass(cache, library)
            self.assertEqual(restored, 1)
            self.assertTrue((mod / "overtone.mod.toml").is_file())


class SelfCommandTests(unittest.TestCase):
    def test_frozen_argv0_wins_over_bundled_python(self) -> None:
        import sys
        import tempfile
        from unittest import mock

        from wuwa_dx12_launcher.core.overtone_bridge import _self_command

        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "WuWaLauncher-Standard.exe"
            exe.write_bytes(b"MZ")
            # Nuitka standalone: sys.executable is the bundled python.exe,
            # sys.argv[0] is the launcher exe.
            with mock.patch.object(sys, "argv", [str(exe)]), mock.patch.object(
                sys, "executable", str(Path(tmp) / "python.exe")
            ):
                command = _self_command()
        self.assertEqual(command, [str(exe.resolve())])

    def test_source_python_keeps_run_py(self) -> None:
        import sys
        from unittest import mock

        from wuwa_dx12_launcher.core.overtone_bridge import _self_command

        with mock.patch.object(sys, "argv", ["run.py"]), mock.patch.object(
            sys, "executable", r"C:\Python312\python.exe"
        ):
            command = _self_command()
        self.assertEqual(len(command), 2)
        self.assertTrue(command[0].lower().endswith("python.exe"))
        self.assertTrue(command[1].lower().endswith("run.py"))


class AttachTests(unittest.TestCase):
    def test_toolhelp_lists_this_process(self) -> None:
        import os

        processes = _toolhelp_processes()
        self.assertGreater(len(processes), 10)
        self.assertIn(os.getpid(), processes)

    def test_find_game_pid_is_zero_without_the_game(self) -> None:
        pid = _find_game_pid()
        if pid:
            self.skipTest("a real game is running")
        self.assertEqual(pid, 0)


class ProcessTests(unittest.TestCase):
    def test_overtone_state_write_is_not_a_profile_change(self) -> None:
        """Switching a part in Home bumps .overtone mtimes, not the prefixes."""
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            library = make_library(base)
            mod = make_mod(library.root, "character/lily/DISABLED_Beta")
            (mod / "overtone.mod.toml").write_text(
                'format = 97\nid = "aaa"\n', encoding="utf-8"
            )
            profile = library.root / "overtone.profile.toml"
            selection = (
                'version = 2\nserial  = 5\n\n[drawn]\nselected = [\n'
                '  { id = "aaa", was = "character/lily/DISABLED_Beta" },\n]\n'
            )
            profile.write_text(selection, encoding="utf-8")
            previous = snapshot(library)

            state = mod / ".overtone"
            state.mkdir()
            (state / "state.toml").write_text("x = 1\n", encoding="utf-8")
            current = snapshot(library)
            report = _process(
                library,
                current,
                previous,
                BridgeOptions(library=library.root),
                base / "overtone-intake.json",
                base / "cache",
                str(base / "game"),
            )

            self.assertFalse(report.profile_written)
            self.assertEqual(profile.read_text(encoding="utf-8"), selection)


class DescribeRetryTests(unittest.TestCase):
    def _library(self, base: Path):
        library = make_library(base)
        mod = make_mod(library.root, "character/lily/Alpha")
        return library, mod

    def test_retries_with_hidden_game_after_a_failed_describe(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            library, mod = self._library(base)
            runner = mock.Mock()
            runner.game_pid = 123
            runner.hide_game = False
            reports = [
                SimpleNamespace(described=[], error="DevTools 页面未就绪", drops=None),
                SimpleNamespace(described=[str(mod)], error="", drops=1),
            ]
            with mock.patch(
                "wuwa_dx12_launcher.core.overtone_bridge.find_timbre",
                return_value=base / "timbre.exe",
            ), mock.patch(
                "wuwa_dx12_launcher.core.overtone_shadow.shadow_intake",
                side_effect=reports,
            ) as intake:
                described, error, report = describe_new_mods(
                    library,
                    [mod],
                    BridgeOptions(library=library.root),
                    str(base / "game"),
                    runner=runner,
                )
            self.assertEqual(intake.call_count, 2)
            self.assertTrue(runner.hide_game)
            self.assertEqual(described, [str(mod)])
            self.assertEqual(error, "")

    def test_zero_drops_does_not_hide_the_game(self) -> None:
        """A Mod with no root ini is structural; hiding cannot help it."""
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            library, mod = self._library(base)
            runner = mock.Mock()
            runner.game_pid = 123
            runner.hide_game = False
            report = SimpleNamespace(
                described=[], error="Timbre 没有把 Mod 当作新入库项", drops=0
            )
            with mock.patch(
                "wuwa_dx12_launcher.core.overtone_bridge.find_timbre",
                return_value=base / "timbre.exe",
            ), mock.patch(
                "wuwa_dx12_launcher.core.overtone_shadow.shadow_intake",
                return_value=report,
            ) as intake:
                described, error, _ = describe_new_mods(
                    library,
                    [mod],
                    BridgeOptions(library=library.root),
                    str(base / "game"),
                    runner=runner,
                )
            self.assertEqual(intake.call_count, 1)
            self.assertFalse(runner.hide_game)
            self.assertEqual(described, [])
            self.assertIn("新入库项", error)


class ReloadVerifyTests(unittest.TestCase):
    def test_reload_is_seen_from_the_log(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            library = make_library(base)
            log = base / "overtone.log"
            log.write_text(
                "12:00:00 INFO library 15 mods drawn | event=load serial=2\n",
                encoding="utf-8",
            )
            with mock.patch(
                "wuwa_dx12_launcher.core.overtone_mode.overtone_log_path",
                return_value=log,
            ):
                self.assertEqual(
                    _verify_reload(library, 2, 0, timeout=0.2), "seen"
                )
            self.assertIn("serial  = 1", library.profile.read_text(encoding="utf-8"))

    def test_missing_load_touches_the_profile_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            library = make_library(base)
            log = base / "overtone.log"
            log.write_text("", encoding="utf-8")
            with mock.patch(
                "wuwa_dx12_launcher.core.overtone_mode.overtone_log_path",
                return_value=log,
            ):
                result = _verify_reload(library, 2, 0, timeout=0.15)
            self.assertEqual(result, "not_reloaded")
            # The forced touch still asked the runtime to read the library.
            self.assertIn("serial  = 2", library.profile.read_text(encoding="utf-8"))

    def test_no_log_is_unavailable_and_does_not_touch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            library = make_library(Path(tmp))
            self.assertEqual(
                _verify_reload(library, 2, -1, timeout=0.1), "unavailable"
            )
            self.assertIn("serial  = 1", library.profile.read_text(encoding="utf-8"))


class OptionsTests(unittest.TestCase):
    def test_interval_is_clamped(self) -> None:
        options = BridgeOptions(library=Path("."), interval_ms=1)
        self.assertEqual(options.interval(), 0.2)
        options.interval_ms = 10_000
        self.assertEqual(options.interval(), 2.0)


if __name__ == "__main__":
    unittest.main()
