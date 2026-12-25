from __future__ import annotations

import unittest

from wuwa_dx12_launcher.gui.launch_page import (
    LaunchPage,
    _ButtonProxy,
    _ChipProxy,
    _StatusCardProxy,
    _StatusProxy,
    _ProgressProxy,
)


class _FakePage:
    def __init__(self) -> None:
        self.redraws = 0

    def _request_redraw(self) -> None:
        self.redraws += 1


class _FakeFont:
    @staticmethod
    def measure(text: str) -> int:
        return len(text) * 10


class ProxyTests(unittest.TestCase):
    def test_button_proxy_state_and_command(self) -> None:
        page = _FakePage()
        calls = []
        button = _ButtonProxy(
            page, text="开始", command=lambda: calls.append("go"), state="disabled"
        )
        button.invoke()
        self.assertEqual(calls, [])
        button.configure(state="normal")
        button.invoke()
        self.assertEqual(calls, ["go"])
        self.assertEqual(button.cget("text"), "开始")
        button.configure(text="启动中", state="disabled")
        self.assertEqual(button.text, "启动中")
        self.assertEqual(button.cget("state"), "disabled")
        self.assertGreater(page.redraws, 0)

    def test_status_and_progress_proxies(self) -> None:
        page = _FakePage()
        status = _StatusProxy(page, "就绪")
        status.configure(text="准备中")
        self.assertEqual(status.text, "准备中")
        progress = _ProgressProxy(page)
        progress.grid()
        progress.configure(mode="determinate")
        progress.set(1.5)
        self.assertTrue(progress.visible)
        self.assertEqual(progress.mode, "determinate")
        self.assertEqual(progress.value, 1.0)
        progress.grid_remove()
        self.assertFalse(progress.visible)

    def test_status_card_proxy_keeps_default_fix_command(self) -> None:
        page = _FakePage()
        calls = []
        card = _StatusCardProxy(page, "WWMI 目录", lambda: calls.append("fix"))
        card.set(False, "未检测到 WWMI 目录", fix_text="选择")
        self.assertFalse(card.ok)
        self.assertEqual(card.fix_text, "选择")
        card.fix_command()
        self.assertEqual(calls, ["fix"])
        card.set_idle("检测中")
        self.assertIsNone(card.ok)
        self.assertIsNone(card.fix_text)

    def test_chip_proxy_updates_colors(self) -> None:
        page = _FakePage()
        chip = _ChipProxy(page, "环境检测中", "#000000", "#ffffff")
        chip.configure(fg_color="#111111")
        chip.label.configure(text="环境就绪", fg_color="#222222", text_color="#333333")
        self.assertEqual((chip.text, chip.bg, chip.fg), ("环境就绪", "#222222", "#333333"))


class ContractTests(unittest.TestCase):
    def test_launch_page_opts_into_live_resize(self) -> None:
        self.assertTrue(LaunchPage.fast_live_resize)


class EllipsisTests(unittest.TestCase):
    def test_ellipsis_clips_to_width(self) -> None:
        page = object.__new__(LaunchPage)
        page._measure_cache = {}
        self.assertEqual(page._ellipsis("ABCDEFGH", _FakeFont(), 100), "ABCDEFGH")
        self.assertEqual(page._ellipsis("ABCDEFGH", _FakeFont(), 35), "AB…")
        self.assertEqual(page._ellipsis("ABCDEFGH", _FakeFont(), 4), "")


if __name__ == "__main__":
    unittest.main()
