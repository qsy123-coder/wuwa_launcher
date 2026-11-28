from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from wuwa_dx12_launcher.core.paths import missing_xxmi_parts
from wuwa_dx12_launcher.core.xxmi_repair import repair_report, repair_xxmi


def make_payload(base: Path) -> Path:
    payload = base / "payload"
    root = payload / "XXMI"
    files = {
        "WWMI/d3dx.ini": b"payload-d3dx",
        "WWMI/d3d11.dll": b"payload-d3d11",
        "WWMI/d3dcompiler_47.dll": b"payload-d3dcompiler",
        "WWMI/reshade/d3d12.dll": b"payload-d3d12",
        "Resources/Bin/XXMI Launcher.exe": b"payload-launcher",
    }
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    return payload


def make_target(base: Path, complete: bool = False) -> Path:
    root = base / "picked" / "XXMI"
    (root / "WWMI" / "Core" / "WWMI").mkdir(parents=True)
    (root / "WWMI" / "d3dx.ini").write_bytes(b"user-d3dx")
    (root / "WWMI" / "d3d11.dll").write_bytes(b"user-d3d11")
    (root / "WWMI" / "d3dcompiler_47.dll").write_bytes(b"user-d3dcompiler")
    (root / "Resources" / "Bin").mkdir(parents=True)
    (root / "Resources" / "Bin" / "XXMI Launcher.exe").write_bytes(b"user-launcher")
    if complete:
        (root / "WWMI" / "reshade").mkdir(parents=True)
        (root / "WWMI" / "reshade" / "d3d12.dll").write_bytes(b"user-d3d12")
    return root


class XxmiRepairTests(unittest.TestCase):
    def test_fills_only_the_missing_reshade_dll(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            payload = make_payload(base)
            root = make_target(base)
            self.assertEqual(missing_xxmi_parts(root), ["reshade\\d3d12.dll"])

            copied = repair_xxmi(root, payload)

            self.assertEqual(len(copied), 1)
            self.assertEqual(
                (root / "WWMI" / "reshade" / "d3d12.dll").read_bytes(),
                b"payload-d3d12",
            )
            self.assertEqual(missing_xxmi_parts(root), [])
            # Existing files are never overwritten.
            self.assertEqual((root / "WWMI" / "d3dx.ini").read_bytes(), b"user-d3dx")
            self.assertEqual((root / "WWMI" / "d3d11.dll").read_bytes(), b"user-d3d11")

    def test_fills_missing_d3dcompiler_before_launch(self) -> None:
        """A tree without 3DMigoto's compiler passes the old check and then
        dies at the first Present; readiness must report and repair it."""
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            payload = make_payload(base)
            root = make_target(base, complete=True)
            (root / "WWMI" / "d3dcompiler_47.dll").unlink()
            self.assertEqual(missing_xxmi_parts(root), ["d3dcompiler_47.dll"])

            copied, remaining = repair_report(root, payload)

            self.assertEqual(remaining, [])
            self.assertEqual(
                copied, [str(root / "WWMI" / "d3dcompiler_47.dll")]
            )
            self.assertEqual(
                (root / "WWMI" / "d3dcompiler_47.dll").read_bytes(),
                b"payload-d3dcompiler",
            )

    def test_copies_launcher_when_missing(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            payload = make_payload(base)
            root = make_target(base, complete=True)
            (root / "Resources" / "Bin" / "XXMI Launcher.exe").unlink()

            copied, remaining = repair_report(root, payload)

            self.assertEqual(len(copied), 1)
            self.assertEqual(remaining, [])
            self.assertTrue((root / "Resources" / "Bin" / "XXMI Launcher.exe").is_file())

    def test_complete_tree_is_untouched(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            payload = make_payload(base)
            root = make_target(base, complete=True)
            self.assertEqual(repair_xxmi(root, payload), [])

    def test_partial_payload_leaves_gap_visible(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            payload = make_payload(base)
            (payload / "XXMI" / "WWMI" / "reshade" / "d3d12.dll").unlink()
            root = make_target(base)

            copied, remaining = repair_report(root, payload)

            self.assertEqual(copied, [])
            self.assertEqual(remaining, ["reshade\\d3d12.dll"])


if __name__ == "__main__":
    unittest.main()
