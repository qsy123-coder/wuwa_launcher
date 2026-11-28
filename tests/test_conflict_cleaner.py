from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from wuwa_dx12_launcher.core.conflict_cleaner import (
    clean_conflicts,
    ensure_managed_reshade,
)
from wuwa_dx12_launcher.core.paths import build_game_paths


def make_tree(base: Path) -> tuple[Path, Path, Path, Path]:
    game_root = base / "Wuthering Waves Game"
    win64 = game_root / "Client" / "Binaries" / "Win64"
    win64.mkdir(parents=True)
    (game_root / "Engine").mkdir()
    (game_root / "Wuthering Waves.exe").write_bytes(b"MZ")
    (win64 / "dxgi.dll").write_bytes(b"foreign-reshade")
    (win64 / "ReShade.ini").write_text("[GENERAL]\n", encoding="utf-8")
    (win64 / "renodx-dlss.addon64").write_bytes(b"standalone")
    (win64 / "scripts").mkdir()
    (win64 / "scripts" / "d3dx.ini").write_text("[Loader]\n", encoding="utf-8")

    xxmi = base / "XXMI"
    reshade = xxmi / "WWMI" / "reshade"
    reshade.mkdir(parents=True)
    (reshade / "renodx-dlss.addon64").write_bytes(b"old-renodx-dlss")
    (reshade / "renodx-dlss5.addon64").write_bytes(b"old-dlss5")
    (reshade / "ReshadeEffectShaderToggler.addon64").write_bytes(b"rest")
    (reshade / "nvngx_dlssnr.dll").write_bytes(b"old-nr")
    (reshade / "ReShade.ini").write_text(
        "[GENERAL]\nPerformanceMode=0\n\n"
        "[RenoDX.DLSS5]\nConfigVersion=10\nNRModelStyleGain=1\n",
        encoding="utf-8",
    )
    shaders = reshade / "reshade-shaders" / "Shaders"
    shaders.mkdir(parents=True)
    (shaders / "DLSS5_Feed.fx").write_text("// feed\n", encoding="utf-8")

    package = base / "payload" / "XXMI"
    pkg_reshade = package / "WWMI" / "reshade"
    pkg_reshade.mkdir(parents=True)
    (pkg_reshade / "renodx-dlss5.addon64").write_bytes(b"new-dlss5")
    (pkg_reshade / "nvngx_dlssnr.dll").write_bytes(b"new-nr")
    return game_root, xxmi, package, base / "backups"


class ConflictCleanerTests(unittest.TestCase):
    def test_cleanup_and_single_addon_install(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            game_root, xxmi, package, backups = make_tree(base)
            game = build_game_paths(game_root)
            runtime = package / "WWMI" / "reshade" / "nvngx_dlssnr.dll"
            report = clean_conflicts(game, xxmi, package, backups, runtime_source=runtime)

            win64 = game.win64
            self.assertFalse((win64 / "dxgi.dll").exists())
            self.assertFalse((win64 / "ReShade.ini").exists())
            self.assertFalse((win64 / "renodx-dlss.addon64").exists())
            self.assertFalse((win64 / "scripts").exists())

            reshade = xxmi / "WWMI" / "reshade"
            self.assertFalse((reshade / "renodx-dlss.addon64").exists())
            self.assertFalse(
                (reshade / "reshade-shaders" / "Shaders" / "DLSS5_Feed.fx").exists()
            )
            self.assertTrue((reshade / "ReshadeEffectShaderToggler.addon64").is_file())
            self.assertEqual((reshade / "renodx-dlss5.addon64").read_bytes(), b"new-dlss5")
            self.assertEqual((reshade / "nvngx_dlssnr.dll").read_bytes(), b"new-nr")
            ini = (reshade / "ReShade.ini").read_text(encoding="utf-8")
            self.assertIn("ConfigVersion=8", ini)
            self.assertIn("NRPasses=1", ini)
            self.assertNotIn("NRModel", ini)
            self.assertIn("[GENERAL]", ini)

            self.assertTrue(report.backup is not None)
            self.assertTrue((report.backup / "manifest.json").is_file())
            self.assertGreaterEqual(len(report.moved), 5)
            self.assertEqual(len(report.installed), 2)
            self.assertTrue(report.seeded)

    def test_existing_runtime_is_kept_without_selection(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            game_root, xxmi, package, backups = make_tree(base)
            clean_conflicts(build_game_paths(game_root), xxmi, package, backups)
            reshade = xxmi / "WWMI" / "reshade"
            self.assertEqual((reshade / "nvngx_dlssnr.dll").read_bytes(), b"old-nr")

    def test_second_run_is_a_noop(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            game_root, xxmi, package, backups = make_tree(base)
            game = build_game_paths(game_root)
            clean_conflicts(game, xxmi, package, backups)
            second = clean_conflicts(game, xxmi, package, backups)
            self.assertEqual(second.moved, [])
            self.assertEqual(second.installed, [])
            self.assertFalse(second.seeded)
            self.assertIsNone(second.backup)

    def test_managed_baseline_proxies_are_kept(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            game_root, xxmi, package, backups = make_tree(base)
            game = build_game_paths(game_root)
            managed = base / "modes" / "baseline"
            managed.mkdir(parents=True)
            (managed / "dxgi.dll").write_bytes(b"foreign-reshade")
            (managed / "d3d12.dll").write_bytes(b"managed-d3d12")
            (game.win64 / "d3d12.dll").write_bytes(b"managed-d3d12")
            clean_conflicts(game, xxmi, package, backups, managed_root=managed)
            self.assertTrue((game.win64 / "dxgi.dll").is_file())
            self.assertTrue((game.win64 / "d3d12.dll").is_file())
            self.assertFalse((game.win64 / "ReShade.ini").exists())

    def test_unrelated_addon_is_kept(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            game_root, xxmi, package, backups = make_tree(base)
            reshade = xxmi / "WWMI" / "reshade"
            (reshade / "lut_manager.addon64").write_bytes(b"lut")
            clean_conflicts(build_game_paths(game_root), xxmi, package, backups)
            self.assertTrue((reshade / "lut_manager.addon64").is_file())


class EnsureManagedReshadeTests(unittest.TestCase):
    def test_refills_missing_addon_and_runtime(self) -> None:
        """A tree re-copied after the one-shot cleanup lost its add-on and
        then started the game without DLSS5 (local 2026-11-25 21:59)."""
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            _, xxmi, package, _ = make_tree(base)
            reshade = xxmi / "WWMI" / "reshade"
            (reshade / "renodx-dlss5.addon64").unlink()
            (reshade / "nvngx_dlssnr.dll").unlink()
            runtime = package / "WWMI" / "reshade" / "nvngx_dlssnr.dll"

            installed = ensure_managed_reshade(xxmi / "WWMI", package.parent, runtime)

            self.assertEqual(len(installed), 2)
            self.assertEqual(
                (reshade / "renodx-dlss5.addon64").read_bytes(), b"new-dlss5"
            )
            self.assertEqual((reshade / "nvngx_dlssnr.dll").read_bytes(), b"new-nr")
            self.assertEqual(ensure_managed_reshade(xxmi / "WWMI", package.parent, runtime), [])

    def test_existing_files_are_not_overwritten(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            _, xxmi, package, _ = make_tree(base)
            reshade = xxmi / "WWMI" / "reshade"
            runtime = package / "WWMI" / "reshade" / "nvngx_dlssnr.dll"

            installed = ensure_managed_reshade(xxmi / "WWMI", package.parent, runtime)

            self.assertEqual(installed, [])
            self.assertEqual((reshade / "renodx-dlss5.addon64").read_bytes(), b"old-dlss5")
            self.assertEqual((reshade / "nvngx_dlssnr.dll").read_bytes(), b"old-nr")

    def test_missing_reshade_dir_is_a_noop(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            _, xxmi, package, _ = make_tree(base)
            runtime = package / "WWMI" / "reshade" / "nvngx_dlssnr.dll"
            import shutil

            shutil.rmtree(xxmi / "WWMI" / "reshade")
            self.assertEqual(
                ensure_managed_reshade(xxmi / "WWMI", package.parent, runtime), []
            )


if __name__ == "__main__":
    unittest.main()
