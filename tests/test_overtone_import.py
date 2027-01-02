from __future__ import annotations

import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from wuwa_dx12_launcher.core import overtone_import
from wuwa_dx12_launcher.core.overtone_import import (
    IntakeReport,
    find_timbre,
    intake_log_markers,
    mark_intake_result,
    mod_fingerprint,
    pending_undescribed,
    timbre_is_pinned,
    undescribed_mods,
)


def add_mod(root: Path, relative: str, converted: bool) -> Path:
    path = root / relative
    path.mkdir(parents=True)
    (path / ".JASM_ModConfig.json").write_text("{}", encoding="utf-8")
    if converted:
        (path / "overtone.mod.toml").write_text(
            'format = 98\nid = "x"\nname = "x"\nobject = "lily"\n',
            encoding="utf-8",
        )
    return path


class UndescribedTests(unittest.TestCase):
    def test_lists_only_unconverted_mod_roots(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Mods"
            root.mkdir()
            add_mod(root, "character/lily/Alpha", converted=True)
            beta = add_mod(root, "character/hsin/Beta", converted=False)
            gamma = add_mod(root, "character/others/Gamma", converted=False)
            names = {path.name for path in undescribed_mods(root)}
            self.assertEqual(names, {"Beta", "Gamma"})
            self.assertIn(beta, undescribed_mods(root))
            self.assertIn(gamma, undescribed_mods(root))

    def test_quarantined_readable_description_is_restored_and_pending(self) -> None:
        """A native Mod with only ``*.newer-*.bak`` is restored before pending."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Mods"
            root.mkdir()
            mod = root / "character" / "anna" / "Native"
            mod.mkdir(parents=True)
            (mod / "model.glb").write_bytes(b"glTF")
            backup = mod / "overtone.mod.toml.newer-20261224-143907.bak"
            backup.write_text('format = 92\nid = "x"\n', encoding="utf-8")
            pending = pending_undescribed(root, None)
            self.assertIn(mod, pending)
            self.assertTrue((mod / "overtone.mod.toml").is_file())
            self.assertFalse(backup.exists())

    def test_converted_copies_inside_overtone_are_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Mods"
            root.mkdir()
            add_mod(root, "character/lily/Alpha", converted=True)
            # A converted mod also carries .overtone/base/overtone.mod.toml;
            # the walker must stop at the mod root and not report it again.
            base = root / "character/lily/Alpha/.overtone/base"
            base.mkdir(parents=True)
            (base / "overtone.mod.toml").write_text('id = "x"\n', encoding="utf-8")
            self.assertEqual(undescribed_mods(root), [])


class CustomIniTests(unittest.TestCase):
    """3DMigoto loads every *.ini, so mod.ini is not the only valid name."""

    def test_custom_ini_name_is_an_undescribed_mod(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Mods"
            root.mkdir()
            mod = root / "爱弥斯-星光狐 by Ceeji（567890pz左切换）"
            mod.mkdir()
            (mod / "爱弥斯.ini").write_text(
                "[TextureOverrideAemeath]\n", encoding="utf-8"
            )
            self.assertIn(mod, undescribed_mods(root))
            self.assertIn(mod, pending_undescribed(root, None))

    def test_desktop_ini_alone_is_not_a_mod(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Mods"
            root.mkdir()
            folder = root / "notes"
            folder.mkdir()
            (folder / "desktop.ini").write_text("", encoding="utf-8")
            self.assertEqual(undescribed_mods(root), [])
            self.assertEqual(pending_undescribed(root, None), [])

    def test_converted_custom_ini_mod_is_not_pending(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Mods"
            root.mkdir()
            mod = root / "Alpha"
            mod.mkdir()
            (mod / "Alpha.ini").write_text("[TextureOverrideA]\n", encoding="utf-8")
            (mod / "overtone.mod.toml").write_text(
                'format = 98\nid = "x"\n', encoding="utf-8"
            )
            self.assertEqual(undescribed_mods(root), [])

    def test_old_format_description_is_pending_again(self) -> None:
        """A 26.1114 description (format 43) is refused by the 26.1223.0 runtime."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Mods"
            root.mkdir()
            old = add_mod(root, "character/lily/Old", converted=False)
            (old / "overtone.mod.toml").write_text(
                'format = 43\nid = "x"\n', encoding="utf-8"
            )
            new = add_mod(root, "character/lily/New", converted=True)
            self.assertEqual(undescribed_mods(root), [old])
            self.assertEqual(pending_undescribed(root, None), [old])
            self.assertNotIn(new, undescribed_mods(root))


class NewerBuildMetadataTests(unittest.TestCase):
    """A newer self-updated Timbre rewrites the library to a newer format."""

    def test_newer_format_description_needs_timbre_again(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Mods"
            root.mkdir()
            newer = add_mod(root, "character/lily/Newer", converted=False)
            (newer / "overtone.mod.toml").write_text(
                'format = 120\nid = "x"\n', encoding="utf-8"
            )
            self.assertIn(newer, undescribed_mods(root))
            self.assertEqual(pending_undescribed(root, None), [newer])

    def _newer_library(self, root: Path) -> None:
        mod = add_mod(root, "character/lily/Newer", converted=False)
        (mod / "overtone.mod.toml").write_text(
            'format = 120\nid = "x"\n', encoding="utf-8"
        )
        base = mod / ".overtone" / "base"
        base.mkdir(parents=True)
        (base / "overtone.mod.toml").write_text(
            'format = 120\nid = "x"\n', encoding="utf-8"
        )
        (mod / ".overtone" / "import.toml").write_text(
            "version = 10\nderive  = 600\n", encoding="utf-8"
        )
        add_mod(root, "character/lily/Good", converted=True)
        marker = root / ".overtone" / "library.toml"
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(
            "description = 120\nderive = 600\n", encoding="utf-8"
        )

    def test_quarantine_moves_newer_metadata_and_unblocks_marker(self) -> None:
        from wuwa_dx12_launcher.core.overtone_mods import (
            normalize_library_marker,
            quarantine_newer_metadata,
            restore_quarantined,
        )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Mods"
            root.mkdir()
            self._newer_library(root)
            moved = quarantine_newer_metadata(root)
            # Root description, .overtone/base copy and the derive-600 state.
            self.assertEqual(len(moved), 3)
            for origin, backup in moved:
                self.assertFalse(origin.exists())
                self.assertTrue(backup.is_file())
                self.assertIn(".newer-", backup.name)
            # Current-format (98) descriptions are untouched.
            self.assertTrue(
                (root / "character/lily/Good/overtone.mod.toml").is_file()
            )
            # With the newer data gone the marker can be lowered, which is
            # what makes Timbre take the library in again.
            self.assertIn(
                "description", normalize_library_marker(root)
            )
            marker = (root / ".overtone" / "library.toml").read_text(
                encoding="utf-8"
            )
            self.assertIn("description = 98", marker)
            self.assertIn("derive = 506", marker)
            # A failed Timbre start puts everything back.
            self.assertEqual(restore_quarantined(moved), 3)
            for origin, backup in moved:
                self.assertTrue(origin.is_file())
                self.assertFalse(backup.exists())


class TimbrePinTests(unittest.TestCase):
    def test_detects_the_updater_disable_patch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pinned = Path(tmp) / "pinned.exe"
            pinned.write_bytes(b"MZ" + b"\x00" * 1024 + b"overtone-disabled")
            self.assertTrue(timbre_is_pinned(pinned))
            official = Path(tmp) / "official.exe"
            official.write_bytes(b"MZ" + b"\x00" * 1024 + b"overtone-releases")
            self.assertFalse(timbre_is_pinned(official))
            self.assertFalse(timbre_is_pinned(Path(tmp) / "missing.exe"))


class IntakeLockTests(unittest.TestCase):
    def test_second_intake_is_refused_while_locked(self) -> None:
        from wuwa_dx12_launcher.core import overtone_import as oi

        with oi._INTAKE_LOCK:
            report = oi.run_intake(None)
        self.assertIn("另一个", report.error)
        self.assertFalse(report.started)

    def test_wait_blocks_until_the_lock_is_released(self) -> None:
        from wuwa_dx12_launcher.core import overtone_import as oi

        started = threading.Event()
        release = threading.Event()

        def holder() -> None:
            with oi._INTAKE_LOCK:
                started.set()
                release.wait(2.0)

        thread = threading.Thread(target=holder)
        thread.start()
        self.assertTrue(started.wait(1.0))
        calls: list[int] = []

        def fake(*args, **kwargs):
            calls.append(1)
            return oi.IntakeReport()

        try:
            with mock.patch.object(oi, "_run_intake_locked", side_effect=fake):
                timer = threading.Timer(0.2, release.set)
                timer.start()
                report = oi.run_intake(None, wait=2.0)
                timer.join()
        finally:
            release.set()
            thread.join()
        self.assertEqual(calls, [1])
        self.assertEqual(report.error, "")


class FindTimbreTests(unittest.TestCase):
    def test_explicit_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "timbre.exe"
            exe.write_bytes(b"MZ")
            self.assertEqual(find_timbre(exe), exe)

    def test_bundled_folder(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bundle = Path(tmp) / "timbre"
            bundle.mkdir()
            exe = bundle / "timbre.exe"
            exe.write_bytes(b"MZ")
            self.assertEqual(find_timbre(None, bundle), exe)

    def test_missing_explicit_path_falls_back(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "nope.exe"
            found = find_timbre(missing)
            # Either a real install exists on this machine or none is found;
            # a missing explicit path must never be returned.
            self.assertNotEqual(found, missing)


class IntakeLogTests(unittest.TestCase):
    def test_install_took_line_is_not_the_intake_result(self) -> None:
        """The install line's "took the library" stopped Timbre too early."""
        chunk = (
            "18:26:07:212 INFO  install  wuwa: took the library Overtone "
            "draws, D:\\XXMI\\WWMI\\Mods\n"
            "18:26:08:120 INFO  intake   taking in D:\\XXMI\\WWMI\\Mods "
            "(organizing: true)\n"
        )
        taking, took, described = intake_log_markers(chunk)
        self.assertTrue(taking)
        self.assertFalse(took)
        self.assertFalse(described)

    def test_intake_result_and_describe_summary(self) -> None:
        chunk = (
            "18:26:37:247 INFO  intake   took 50 drops in: 46 described, "
            "0 made native, 0 filed, 4 left where they are, 0 not described "
            "| ms=12000\n"
            "18:26:37:279 INFO  describe 0 described, 3 already, 1 refused "
            "(1 busy) | ms=1157\n"
        )
        taking, took, described = intake_log_markers(chunk)
        self.assertFalse(taking)
        self.assertTrue(took)
        self.assertTrue(described)


class IntakeStateTests(unittest.TestCase):
    def test_shadow_batch_does_not_mark_mods_it_never_staged(self) -> None:
        """The bridge stages one batch; every other Mod must stay pending.

        The old whole-library write recorded a Mod the shadow run never saw
        as "Timbre cannot describe it".  The next game-closed import then saw
        nothing pending, so those Mods were never described and never reached
        Home.
        """
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Mods"
            root.mkdir()
            alpha = add_mod(root, "character/lily/Alpha", converted=False)
            disabled = add_mod(
                root, "character/lily/DISABLED_Beta", converted=False
            )
            state = Path(tmp) / "overtone-intake.json"
            # Only Alpha went through the shadow Timbre; neither got a toml.
            mark_intake_result(root, state, [alpha, disabled], attempted=[alpha])
            self.assertEqual(
                [path.name for path in pending_undescribed(root, state)],
                ["DISABLED_Beta"],
            )

    def test_batch_mark_keeps_earlier_verdicts_for_other_mods(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Mods"
            root.mkdir()
            alpha = add_mod(root, "character/lily/Alpha", converted=False)
            helper = add_mod(root, "character/others/FX", converted=False)
            state = Path(tmp) / "overtone-intake.json"
            mark_intake_result(root, state, [alpha, helper])
            self.assertEqual(pending_undescribed(root, state), [])
            # A later shadow batch touches Alpha only; the helper's verdict
            # (Timbre cannot describe it) must survive the rewrite.
            mark_intake_result(root, state, [alpha, helper], attempted=[alpha])
            self.assertEqual(pending_undescribed(root, state), [])
            # A new revision of the helper is pending again.
            (helper / ".JASM_ModConfig.json").write_text(
                '{"x": 1}', encoding="utf-8"
            )
            self.assertEqual(
                [path.name for path in pending_undescribed(root, state)],
                ["FX"],
            )

    def test_legacy_state_forgets_disabled_mods_once(self) -> None:
        """Files written by the old whole-library mark get one clean retry."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Mods"
            root.mkdir()
            disabled = add_mod(
                root, "character/lily/DISABLED_Beta", converted=False
            )
            state = Path(tmp) / "overtone-intake.json"
            state.write_text(
                json.dumps(
                    {
                        "tried": {
                            "character/lily/DISABLED_Beta": mod_fingerprint(
                                disabled
                            )
                        }
                    }
                ),
                encoding="utf-8",
            )
            self.assertEqual(pending_undescribed(root, state), [disabled])
            # Any save upgrades the schema; a genuine failure then sticks.
            mark_intake_result(root, state, [disabled])
            self.assertEqual(pending_undescribed(root, state), [])
            saved = json.loads(state.read_text(encoding="utf-8"))
            self.assertEqual(saved["version"], 2)

    def test_helper_mod_is_not_retried_until_it_changes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Mods"
            root.mkdir()
            beta = add_mod(root, "character/lily/Beta", converted=False)
            state = Path(tmp) / "overtone-intake.json"
            self.assertEqual([path.name for path in pending_undescribed(root, state)], ["Beta"])
            mark_intake_result(root, state, [beta])
            self.assertEqual(pending_undescribed(root, state), [])
            # An update/reinstall changes the folder's newest mtime or count.
            (beta / "mod.ini").write_text("[TextureOverride]\n", encoding="utf-8")
            self.assertEqual(
                [path.name for path in pending_undescribed(root, state)], ["Beta"]
            )


class ReportTests(unittest.TestCase):
    def test_summary_counts(self) -> None:
        report = IntakeReport(
            before_converted=6,
            after_converted=9,
            newly_described=["character/lily/New"],
            after_undescribed=["character/others/FX"],
        )
        text = report.summary()
        self.assertIn("已导入 1 个 Mod", text)
        self.assertIn("6 → 9", text)
        self.assertIn("仍有 1 个 Timbre 未描述", text)

    def test_error_summary(self) -> None:
        self.assertIn("未找到", IntakeReport(error="未找到 timbre.exe").summary())


class ScopedStopTests(unittest.TestCase):
    def test_stop_timbre_only_matches_selected_executable(self) -> None:
        ours = mock.Mock()
        ours.exe.return_value = r"C:\pkg\payload\timbre\timbre.exe"
        official = mock.Mock()
        official.exe.return_value = r"C:\Program Files\Timbre\timbre.exe"
        with mock.patch.object(
            overtone_import, "timbre_processes", return_value=[ours, official]
        ):
            matched = overtone_import._timbre_matching(
                r"C:\pkg\payload\timbre\timbre.exe"
            )
        self.assertEqual(matched, [ours])

    def test_stop_timbre_without_exe_touches_nothing(self) -> None:
        with mock.patch.object(
            overtone_import, "timbre_processes"
        ) as processes:
            overtone_import._stop_timbre()
        processes.assert_not_called()

    def test_start_timbre_gets_private_webview_folder(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "timbre.exe"
            log.write_bytes(b"MZ")
            proc = mock.Mock(pid=42)
            with (
                mock.patch.dict(
                    "os.environ", {"LOCALAPPDATA": tmp}, clear=False
                ),
                mock.patch.object(
                    overtone_import.subprocess, "STARTUPINFO",
                    return_value=mock.Mock(dwFlags=0, wShowWindow=0),
                ),
                mock.patch.object(
                    overtone_import.subprocess, "Popen", return_value=proc
                ) as popen,
                mock.patch(
                    "wuwa_dx12_launcher.core.timbre_window.hide_timbre_windows"
                ),
            ):
                overtone_import._start_timbre(log)
            env = popen.call_args.kwargs["env"]
            self.assertEqual(
                env["WEBVIEW2_USER_DATA_FOLDER"],
                str(Path(tmp) / "WuWaLauncher" / "timbre-import-webview"),
            )


if __name__ == "__main__":
    unittest.main()
