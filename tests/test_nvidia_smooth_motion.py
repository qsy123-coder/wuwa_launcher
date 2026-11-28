from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from wuwa_dx12_launcher.core import nvidia_smooth_motion as sm


class PresentModuleTests(unittest.TestCase):
    def test_detects_versioned_present_module(self) -> None:
        modules = [
            r"C:\Windows\System32\d3d11.dll",
            r"C:\Windows\System32\NvPresent64.dll",
        ]
        self.assertEqual(
            [Path(item).name for item in sm.present_modules(modules)],
            ["NvPresent64.dll"],
        )

    def test_ignores_unrelated_nvidia_modules(self) -> None:
        modules = [
            r"C:\Windows\System32\nvapi64.dll",
            r"C:\Windows\System32\nvml.dll",
            r"D:\game\nvngx_dlssg.dll",
        ]
        self.assertEqual(sm.present_modules(modules), [])


class ProbeTests(unittest.TestCase):
    def test_inactive_when_nothing_is_loaded(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, patch.object(
            sm, "invisible_present_windows", return_value=[]
        ):
            status = sm.probe_smooth_motion(
                pid=None, modules=[r"C:\x\d3d11.dll"], reshade_dir=Path(tmp)
            )
        self.assertFalse(status.active)
        self.assertEqual(status.detail, "")

    def test_module_alone_activates(self) -> None:
        with patch.object(sm, "invisible_present_windows", return_value=[]):
            status = sm.probe_smooth_motion(
                pid=None,
                modules=[r"C:\Windows\System32\NvPresent64.dll"],
                reshade_dir=None,
            )
        self.assertTrue(status.active)
        self.assertIn("NvPresent64.dll", status.detail)

    def test_second_runtime_alone_activates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, patch.object(
            sm, "invisible_present_windows", return_value=[]
        ):
            (Path(tmp) / sm.SECOND_RUNTIME_INI).write_text("", encoding="utf-8")
            status = sm.probe_smooth_motion(pid=None, modules=[], reshade_dir=tmp)
        self.assertTrue(status.active)
        self.assertTrue(status.second_runtime)

    def test_probe_uses_module_lookup_when_modules_omitted(self) -> None:
        with patch.object(
            sm, "invisible_present_windows", return_value=[]
        ), patch.object(
            sm, "get_process_module_paths", return_value=[r"C:\NvPresent64.dll"]
        ) as lookup:
            status = sm.probe_smooth_motion(pid=4242)
        lookup.assert_called_once_with(4242)
        self.assertTrue(status.active)


if __name__ == "__main__":
    unittest.main()
