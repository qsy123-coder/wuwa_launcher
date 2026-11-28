from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from wuwa_dx12_launcher.core.dlss5_runtime import select_runtime


def make_payload(base: Path, runtimes: bool = True) -> Path:
    root = base / "payload"
    (root / "XXMI" / "WWMI" / "reshade").mkdir(parents=True)
    (root / "XXMI" / "WWMI" / "reshade" / "nvngx_dlssnr.dll").write_bytes(b"default")
    if runtimes:
        directory = root / "runtimes"
        directory.mkdir()
        (directory / "nvngx_dlssnr_20-30.dll").write_bytes(b"2030")
        (directory / "nvngx_dlssnr_40.dll").write_bytes(b"40")
        (directory / "nvngx_dlssnr_50.dll").write_bytes(b"50")
        (directory / "nvngx_dlssnr_universal.dll").write_bytes(b"universal")
    return root


class Dlss5RuntimeTests(unittest.TestCase):
    def test_selects_matching_generation(self) -> None:
        for generation, expected in (
            ("20-30", "nvngx_dlssnr_20-30.dll"),
            ("40", "nvngx_dlssnr_40.dll"),
            ("50", "nvngx_dlssnr_50.dll"),
        ):
            with tempfile.TemporaryDirectory() as temp:
                root = make_payload(Path(temp))
                with patch(
                    "wuwa_dx12_launcher.core.dlss5_runtime.nvidia_generation",
                    return_value=generation,
                ):
                    selected = select_runtime(root)
                self.assertEqual(selected.name, expected)

    def test_force_universal_marker_overrides_generation(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            root = make_payload(base)
            (base / "data").mkdir()
            (base / "data" / "force-universal-runtime").write_text("1", encoding="utf-8")
            with patch(
                "wuwa_dx12_launcher.core.dlss5_runtime.nvidia_generation",
                return_value="40",
            ):
                selected = select_runtime(root)
            self.assertEqual(selected.name, "nvngx_dlssnr_universal.dll")

    def test_unknown_generation_uses_universal(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = make_payload(Path(temp))
            with patch(
                "wuwa_dx12_launcher.core.dlss5_runtime.nvidia_generation",
                return_value=None,
            ):
                selected = select_runtime(root)
            self.assertEqual(selected.name, "nvngx_dlssnr_universal.dll")

    def test_missing_runtimes_uses_payload_default(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = make_payload(Path(temp), runtimes=False)
            with patch(
                "wuwa_dx12_launcher.core.dlss5_runtime.nvidia_generation",
                return_value="40",
            ):
                selected = select_runtime(root)
            self.assertEqual(selected.parent.name, "reshade")
            self.assertEqual(selected.read_bytes(), b"default")

    def test_nothing_available_returns_none(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "payload"
            root.mkdir()
            self.assertIsNone(select_runtime(root))


if __name__ == "__main__":
    unittest.main()
