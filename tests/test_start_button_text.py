from __future__ import annotations

import unittest

from wuwa_dx12_launcher.gui.simple_window import SimpleWindow


class StartButtonTextTests(unittest.TestCase):
    def test_label_follows_the_selected_mode(self) -> None:
        window = SimpleWindow.__new__(SimpleWindow)
        self.assertEqual(window._start_text("dx11"), "用 DX11 开始游戏")
        self.assertEqual(window._start_text("dx12"), "用 DX12 WWMI 开始游戏")
        self.assertEqual(window._start_text("overtone"), "用 DX12 Overtone 开始游戏")


if __name__ == "__main__":
    unittest.main()
