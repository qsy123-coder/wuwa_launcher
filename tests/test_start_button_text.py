from __future__ import annotations

import unittest

from wuwa_dx12_launcher.gui.simple_window import SimpleWindow


class StartButtonTextTests(unittest.TestCase):
    def test_label_follows_the_selected_mode(self) -> None:
        window = SimpleWindow.__new__(SimpleWindow)
        self.assertEqual(window._start_text("dx11"), "用 DX11 开始游戏")
        self.assertEqual(window._start_text("dx12"), "用 DX12 WWMI 开始游戏")
        self.assertEqual(window._start_text("overtone"), "用 DX12 Overtone 开始游戏")

    def test_third_mode_description_has_no_dlss5(self) -> None:
        from wuwa_dx12_launcher.gui import main_window, simple_window

        for options in (simple_window.MODE_OPTIONS, main_window.MODE_OPTIONS):
            dx12 = next(item for item in options if item[0] == "dx12")
            self.assertNotIn("DLSS5", dx12[2])
            self.assertNotIn("RenoDX", dx12[2])


if __name__ == "__main__":
    unittest.main()
