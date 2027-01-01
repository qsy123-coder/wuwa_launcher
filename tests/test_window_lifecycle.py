from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest import mock

from wuwa_dx12_launcher.gui.app_window import AppWindow


class _Overlay:
    def __init__(self) -> None:
        self.visible = True
        self.hidden = 0
        self.captured = 0

    def hide(self) -> None:
        self.hidden += 1
        self.visible = False

    def capture_and_show(self, _window) -> bool:
        self.captured += 1
        self.visible = True
        return True


def _window() -> AppWindow:
    window = object.__new__(AppWindow)
    window._click_overlay = _Overlay()
    window._atomic_job = None
    window._modal_depth = 0
    window._minimized = False
    window._revealed = True
    window._current = "mods"
    window._resize_snapshot_job = None
    window._remap_pages_job = None
    window._fade_job = None
    window._curtain = mock.Mock(visible=True)
    window.after_idle = mock.Mock(return_value="idle")
    window.after_cancel = mock.Mock()
    window._last_window_size = (100, 100)
    window._resize_preview_active = False
    window._live_resize_active = False
    window.state = lambda: "normal"
    window.winfo_exists = lambda: True
    window.winfo_viewable = lambda: True
    window.winfo_width = lambda: 100
    window.winfo_height = lambda: 100
    window.after = lambda _delay, _cb: 1
    window.update_idletasks = lambda: None
    window.update = lambda: None
    window._schedule_resize_snapshot_refresh = mock.Mock()
    window._schedule_remap_pages = mock.Mock()
    window.stack = SimpleNamespace(
        _detached=False,
        detach_inactive=mock.Mock(),
    )
    return window


class AtomicGuardTests(unittest.TestCase):
    def test_modal_and_minimized_suppress_click_snapshot(self) -> None:
        window = _window()
        event = SimpleNamespace(widget=mock.Mock(winfo_class=lambda: "Canvas"))
        window._modal_depth = 1
        AppWindow._atomic_press(window, event)
        self.assertEqual(window._click_overlay.captured, 0)
        window._modal_depth = 0
        window._minimized = True
        AppWindow._atomic_press(window, event)
        self.assertEqual(window._click_overlay.captured, 0)

    def test_non_atomic_widget_skips_snapshot(self) -> None:
        window = _window()
        widget = mock.Mock(winfo_class=lambda: "Canvas")
        widget._atomic = False
        AppWindow._atomic_press(window, SimpleNamespace(widget=widget))
        self.assertEqual(window._click_overlay.captured, 0)
        widget._atomic = True
        AppWindow._atomic_press(window, SimpleNamespace(widget=widget))
        self.assertEqual(window._click_overlay.captured, 1)

    def test_suspend_hides_and_resume_tracks_depth(self) -> None:
        window = _window()
        AppWindow.suspend_click_overlay(window)
        self.assertEqual(window._modal_depth, 1)
        self.assertEqual(window._click_overlay.hidden, 1)
        AppWindow.suspend_click_overlay(window)
        self.assertEqual(window._modal_depth, 2)
        AppWindow.resume_click_overlay(window)
        self.assertEqual(window._modal_depth, 1)
        window._schedule_resize_snapshot_refresh.assert_not_called()
        AppWindow.resume_click_overlay(window)
        self.assertEqual(window._modal_depth, 0)
        window._schedule_resize_snapshot_refresh.assert_called_once_with(220)

    def test_settle_atomic_skips_update_when_iconic(self) -> None:
        window = _window()
        window.state = lambda: "iconic"
        window.update_idletasks = mock.Mock()
        AppWindow._settle_atomic(window)
        self.assertEqual(window._click_overlay.hidden, 1)
        window.update_idletasks.assert_not_called()


class MinimizeRestoreTests(unittest.TestCase):
    def test_unmap_keeps_widget_layout(self) -> None:
        window = _window()
        window.state = lambda: "iconic"
        AppWindow._on_window_unmap(window, SimpleNamespace(widget=window))
        self.assertTrue(window._minimized)
        window._curtain.show.assert_called_once_with(False)
        self.assertEqual(window._click_overlay.hidden, 1)
        window.stack.detach_inactive.assert_not_called()

    def test_unmap_ignored_before_reveal_or_non_iconic(self) -> None:
        window = _window()
        window._revealed = False
        window.state = lambda: "iconic"
        AppWindow._on_window_unmap(window, SimpleNamespace(widget=window))
        self.assertFalse(window._minimized)
        window = _window()
        window.state = lambda: "normal"
        AppWindow._on_window_unmap(window, SimpleNamespace(widget=window))
        self.assertFalse(window._minimized)
        window.stack.detach_inactive.assert_not_called()

    def test_map_preserves_active_page_without_remapping_hidden_tabs(self) -> None:
        window = _window()
        window._minimized = True
        window.stack._detached = True
        AppWindow._on_window_map(window, SimpleNamespace(widget=window))
        self.assertFalse(window._minimized)
        self.assertEqual(window._click_overlay.hidden, 0)
        window.stack.detach_inactive.assert_not_called()
        window._schedule_remap_pages.assert_not_called()
        window._curtain.show.assert_called_once_with(True)
        window.after_idle.assert_called_once()
        window._schedule_resize_snapshot_refresh.assert_not_called()

    def test_minimize_cancels_in_progress_fade(self):
        window = _window()
        window._minimized = True
        window._on_window_map(SimpleNamespace(widget=window))
        window.after_idle.call_args.args[0]()
        window.state = lambda: "iconic"
        window._on_window_unmap(SimpleNamespace(widget=window))
        window.after_cancel.assert_called_once_with(1)
        window._curtain.hide.assert_not_called()
        window._curtain.show.assert_called_with(False)

    def test_dialog_return_does_not_invalidate_the_whole_window(self):
        window = _window()
        window.after = mock.Mock()
        window.suspend_click_overlay()
        window.resume_click_overlay()
        window.after.assert_not_called()

    def test_map_ignored_when_not_minimized(self) -> None:
        window = _window()
        window._minimized = False
        AppWindow._on_window_map(window, SimpleNamespace(widget=window))
        window.stack.detach_inactive.assert_not_called()
        window._schedule_remap_pages.assert_not_called()

    def test_remap_and_snapshot_skip_while_minimized(self) -> None:
        window = _window()
        window._minimized = True
        window.stack._detached = True
        window.stack.remap_all = mock.Mock()
        window._remap_pages_later = AppWindow._remap_pages_later
        window._refresh_resize_snapshot = AppWindow._refresh_resize_snapshot
        window._click_overlay.capture_snapshot = mock.Mock()
        AppWindow._remap_pages_later(window)
        window.stack.remap_all.assert_not_called()
        AppWindow._refresh_resize_snapshot(window)
        window._click_overlay.capture_snapshot.assert_not_called()


if __name__ == "__main__":
    unittest.main()
