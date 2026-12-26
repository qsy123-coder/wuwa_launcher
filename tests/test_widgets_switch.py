from __future__ import annotations

import unittest
from types import SimpleNamespace

from wuwa_dx12_launcher.gui import theme as T
from wuwa_dx12_launcher.gui.widgets import FlatSwitch


class _FakeVar:
    def __init__(self, value: bool = False) -> None:
        self.value = bool(value)

    def get(self) -> bool:
        return self.value

    def set(self, value: bool) -> None:
        self.value = bool(value)


class FlatSwitchCanvasTests(unittest.TestCase):
    def _switch(self, value: bool = False) -> FlatSwitch:
        switch = object.__new__(FlatSwitch)
        switch._var = _FakeVar(value)
        switch._command = None
        switch._fg_color = T.WHITE
        switch._border_color = T.BLACK
        switch._border_width = T.BORDER_W
        switch._state = "normal"
        switch._hover = False
        switch.winfo_width = lambda: 44
        switch.winfo_height = lambda: 24
        switch._track_cfg = {}
        switch._knob_cfg = {}
        switch._track_coords = None
        switch._knob_coords = None
        switch.coords = lambda item, *args: setattr(
            switch,
            "_track_coords" if item == "track" else "_knob_coords",
            args,
        )
        switch.itemconfigure = lambda item, **kwargs: (
            switch._track_cfg.update(kwargs)
            if item == "track"
            else switch._knob_cfg.update(kwargs)
        )
        switch._track_item = "track"
        switch._knob_item = "knob"
        return switch

    def test_off_and_on_redraw_track_and_knob(self) -> None:
        switch = self._switch(False)
        FlatSwitch._refresh(switch)
        self.assertEqual(switch._track_cfg["fill"], T.WHITE)
        self.assertEqual(switch._knob_cfg["fill"], T.BLACK)
        off_x = switch._knob_coords
        switch._var.set(True)
        FlatSwitch._refresh(switch)
        self.assertEqual(switch._track_cfg["fill"], T.BLACK)
        self.assertEqual(switch._knob_cfg["fill"], T.WHITE)
        self.assertNotEqual(switch._knob_coords, off_x)

    def test_toggle_flips_variable_and_calls_command(self) -> None:
        switch = self._switch(False)
        calls = []
        switch._command = lambda: calls.append("cmd")
        switch._refresh = lambda: None
        FlatSwitch._toggle(switch)
        self.assertTrue(switch._var.get())
        self.assertEqual(calls, ["cmd"])
        FlatSwitch._toggle(switch)
        self.assertFalse(switch._var.get())
        self.assertEqual(len(calls), 2)

    def test_disabled_switch_ignores_toggle(self) -> None:
        switch = self._switch(False)
        switch._state = "disabled"
        calls = []
        switch._command = lambda: calls.append("cmd")
        switch._refresh = lambda: None
        FlatSwitch._toggle(switch)
        self.assertFalse(switch._var.get())
        self.assertEqual(calls, [])

    def test_hover_uses_pink_border(self) -> None:
        switch = self._switch(False)
        switch._hover = True
        FlatSwitch._refresh(switch)
        self.assertEqual(switch._track_cfg["outline"], T.PINK)
        FlatSwitch._on_leave(switch)
        self.assertFalse(switch._hover)
        FlatSwitch._refresh(switch)
        self.assertEqual(switch._track_cfg["outline"], T.BLACK)


if __name__ == "__main__":
    unittest.main()
