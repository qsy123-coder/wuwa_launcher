from __future__ import annotations

import os
import unittest

from wuwa_dx12_launcher.core import game_window


class HideShowTests(unittest.TestCase):
    def test_hide_and_show_a_real_window(self) -> None:
        try:
            import tkinter
        except Exception:  # pragma: no cover - no Tk in this interpreter
            self.skipTest("tkinter unavailable")
        try:
            root = tkinter.Tk()
        except Exception:  # pragma: no cover - no display
            self.skipTest("no display")
        root.title("WuWaGameWindowTest")
        root.geometry("800x500+40+40")
        try:
            root.update()
            pid = os.getpid()
            hwnd = game_window.find_game_window(pid)
            self.assertIsNotNone(hwnd)
            self.assertTrue(game_window.window_visible(hwnd))
            hidden = game_window.hide_game_window(pid)
            self.assertIsNotNone(hidden)
            self.assertFalse(game_window.window_visible(hidden))
            self.assertTrue(game_window.keep_hidden(hidden))
            game_window.show_game_window(hidden)
            self.assertTrue(game_window.window_visible(hidden))
        finally:
            root.destroy()


class MissingPidTests(unittest.TestCase):
    def test_missing_pid_is_a_noop(self) -> None:
        self.assertIsNone(game_window.find_game_window(0))
        self.assertIsNone(game_window.hide_game_window(0))
        self.assertIsNone(game_window.minimize_game_window(0))
        self.assertFalse(game_window.window_visible(0))
        self.assertFalse(game_window.keep_hidden(0))
        game_window.show_game_window(None)
        game_window.restore_game_window(None)
