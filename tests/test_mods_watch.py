from __future__ import annotations

import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from wuwa_dx12_launcher.core.mod_watch import (
    ModsFolderWatcher,
    mod_root_snapshot,
)
from wuwa_dx12_launcher.core.recycle import send_to_recycle_bin
from wuwa_dx12_launcher.core.timbre_service import TimbreService
from wuwa_dx12_launcher.gui.mods_window import ModsPage


def make_mod(root: Path, name: str) -> Path:
    mod = root / name
    mod.mkdir(parents=True)
    (mod / "mod.ini").write_text("[TextureOverride]\n", encoding="utf-8")
    return mod


class SnapshotTests(unittest.TestCase):
    def test_snapshot_tracks_added_and_removed_mod_folders(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(mod_root_snapshot(root), ())
            first = make_mod(root, "First")
            snap1 = mod_root_snapshot(root)
            self.assertEqual(len(snap1), 1)
            # Rewriting files inside an existing Mod does not change the roots.
            (first / "extra.txt").write_text("x", encoding="utf-8")
            self.assertEqual(mod_root_snapshot(root), snap1)
            make_mod(root / "wrapper", "Second")
            snap2 = mod_root_snapshot(root)
            self.assertEqual(len(snap2), 2)
            (first / "mod.ini").unlink()
            snap3 = mod_root_snapshot(root)
            self.assertNotEqual(snap3, snap2)
            self.assertEqual(len(snap3), 1)
            self.assertEqual(mod_root_snapshot(None), ())

    def test_watcher_reports_external_add_and_remove(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            events = threading.Event()
            calls = []

            def changed() -> None:
                calls.append(1)
                events.set()

            watcher = ModsFolderWatcher(
                lambda: root, changed, interval=0.05, settle=0.05
            )
            watcher.start()
            try:
                # Let the watcher take its initial snapshot.
                time.sleep(0.2)
                make_mod(root, "ExternalOne")
                self.assertTrue(events.wait(2.0), "add was not noticed")
                events.clear()
                (root / "ExternalOne" / "mod.ini").unlink()
                self.assertTrue(events.wait(2.0), "delete was not noticed")
            finally:
                watcher.stop()
            self.assertGreaterEqual(len(calls), 2)
            self.assertFalse(watcher.is_running)

    def test_missing_root_is_safe(self) -> None:
        watcher = ModsFolderWatcher(lambda: None, lambda: None, interval=0.05)
        watcher.start()
        time.sleep(0.1)
        watcher.stop()
        self.assertFalse(watcher.is_running)


class DeleteServiceTests(unittest.TestCase):
    def test_timbre_service_delete_mods_sends_ids(self) -> None:
        client = mock.Mock()
        client.invoke.return_value = 2
        service = TimbreService(client)
        result = service.delete_mods([3, 7])
        self.assertEqual(result, 2)
        client.invoke.assert_called_once_with(
            "delete_mods", {"ids": [3, 7]}, timeout=120.0
        )

    def test_send_to_recycle_bin_missing_path_is_false(self) -> None:
        self.assertFalse(
            send_to_recycle_bin(Path("Z:/definitely/missing/mod-folder"))
        )

    def test_delete_button_path_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Mods"
            root.mkdir()
            inside = root / "A"
            outside = Path(tmp) / "B"
            self.assertTrue(ModsPage._inside_root(inside, root))
            self.assertFalse(ModsPage._inside_root(outside, root))


class _FakeDeletePage:
    _alive = ModsPage._alive
    _set_busy = ModsPage._set_busy
    _native_delete_mod = ModsPage._native_delete_mod
    _native_delete_done = ModsPage._native_delete_done
    _legacy_delete_mod = ModsPage._legacy_delete_mod
    _legacy_delete_done = ModsPage._legacy_delete_done
    _inside_root = staticmethod(ModsPage._inside_root)
    _native_row_key = staticmethod(ModsPage._native_row_key)
    _thumb_widget_key = ModsPage._thumb_widget_key

    def __init__(self) -> None:
        self._busy = False
        self.banner = mock.Mock()
        self.profile_label = mock.Mock()
        self.buttons = []
        self.refreshed = 0
        self.rendered = 0
        self.service = mock.Mock()
        self.service.delete_mods.return_value = 1
        self._library = None
        self._log = mock.Mock()
        self._native_mods = []
        self._native_data = None
        self._native_rows = {}
        self._thumb_widgets = {}
        self._native_row_key = ModsPage._native_row_key
        self._thumb_widget_key = ModsPage._thumb_widget_key

    def winfo_exists(self) -> bool:
        return True

    def after(self, _delay: int, callback) -> None:
        callback()

    def _set_status(self, _text: str) -> None:
        pass

    def _get_native_service(self):
        return self.service

    def _thread(self, fn, done, error) -> None:
        try:
            result = fn()
        except BaseException as exc:  # noqa: BLE001
            error(exc)
        else:
            done(result)

    def _action_failed(self, exc: Exception) -> None:
        self.failed = exc

    def _render_native_list(self) -> None:
        self.rendered += 1

    def refresh(self) -> None:
        self.refreshed += 1


class DeleteFlowTests(unittest.TestCase):
    def test_native_delete_confirms_and_calls_timbre_delete_mods(self) -> None:
        page = _FakeDeletePage()
        mod = {"id": 5, "name": "Demo"}
        with mock.patch(
            "wuwa_dx12_launcher.gui.mods_window.ask_confirm", return_value=True
        ) as ask:
            page._native_delete_mod(mod)
        ask.assert_called_once()
        self.assertEqual(ask.call_args.kwargs["confirm_text"], "移到回收站")
        page.service.delete_mods.assert_called_once_with([5])
        self.assertFalse(page._busy)
        self.assertEqual(page.rendered, 1)
        self.assertEqual(page.refreshed, 0)
        texts = [
            call.kwargs.get("text")
            for call in page.banner.configure.call_args_list
            if "text" in call.kwargs
        ]
        self.assertTrue(any("移到回收站" in str(t) for t in texts))

    def test_native_delete_cancel_does_nothing(self) -> None:
        page = _FakeDeletePage()
        with mock.patch(
            "wuwa_dx12_launcher.gui.mods_window.ask_confirm", return_value=False
        ):
            page._native_delete_mod({"id": 1, "name": "Demo"})
        page.service.delete_mods.assert_not_called()
        self.assertEqual(page.refreshed, 0)

    def test_native_delete_busy_or_missing_id_is_ignored(self) -> None:
        page = _FakeDeletePage()
        page._busy = True
        page._native_delete_mod({"id": 1, "name": "Demo"})
        page.service.delete_mods.assert_not_called()
        page._busy = False
        page._native_delete_mod({"name": "NoId"})
        page.service.delete_mods.assert_not_called()

    def test_legacy_delete_moves_to_recycle_and_syncs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mod_dir = make_mod(root, "Legacy")
            page = _FakeDeletePage()
            page._library = SimpleNamespace(
                root=root,
                sync_from_prefix=mock.Mock(),
            )
            mod = {"relative": "Legacy", "name": "Legacy"}
            with mock.patch(
                "wuwa_dx12_launcher.gui.mods_window.ask_confirm", return_value=True
            ), mock.patch(
                "wuwa_dx12_launcher.core.recycle.send_to_recycle_bin",
                return_value=True,
            ) as recycle:
                page._legacy_delete_mod(mod)
            recycle.assert_called_once_with(mod_dir)
            page._library.sync_from_prefix.assert_called_once()
            self.assertEqual(page.refreshed, 1)


if __name__ == "__main__":
    unittest.main()
