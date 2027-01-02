from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from wuwa_dx12_launcher.core import timbre_window


class ExStyleTests(unittest.TestCase):
    def test_hidden_style_is_toolwindow_without_appwindow(self) -> None:
        style = timbre_window.WS_EX_APPWINDOW | 0x00000004
        hidden = timbre_window.hidden_exstyle(style)
        self.assertTrue(hidden & timbre_window.WS_EX_TOOLWINDOW)
        self.assertFalse(hidden & timbre_window.WS_EX_APPWINDOW)
        # Unrelated bits survive so the window keeps its other behaviour.
        self.assertTrue(hidden & 0x00000004)

    def test_reapplying_is_stable(self) -> None:
        once = timbre_window.hidden_exstyle(0)
        self.assertEqual(timbre_window.hidden_exstyle(once), once)


class TargetPidTests(unittest.TestCase):
    def test_includes_the_root_process(self) -> None:
        pids = timbre_window.target_pids(os.getpid(), include_same_exe=False)
        self.assertIn(os.getpid(), pids)

    def test_zero_pid_is_harmless(self) -> None:
        self.assertEqual(timbre_window.target_pids(0, include_same_exe=False), set())


class IsolatedWebviewTests(unittest.TestCase):
    def test_private_folder_sits_under_launcher_subdir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = timbre_window.isolated_webview_folder(tmp)
            self.assertTrue(folder.is_dir())
            self.assertEqual(
                folder, Path(tmp) / "WuWaLauncher" / "timbre-webview"
            )
            self.assertNotIn("com.timbre.app", str(folder))

    def test_custom_name_keeps_separate_profiles(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            one = timbre_window.isolated_webview_folder(tmp)
            two = timbre_window.isolated_webview_folder(
                tmp, "timbre-import-webview"
            )
            self.assertNotEqual(one, two)
            self.assertTrue(one.is_dir() and two.is_dir())

    def test_all_timbre_guard_can_skip_preexisting_pids(self) -> None:
        guard = timbre_window.TimbreWindowGuard.all_timbre(
            max_seconds=12.0, exclude_pids={123}
        )
        self.assertTrue(guard.any_timbre)
        self.assertEqual(guard.exclude_pids, {123})


if __name__ == "__main__":
    unittest.main()
