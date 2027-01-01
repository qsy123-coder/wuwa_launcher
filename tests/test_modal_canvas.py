from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest import mock

from wuwa_dx12_launcher.gui.app_window import AppWindow
from wuwa_dx12_launcher.gui.modal_canvas import ModalButton, ModalCanvas


class _Overlay:
    def __init__(self) -> None:
        self.visible = True
        self.hidden = 0

    def hide(self) -> None:
        self.hidden += 1
        self.visible = False


class _FakeModal:
    def __init__(self, result=None) -> None:
        self.result = result
        self.active = False
        self.calls: list[dict] = []

    def show(self, title, message, buttons, **kwargs):
        self.calls.append(
            {
                "title": title,
                "message": message,
                "buttons": buttons,
                **kwargs,
            }
        )
        return self.result


def _window(modal=None) -> AppWindow:
    window = object.__new__(AppWindow)
    window._click_overlay = _Overlay()
    window._atomic_job = None
    window._fade_job = None
    window._curtain = None
    window._show_loading = mock.Mock()
    window._finish_loading = mock.Mock()
    window._modal_depth = 0
    window._modal_canvas = modal or _FakeModal()
    window._schedule_resize_snapshot_refresh = mock.Mock()
    return window


class ModalCanvasWidgetTests(unittest.TestCase):
    def _root(self):
        try:
            import tkinter as tk
        except Exception:  # pragma: no cover - no Tk
            self.skipTest("tkinter unavailable")
        try:
            root = tk.Tk()
        except Exception:  # pragma: no cover - no display
            self.skipTest("no display")
        root.geometry("900x600+40+40")
        root.update()
        self.addCleanup(root.destroy)
        return root

    def test_modal_renders_all_buttons_on_single_canvas_and_reuses_it(self):
        root = self._root()
        canvas = ModalCanvas(root)
        before_children = len(root.winfo_children())
        buttons = [
            ModalButton("选择压缩包 / exe", "files", variant="primary",
                        width=172, height=40),
            ModalButton("选择文件夹", "folder", width=120, height=40),
            ModalButton("取消", ""),
        ]
        self.assertTrue(
            canvas._open("添加模组", "说明文字", buttons, card_width=560, wrap=500)
        )
        self.assertEqual(canvas.winfo_manager(), "place")
        self.assertEqual(len(canvas._buttons), 3)
        # Button rectangles are right-aligned and do not overlap.
        rects = canvas._buttons
        for current, nxt in zip(rects, rects[1:]):
            self.assertLess(current["x1"], nxt["x0"])
        self.assertEqual(canvas._buttons[0]["variant"], "primary")
        self.assertEqual(canvas._buttons[0]["x1"] - canvas._buttons[0]["x0"], 172)

        first = canvas._buttons[0]
        cx = (first["x0"] + first["x1"]) / 2
        cy = (first["y0"] + first["y1"]) / 2
        canvas._on_press(SimpleNamespace(x=cx, y=cy))
        self.assertEqual(canvas._value, "files")
        self.assertEqual(canvas._decided.get(), 1)
        canvas._hide()
        self.assertFalse(canvas.active)
        self.assertEqual(canvas.winfo_manager(), "")

        # Reopening reuses the very same Canvas and does not add Tk children.
        self.assertTrue(canvas._open("再次", "文字", buttons))
        self.assertEqual(len(root.winfo_children()), before_children)
        self.assertEqual(canvas.winfo_manager(), "place")
        canvas.hide_now()
        self.assertEqual(canvas.winfo_manager(), "")

    def test_click_outside_keeps_modal_open_and_escape_cancels(self):
        root = self._root()
        canvas = ModalCanvas(root)
        buttons = [
            ModalButton("确定", True, variant="primary"),
            ModalButton("取消", False),
        ]
        canvas._open("标题", "正文", buttons, cancel_value=False)
        canvas._on_press(SimpleNamespace(x=1, y=1))
        self.assertTrue(canvas.active)
        self.assertEqual(canvas._decided.get(), 0)
        canvas._on_escape()
        self.assertEqual(canvas._value, False)
        self.assertEqual(canvas._decided.get(), 1)
        canvas._hide()

    def test_return_key_confirms_only_when_configured(self):
        root = self._root()
        canvas = ModalCanvas(root)
        buttons = [ModalButton("取消", False), ModalButton("确定", True, variant="primary")]
        canvas._open("标题", "正文", buttons, cancel_value=False, return_value=True)
        canvas._on_return()
        self.assertEqual(canvas._value, True)
        self.assertEqual(canvas._decided.get(), 1)
        canvas._hide()
        canvas._open("标题", "正文", buttons, cancel_value=False)
        canvas._on_return()
        self.assertTrue(canvas.active)
        self.assertEqual(canvas._decided.get(), 0)
        canvas._hide()

    def test_hover_inverts_primary_button_colors(self):
        root = self._root()
        canvas = ModalCanvas(root)
        canvas._open(
            "标题",
            "正文",
            [ModalButton("确定", True, variant="primary", width=96, height=38)],
        )
        first = canvas._buttons[0]
        rect = first["rect"]
        self.assertEqual(canvas.itemcget(rect, "fill"), "#000000")
        cx = (first["x0"] + first["x1"]) / 2
        cy = (first["y0"] + first["y1"]) / 2
        canvas._on_motion(SimpleNamespace(x=cx, y=cy))
        self.assertEqual(canvas._hover_index, 0)
        self.assertEqual(canvas.itemcget(rect, "fill"), "#ffffff")
        canvas._on_leave()
        self.assertEqual(canvas._hover_index, -1)
        self.assertEqual(canvas.itemcget(rect, "fill"), "#000000")
        canvas._hide()


class AppWindowModalWiringTests(unittest.TestCase):
    def test_confirm_dialog_uses_single_canvas_modal_and_tracks_depth(self):
        modal = _FakeModal(result=True)
        window = _window(modal)
        self.assertTrue(AppWindow.confirm_dialog(window, "确定删除？", title="删除"))
        self.assertEqual(window._modal_depth, 0)
        self.assertEqual(window._click_overlay.hidden, 1)
        call = modal.calls[0]
        self.assertEqual(call["title"], "删除")
        self.assertEqual([b.value for b in call["buttons"]], [False, True])
        self.assertEqual(call["card_width"], 520)
        self.assertEqual(call["cancel_value"], False)

    def test_confirm_dialog_false_result(self):
        window = _window(_FakeModal(result=False))
        self.assertFalse(AppWindow.confirm_dialog(window, "取消？"))

    def test_choose_add_source_posts_local_menu_without_full_window_modal(self):
        window = _window()
        window.after_idle = lambda fn: fn()
        anchor = mock.Mock()
        anchor.winfo_rootx.return_value = 12
        anchor.winfo_rooty.return_value = 30
        anchor.winfo_height.return_value = 42
        selected = []
        with mock.patch("wuwa_dx12_launcher.gui.app_window.tk.Menu") as factory:
            window.choose_add_source(anchor, selected.append)
            menu = factory.return_value
            menu.tk_popup.assert_called_once_with(12, 72)
            self.assertEqual(selected, [])
            for item in menu.add_command.call_args_list:
                item.kwargs["command"]()
            self.assertEqual(selected, ["files", "folder"])
            self.assertEqual(window._show_loading.call_count, 2)
            self.assertEqual(window._finish_loading.call_count, 2)
            self.assertFalse(window._modal_canvas.calls)

    def test_close_aborts_active_modal(self):
        modal = mock.Mock()
        window = _window(modal)
        window._atomic_job = None
        window._resize_end_job = None
        window._live_resize_job = None
        window._resize_snapshot_job = None
        window._remap_pages_job = None
        window.app = mock.Mock()
        window.destroy = mock.Mock()
        AppWindow._close(window)
        modal.hide_now.assert_called_once()
        window.destroy.assert_called_once()


if __name__ == "__main__":
    unittest.main()
