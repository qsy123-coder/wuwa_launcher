from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest import mock

from wuwa_dx12_launcher.gui import theme as T
from wuwa_dx12_launcher.gui.mods_window import ModsPage


class _FakeVar:
    def __init__(self, value: bool = False) -> None:
        self.value = bool(value)
        self.set_calls: list[bool] = []

    def get(self) -> bool:
        return self.value

    def set(self, value: bool) -> None:
        self.value = bool(value)
        self.set_calls.append(self.value)


class _Label:
    def __init__(self) -> None:
        self.kwargs: dict[str, object] = {}

    def configure(self, **kwargs) -> None:
        self.kwargs.update(kwargs)


class RowUpdateTests(unittest.TestCase):
    def test_native_row_key_prefers_id_then_path(self) -> None:
        self.assertEqual(
            ModsPage._native_row_key({"id": 7, "path": "X:/a"}),
            "id:7",
        )
        self.assertEqual(
            ModsPage._native_row_key({"path": "X:/a"}),
            "path:X:/a",
        )
        self.assertEqual(
            ModsPage._native_row_key({"relative": "character/a"}),
            "relative:character/a",
        )

    def test_apply_native_row_updates_text_badge_and_switch(self) -> None:
        rowdata = {
            "name_label": _Label(),
            "detail_label": _Label(),
            "state_label": _Label(),
            "variable": _FakeVar(False),
        }
        mod = {
            "id": 1,
            "name": "Demo",
            "folder_name": "DemoFolder",
            "author": "Alice",
            "enabled": True,
        }
        ModsPage._apply_native_row(None, rowdata, mod)
        self.assertEqual(rowdata["name_label"].kwargs["text"], "Demo")
        self.assertIn("DemoFolder", rowdata["detail_label"].kwargs["text"])
        self.assertIn("Alice", rowdata["detail_label"].kwargs["text"])
        self.assertEqual(rowdata["state_label"].kwargs["text"], "已启用")
        self.assertEqual(rowdata["state_label"].kwargs["fg_color"], T.MINT)
        self.assertTrue(rowdata["variable"].get())
        self.assertEqual(rowdata["variable"].set_calls, [True])

        mod["enabled"] = False
        ModsPage._apply_native_row(None, rowdata, mod)
        self.assertEqual(rowdata["state_label"].kwargs["text"], "已停用")
        self.assertEqual(rowdata["state_label"].kwargs["fg_color"], T.BLACK)
        self.assertFalse(rowdata["variable"].get())


class _FakePage:
    _alive = ModsPage._alive
    _set_busy = ModsPage._set_busy
    _native_toggle_done = ModsPage._native_toggle_done
    _native_delete_done = ModsPage._native_delete_done
    _native_row_key = staticmethod(ModsPage._native_row_key)
    _thumb_widget_key = ModsPage._thumb_widget_key
    _apply_native_row = ModsPage._apply_native_row

    def __init__(self) -> None:
        self._busy = False
        self.banner = mock.Mock()
        self.profile_label = mock.Mock()
        self.buttons = []
        self._native_mods: list[dict[str, object]] = []
        self._native_data: dict[str, object] | None = None
        self._native_rows: dict[str, dict[str, object]] = {}
        self._thumb_widgets: dict[str, object] = {}
        self._pending_toggle = None
        self.refreshed = 0
        self.rendered = 0

    def winfo_exists(self) -> bool:
        return True

    def _render_native_list(self) -> None:
        self.rendered += 1

    def refresh(self) -> None:
        self.refreshed += 1


class IncrementalActionTests(unittest.TestCase):
    def test_toggle_done_updates_only_target_row_without_refresh(self) -> None:
        page = _FakePage()
        rowdata = {
            "key": "id:3",
            "mod": {"id": 3, "name": "Demo", "enabled": False},
            "name_label": _Label(),
            "detail_label": _Label(),
            "state_label": _Label(),
            "variable": _FakeVar(True),
        }
        page._native_rows["id:3"] = rowdata
        page._pending_toggle = {
            "key": "id:3", "mod_id": 3, "desired": True, "name": "Demo",
            "previous": False,
        }
        page._native_toggle_done(
            {"plan": {"steps": [{"mod_id": 3}]}}
        )
        self.assertTrue(rowdata["mod"]["enabled"])
        self.assertEqual(rowdata["state_label"].kwargs["text"], "已启用")
        self.assertEqual(page.refreshed, 0)
        self.assertFalse(page._busy)

    def test_delete_done_removes_only_deleted_row(self) -> None:
        page = _FakePage()
        keep = {"id": 1, "name": "Keep", "path": "X:/Keep"}
        gone = {"id": 2, "name": "Gone", "path": "X:/Gone"}
        page._native_mods = [keep, gone]
        page._native_data = {"mods": [keep, gone]}
        row = mock.Mock()
        page._native_rows["id:2"] = {"row": row, "mod": gone}
        page._thumb_widgets["path:X:/Gone"] = mock.Mock()
        page._native_delete_done(
            {"name": "Gone", "key": "id:2", "removed": 1, "mod_id": 2}
        )
        self.assertEqual([m["id"] for m in page._native_mods], [1])
        self.assertEqual(page._native_data["mods"], [keep])
        self.assertNotIn("id:2", page._native_rows)
        row.destroy.assert_called_once()
        self.assertNotIn("path:X:/Gone", page._thumb_widgets)
        self.assertEqual(page.rendered, 1)
        self.assertEqual(page.refreshed, 0)
        self.assertFalse(page._busy)


if __name__ == "__main__":
    unittest.main()
