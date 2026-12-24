from __future__ import annotations

import sys
import unittest
from types import SimpleNamespace
from unittest import mock

from wuwa_dx12_launcher.core import drop_target
from wuwa_dx12_launcher.core.drop_target import WM_DROPFILES, DropTarget


class _FakeWidget:
    def __init__(self, alive: bool = True) -> None:
        self.alive = alive
        self.scheduled: list[tuple[int, object]] = []

    def after(self, delay: int, callback) -> None:
        self.scheduled.append((delay, callback))

    def winfo_exists(self) -> bool:
        return self.alive

    def winfo_toplevel(self):
        return self

    def winfo_id(self) -> int:
        return 100


def _make_target(alive: bool = True):
    widget = _FakeWidget(alive=alive)
    callback = mock.Mock()
    user32 = mock.Mock()
    user32.SetWindowLongPtrW.return_value = 999
    user32.GetParent.return_value = 12345
    shell32 = mock.Mock()
    with (
        mock.patch.object(drop_target, "_user32", return_value=user32),
        mock.patch.object(drop_target, "_shell32", return_value=shell32),
        mock.patch.object(drop_target, "_toplevel_hwnd", return_value=12345),
    ):
        target = DropTarget(widget, callback)
    return target, widget, callback


@unittest.skipUnless(sys.platform == "win32", "Windows-only drop target")
class DropTargetTests(unittest.TestCase):
    def test_enable_schedules_recheck_and_poll(self) -> None:
        target, widget, _callback = _make_target()
        delays = [delay for delay, _cb in widget.scheduled]
        self.assertIn(DropTarget._POLL_MS, delays)
        self.assertIn(50, delays)
        self.assertEqual(target.hwnd, 12345)

    def test_wndproc_only_queues_and_never_calls_tk(self) -> None:
        target, widget, callback = _make_target()
        before = len(widget.scheduled)
        paths = [r"C:\mods\demo.zip"]
        with (
            mock.patch.object(drop_target, "query_drop_paths", return_value=paths),
            mock.patch.object(drop_target, "_shell32", return_value=mock.Mock()),
        ):
            result = target._window_proc(12345, WM_DROPFILES, 77, 0)
        self.assertEqual(result, 0)
        self.assertEqual(target._pending, [paths])
        # Nothing was scheduled into Tk from inside the ctypes callback.
        self.assertEqual(len(widget.scheduled), before)
        callback.assert_not_called()

    def test_poll_drains_queue_and_reschedules(self) -> None:
        target, widget, callback = _make_target()
        target._pending.append(["C:/a.zip"])
        target._pending.append(["C:/b.zip"])
        target._poll()
        self.assertEqual(
            callback.call_args_list,
            [mock.call(["C:/a.zip"]), mock.call(["C:/b.zip"])],
        )
        self.assertEqual(target._pending, [])
        self.assertEqual(widget.scheduled[-1][0], DropTarget._POLL_MS)

    def test_poll_skips_after_destroyed(self) -> None:
        target, widget, callback = _make_target(alive=False)
        target._pending.append(["C:/a.zip"])
        target._poll()
        callback.assert_not_called()
        self.assertEqual(target._pending, [["C:/a.zip"]])


if __name__ == "__main__":
    unittest.main()
