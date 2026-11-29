from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

_spec = importlib.util.spec_from_file_location(
    "build_payload_tool", ROOT / "tools" / "build_payload.py"
)
assert _spec and _spec.loader
build_payload_tool = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(build_payload_tool)


def make_xxmi(base: Path) -> Path:
    xxmi = base / "XXMI"
    (xxmi / "WWMI" / "reshade").mkdir(parents=True)
    (xxmi / "WWMI" / "d3dx.ini").write_text("", encoding="utf-8")
    (xxmi / "WWMI" / "reshade" / "d3d12.dll").write_bytes(b"MZ-reshade")
    (xxmi / "WWMI" / "reshade" / "ReShade.ini").write_text(
        "[GENERAL]\n", encoding="utf-8"
    )
    (xxmi / "WWMI" / "reshade" / "renodx-dlss5.addon64").write_bytes(b"addon")
    return xxmi


class ReShadePackagingTests(unittest.TestCase):
    def test_reshade_dlls_are_excluded_by_default(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            xxmi = make_xxmi(base)
            out = base / "payload"
            old_root = build_payload_tool.ROOT
            build_payload_tool.ROOT = base  # no assets/dlss5-runtimes here
            try:
                build_payload_tool.build_payload(
                    xxmi, None, out, with_shaders=False
                )
            finally:
                build_payload_tool.ROOT = old_root
            self.assertFalse((out / "XXMI" / "WWMI" / "reshade" / "d3d12.dll").exists())
            self.assertFalse((out / "dx12" / "dxgi.dll").exists())
            # RenoDX and the ini are not ReShade binaries and stay.
            self.assertTrue(
                (out / "XXMI" / "WWMI" / "reshade" / "renodx-dlss5.addon64").is_file()
            )
            self.assertTrue((out / "XXMI" / "WWMI" / "reshade" / "ReShade.ini").is_file())

    def test_with_reshade_keeps_the_proxies(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            xxmi = make_xxmi(base)
            out = base / "payload"
            old_root = build_payload_tool.ROOT
            build_payload_tool.ROOT = base
            try:
                build_payload_tool.build_payload(
                    xxmi, None, out, with_shaders=False, with_reshade=True
                )
            finally:
                build_payload_tool.ROOT = old_root
            self.assertTrue((out / "XXMI" / "WWMI" / "reshade" / "d3d12.dll").is_file())
            self.assertTrue((out / "dx12" / "dxgi.dll").is_file())


if __name__ == "__main__":
    unittest.main()
