from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from wuwa_dx12_launcher.core.paths import build_game_paths
from wuwa_dx12_launcher.core.rollback import (
    FirstRunSnapshot,
    capture_first_run,
    restore_first_run,
    snapshot_status,
)


def make_layout(base: Path) -> tuple[Path, Path, Path]:
    game_root = base / "Wuthering Waves Game"
    win64 = game_root / "Client" / "Binaries" / "Win64"
    win64.mkdir(parents=True)
    (win64 / "dxgi.dll").write_bytes(b"original-dxgi")
    (win64 / "ReShade.ini").write_text("[ORIGINAL]\n", encoding="utf-8")
    engine = game_root / "Client" / "Saved" / "Config" / "WindowsNoEditor" / "Engine.ini"
    engine.parent.mkdir(parents=True)
    engine.write_text("[SystemSettings]\nuser=1\n", encoding="utf-8")
    user = game_root / "Client" / "Config" / "UserEngine.ini"
    user.parent.mkdir(parents=True)
    user.write_text("[ConsoleVariables]\nkeep=1\n", encoding="utf-8")

    xxmi = base / "XXMI"
    wwmi = xxmi / "WWMI"
    wwmi.mkdir(parents=True)
    (xxmi / "XXMI Launcher Config.json").write_text('{"orig": true}', encoding="utf-8")
    (wwmi / "d3dx.ini").write_text("[Loader]\nloader = original\n", encoding="utf-8")
    (wwmi / "d3d11.dll").write_bytes(b"original-d3d11")
    return game_root, xxmi, wwmi


class SnapshotTests(unittest.TestCase):
    def test_capture_and_restore_everything(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            game_root, xxmi, wwmi = make_layout(base)
            data = base / "launcher-data"
            data.mkdir()
            appdata = base / "appdata"
            appdata.mkdir()
            game = build_game_paths(game_root)

            with mock.patch.dict(os.environ, {"APPDATA": str(appdata)}):
                added = capture_first_run(data, game, xxmi)
            self.assertGreater(added, 0)
            self.assertTrue(snapshot_status(data)["captured"])

            win64 = game.win64
            # Simulate every mode having written into the game/XXMI.
            (win64 / "dxgi.dll").write_bytes(b"launcher-dxgi")
            (win64 / "d3d12.dll").write_bytes(b"launcher-d3d12")
            (win64 / "overtone.settings.json").write_text("{}", encoding="utf-8")
            (win64 / "ReShade.ini").write_text("[LAUNCHER]\n", encoding="utf-8")
            (win64 / "wwmi_dx12").mkdir()
            (win64 / "wwmi_dx12" / "IbVbHash.cso").write_bytes(b"cso")
            (win64 / "wwmi_dx12.addon64").write_bytes(b"addon")
            game.engine_ini.write_text("[SystemSettings]\nlauncher=1\n", encoding="utf-8")
            (wwmi / "d3dx.ini").unlink()
            (xxmi / "XXMI Launcher Config.json").write_text(
                '{"launcher": true}', encoding="utf-8"
            )
            reshade = wwmi / "reshade"
            reshade.mkdir()
            (reshade / "d3d12.dll").write_bytes(b"launcher-reshade")
            (reshade / "nvngx_dlssnr.dll").write_bytes(b"runtime")
            overtone = appdata / "Overtone"
            overtone.mkdir()
            (overtone / "settings.ini").write_text("[Overtone]\n", encoding="utf-8")

            snapshot = FirstRunSnapshot(data)
            report = snapshot.restore(stop_processes=False)

            self.assertEqual(report.failed, [])
            self.assertTrue(Path(report.backup).is_dir())
            self.assertEqual((win64 / "dxgi.dll").read_bytes(), b"original-dxgi")
            self.assertFalse((win64 / "d3d12.dll").exists())
            self.assertFalse((win64 / "overtone.settings.json").exists())
            self.assertEqual(
                (win64 / "ReShade.ini").read_text(encoding="utf-8"), "[ORIGINAL]\n"
            )
            self.assertFalse((win64 / "wwmi_dx12").exists())
            self.assertFalse((win64 / "wwmi_dx12.addon64").exists())
            self.assertEqual(
                game.engine_ini.read_text(encoding="utf-8"),
                "[SystemSettings]\nuser=1\n",
            )
            self.assertTrue((wwmi / "d3dx.ini").is_file())
            self.assertEqual(
                (xxmi / "XXMI Launcher Config.json").read_text(encoding="utf-8"),
                '{"orig": true}',
            )
            self.assertFalse(reshade.exists())
            self.assertFalse((overtone / "settings.ini").exists())

    def test_second_capture_does_not_overwrite_the_first(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            game_root, xxmi, _wwmi = make_layout(base)
            data = base / "launcher-data"
            data.mkdir()
            appdata = base / "appdata"
            appdata.mkdir()
            game = build_game_paths(game_root)
            with mock.patch.dict(os.environ, {"APPDATA": str(appdata)}):
                capture_first_run(data, game, xxmi)
            (game.win64 / "dxgi.dll").write_bytes(b"launcher-dxgi")
            with mock.patch.dict(os.environ, {"APPDATA": str(appdata)}):
                self.assertEqual(capture_first_run(data, game, xxmi), 0)
            FirstRunSnapshot(data).restore(stop_processes=False)
            self.assertEqual(
                (game.win64 / "dxgi.dll").read_bytes(), b"original-dxgi"
            )

    def test_win64_d3dx_does_not_borrow_the_wwmi_baseline(self) -> None:
        """Two targets can share a name; the baseline belongs to WWMI."""
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            game_root, xxmi, wwmi = make_layout(base)
            data = base / "launcher-data"
            baseline = data / "modes" / "baseline"
            baseline.mkdir(parents=True)
            (baseline / "d3dx.ini").write_text("wwmi-baseline", encoding="utf-8")
            (game_root / "Client" / "Binaries" / "Win64" / "d3dx.ini").write_text(
                "win64-original", encoding="utf-8"
            )
            appdata = base / "appdata"
            appdata.mkdir()
            game = build_game_paths(game_root)
            with mock.patch.dict(os.environ, {"APPDATA": str(appdata)}):
                capture_first_run(data, game, xxmi)
            (game.win64 / "d3dx.ini").write_text("launcher", encoding="utf-8")
            FirstRunSnapshot(data).restore(stop_processes=False)
            self.assertEqual(
                (game.win64 / "d3dx.ini").read_text(encoding="utf-8"),
                "win64-original",
            )

    def test_restore_without_snapshot_raises(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(Exception) as caught:
                restore_first_run(Path(tmp))
            self.assertIn("E049", str(caught.exception))

    def test_baseline_copy_is_used_for_upgrades(self) -> None:
        """An install that predates the feature restores the frozen baseline."""
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            game_root, xxmi, _wwmi = make_layout(base)
            data = base / "launcher-data"
            baseline = data / "modes" / "baseline"
            baseline.mkdir(parents=True)
            (baseline / "dxgi.dll").write_bytes(b"frozen-first-run-dxgi")
            appdata = base / "appdata"
            appdata.mkdir()
            game = build_game_paths(game_root)
            # The live file is already the launcher's when the snapshot is made.
            (game.win64 / "dxgi.dll").write_bytes(b"launcher-dxgi")
            with mock.patch.dict(os.environ, {"APPDATA": str(appdata)}):
                capture_first_run(data, game, xxmi)
            FirstRunSnapshot(data).restore(stop_processes=False)
            self.assertEqual(
                (game.win64 / "dxgi.dll").read_bytes(), b"frozen-first-run-dxgi"
            )


if __name__ == "__main__":
    unittest.main()
