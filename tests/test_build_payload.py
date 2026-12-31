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
    def test_reshade_proxies_are_packaged(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            xxmi = make_xxmi(base)
            out = base / "payload"
            old_root = build_payload_tool.ROOT
            build_payload_tool.ROOT = base  # no assets/dlss5-runtimes here
            try:
                build_payload_tool.build_payload(
                    xxmi,
                    None,
                    out,
                    with_shaders=False,
                    overtone_payload=base / "missing-overtone",
                )
            finally:
                build_payload_tool.ROOT = old_root
            # DX11 / DX12 keep their bundled ReShade; Overtone is the mode
            # that runs without it.
            self.assertTrue(
                (out / "XXMI" / "WWMI" / "reshade" / "d3d12.dll").is_file()
            )
            self.assertTrue((out / "dx12" / "dxgi.dll").is_file())
            self.assertTrue(
                (out / "XXMI" / "WWMI" / "reshade" / "renodx-dlss5.addon64").is_file()
            )

    def test_dlss5_nr_is_staged_for_overtone(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            xxmi = make_xxmi(base)
            dlss5 = base / "dlss5-src"
            dlss5.mkdir()
            for name in (
                "dlss5-nr.addon64",
                "dlss5-nr.build.json",
                "nvngx_dlssnr_20-30-40.dll",
                "nvngx_dlssnr_50.dll",
                "renodx-mfgunlock.addon64",
            ):
                (dlss5 / name).write_bytes(name.encode("ascii"))
            out = base / "payload"
            old_root = build_payload_tool.ROOT
            build_payload_tool.ROOT = base
            try:
                build_payload_tool.build_payload(
                    xxmi,
                    None,
                    out,
                    with_shaders=False,
                    overtone_payload=base / "missing-overtone",
                    dlss5_nr_dir=dlss5,
                )
            finally:
                build_payload_tool.ROOT = old_root
            for name in (
                "dlss5-nr.addon64",
                "nvngx_dlssnr_20-30-40.dll",
                "nvngx_dlssnr_50.dll",
                "renodx-mfgunlock.addon64",
            ):
                self.assertTrue((out / "dlss5-nr" / name).is_file(), name)
            manifest = (out / "manifest.json").read_text(encoding="utf-8")
            self.assertIn("dlss5-nr/dlss5-nr.addon64", manifest)

    def test_timbre_is_staged_for_one_click_import(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            xxmi = make_xxmi(base)
            timbre = base / "Timbre"
            (timbre / "games" / "wuwa").mkdir(parents=True)
            (timbre / "timbre.exe").write_bytes(b"MZ-timbre")
            (timbre / "NOTICES.txt").write_text("notices", encoding="utf-8")
            (timbre / "uninstall.exe").write_bytes(b"MZ-uninstall")
            (timbre / "games" / "wuwa" / "profile.toml").write_text(
                "game = 'wuwa'\n", encoding="utf-8"
            )
            out = base / "payload"
            old_root = build_payload_tool.ROOT
            build_payload_tool.ROOT = base
            try:
                build_payload_tool.build_payload(
                    xxmi,
                    None,
                    out,
                    with_shaders=False,
                    overtone_payload=base / "missing-overtone",
                    timbre_dir=timbre,
                )
            finally:
                build_payload_tool.ROOT = old_root
            self.assertTrue((out / "timbre" / "timbre.exe").is_file())
            self.assertTrue((out / "timbre" / "games" / "wuwa" / "profile.toml").is_file())
            self.assertTrue((out / "timbre" / "NOTICES.txt").is_file())
            self.assertFalse((out / "timbre" / "uninstall.exe").exists())


if __name__ == "__main__":
    unittest.main()
