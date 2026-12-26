from __future__ import annotations

import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from wuwa_dx12_launcher.core import paths as core_paths
from wuwa_dx12_launcher.gui import launch_page as launch_page_module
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


class ModeVersionTests(unittest.TestCase):
    def _page(self, timbre_version: str = "26.1224.0"):
        page = object.__new__(LaunchPage)
        page.app = SimpleNamespace(
            config=SimpleNamespace(wwmi_dir=""),
            dual_mode=SimpleNamespace(
                current_timbre_version=lambda: timbre_version,
                current_overtone_version=lambda: timbre_version,
            ),
        )
        page.report = SimpleNamespace(
            wwmi=SimpleNamespace(version="1.22", path=Path("X:/WWMI")),
            reshade=SimpleNamespace(version_text="6.8.0"),
            addon=SimpleNamespace(version="1.0.0"),
        )
        page._timbre_version_hint = ""
        page._overtone_runtime_hint = ""
        return page

    def test_mode_version_text_uses_versions_for_selected_mode(self) -> None:
        page = self._page()
        with mock.patch.object(
            launch_page_module, "xxmi_version", return_value="2.5.0"
        ):
            self.assertEqual(
                page._mode_version_text("overtone"),
                "Overtone 26.1224.0 · Timbre 26.1224.0",
            )
            self.assertEqual(
                page._mode_version_text("dx11"), "WWMI 1.22 · XXMI 2.5.0"
            )
            self.assertEqual(
                page._mode_version_text("dx12"),
                "WWMI 1.22 · ReShade 6.8.0 · Add-on 1.0.0",
            )

    def test_mode_version_text_reports_missing_versions(self) -> None:
        page = object.__new__(LaunchPage)
        page.app = SimpleNamespace(
            config=SimpleNamespace(wwmi_dir=""),
            dual_mode=SimpleNamespace(current_timbre_version=lambda: ""),
        )
        page.report = None
        page._timbre_version_hint = ""
        page._overtone_runtime_hint = ""
        self.assertEqual(
            page._mode_version_text("overtone"),
            "Overtone 版本未知 · Timbre 版本未知",
        )
        self.assertEqual(
            page._mode_version_text("dx11"), "WWMI 未知 · XXMI 未知"
        )
        self.assertEqual(
            page._mode_version_text("dx12"), "WWMI 未知 · ReShade 未知"
        )

    def test_timbre_hint_falls_back_when_local_version_missing(self) -> None:
        page = self._page(timbre_version="")
        page._timbre_version_hint = "26.1223.0"
        page._overtone_runtime_hint = "26.1223.0"
        self.assertEqual(
            page._mode_version_text("overtone"),
            "Overtone 26.1223.0 · Timbre 26.1223.0",
        )

    def test_refresh_version_chip_uses_current_mode(self) -> None:
        page = self._page()
        page.mode_var = SimpleNamespace(get=lambda: "dx11")
        page.hero_version_chip = SimpleNamespace(text="", bg="", fg="")
        page._set_chip = lambda chip, text, bg, fg: (
            setattr(chip, "text", text),
            setattr(chip, "bg", bg),
            setattr(chip, "fg", fg),
        )
        with mock.patch.object(
            launch_page_module, "xxmi_version", return_value="2.5.0"
        ):
            page._refresh_version_chip()
        self.assertEqual(
            page.hero_version_chip.text, "WWMI 1.22 · XXMI 2.5.0"
        )
        page.mode_var = SimpleNamespace(get=lambda: "overtone")
        page._refresh_version_chip()
        self.assertEqual(
            page.hero_version_chip.text,
            "Overtone 26.1224.0 · Timbre 26.1224.0",
        )

    def test_xxmi_version_missing_file_is_empty(self) -> None:
        self.assertEqual(
            core_paths.xxmi_version(Path("Z:/missing/XXMI/WWMI")), ""
        )


class EllipsisTests(unittest.TestCase):
    def test_ellipsis_clips_to_width(self) -> None:
        page = object.__new__(LaunchPage)
        page._measure_cache = {}
        self.assertEqual(page._ellipsis("ABCDEFGH", _FakeFont(), 100), "ABCDEFGH")
        self.assertEqual(page._ellipsis("ABCDEFGH", _FakeFont(), 35), "AB…")
        self.assertEqual(page._ellipsis("ABCDEFGH", _FakeFont(), 4), "")


if __name__ == "__main__":
    unittest.main()
