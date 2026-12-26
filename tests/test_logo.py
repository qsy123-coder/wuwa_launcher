from __future__ import annotations

import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

from wuwa_dx12_launcher.gui import logo

ROOT = Path(__file__).resolve().parents[1]


class LogoAssetTests(unittest.TestCase):
    def test_assets_contain_multi_size_ico_and_png(self) -> None:
        ico = ROOT / "assets" / "app.ico"
        png = ROOT / "assets" / "logo.png"
        self.assertTrue(ico.is_file())
        self.assertTrue(png.is_file())
        with Image.open(ico) as image:
            sizes = set(image.info.get("sizes", set()))
        for size in ((16, 16), (32, 32), (48, 48), (256, 256)):
            self.assertIn(size, sizes)
        with Image.open(png) as image:
            self.assertEqual(image.size, (512, 512))
            self.assertEqual(image.mode, "RGBA")

    def test_app_icon_path_locates_source_asset(self) -> None:
        found = logo.app_icon_path()
        self.assertIsNotNone(found)
        self.assertEqual(found.resolve(), (ROOT / "assets" / "app.ico").resolve())

    def test_apply_window_icon_sets_default_icon(self) -> None:
        class _Window:
            def __init__(self) -> None:
                self.calls: list[tuple] = []

            def iconbitmap(self, *args, **kwargs) -> None:
                self.calls.append((args, kwargs))

        window = _Window()
        with mock.patch.object(
            logo, "app_icon_path", return_value=Path("C:/x/assets/app.ico")
        ), mock.patch.object(logo, "_set_app_user_model_id") as app_id:
            logo.apply_window_icon(window)
        app_id.assert_called_once()
        self.assertEqual(window.calls[0][1].get("default"), "C:\\x\\assets\\app.ico")

    def test_apply_window_icon_without_asset_is_noop(self) -> None:
        class _Window:
            def __init__(self) -> None:
                self.calls = 0

            def iconbitmap(self, *args, **kwargs) -> None:
                self.calls += 1

        window = _Window()
        with mock.patch.object(logo, "app_icon_path", return_value=None):
            logo.apply_window_icon(window)
        self.assertEqual(window.calls, 0)

    def test_build_scripts_embed_logo_icon(self) -> None:
        for name in (
            "build_portable.ps1",
            "build_release.ps1",
            "build_cloud_kit.ps1",
        ):
            text = (ROOT / name).read_text(encoding="utf-8-sig")
            self.assertIn("--windows-icon-from-ico=", text, name)
            self.assertIn("assets\\app.ico", text, name)


if __name__ == "__main__":
    unittest.main()
