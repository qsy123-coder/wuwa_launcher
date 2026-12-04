from __future__ import annotations

import os
import unittest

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


if __name__ == "__main__":
    unittest.main()
