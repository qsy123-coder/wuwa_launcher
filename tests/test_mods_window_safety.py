from __future__ import annotations

import unittest
from unittest import mock

from wuwa_dx12_launcher.gui.mods_window import ModsWindow


class _FakeWindow:
    """Enough surface to exercise ModsWindow's post-destroy guards."""

    _alive = ModsWindow._alive
    _post = ModsWindow._post
    _set_busy = ModsWindow._set_busy
    _failed = ModsWindow._failed

    def __init__(self, alive: bool = True) -> None:
        self.alive = alive
        self._busy = False
        self._log = mock.Mock()
        self.banner = mock.Mock()
        self.buttons = [mock.Mock(), mock.Mock()]
        self.scheduled: list = []

    def winfo_exists(self) -> bool:
        return self.alive

    def after(self, _delay: int, callback) -> None:
        self.scheduled.append(callback)


class ModsWindowDestroySafetyTests(unittest.TestCase):
    def test_post_callback_skipped_after_window_destroyed(self) -> None:
        window = _FakeWindow(alive=True)
        called = []
        window._post(lambda: called.append("ran"))
        self.assertEqual(len(window.scheduled), 1)
        window.alive = False  # user closed the window before Tk ran the callback
        window.scheduled[0]()
        self.assertEqual(called, [])

    def test_post_does_not_schedule_when_already_destroyed(self) -> None:
        window = _FakeWindow(alive=False)
        window._post(lambda: None)
        self.assertEqual(window.scheduled, [])

    def test_set_busy_and_failed_noop_after_destroyed(self) -> None:
        window = _FakeWindow(alive=False)
        window._set_busy(False)
        for button in window.buttons:
            button.configure.assert_not_called()
        window._failed(RuntimeError("boom"))
        window.banner.configure.assert_not_called()
        window._log.error.assert_called_once()

    def test_failed_still_reports_error_while_alive(self) -> None:
        window = _FakeWindow(alive=True)
        with mock.patch(
            "wuwa_dx12_launcher.gui.mods_window.show_error"
        ) as show_error:
            window._failed(RuntimeError("boom"))
        self.assertFalse(window._busy)
        window.banner.configure.assert_called_once()
        show_error.assert_called_once()


if __name__ == "__main__":
    unittest.main()
