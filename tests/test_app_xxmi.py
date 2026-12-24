from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

from wuwa_dx12_launcher.app import Application
from wuwa_dx12_launcher.core.config import AppConfig
from wuwa_dx12_launcher.core.portable_paths import PortablePaths


def make_bundle(base: Path) -> PortablePaths:
    paths = PortablePaths(root=base, payload=base / "payload", data=base / "data")
    xxmi = paths.xxmi
    (xxmi / "WWMI" / "reshade").mkdir(parents=True)
    (xxmi / "WWMI" / "d3dx.ini").write_bytes(b"d3dx")
    (xxmi / "WWMI" / "d3d11.dll").write_bytes(b"d3d11")
    (xxmi / "WWMI" / "d3dcompiler_47.dll").write_bytes(b"compiler")
    (xxmi / "WWMI" / "reshade" / "d3d12.dll").write_bytes(b"d3d12")
    (xxmi / "Resources" / "Bin").mkdir(parents=True)
    (xxmi / "Resources" / "Bin" / "XXMI Launcher.exe").write_bytes(b"exe")
    return paths


class AvoidNonAsciiXxmiTests(unittest.TestCase):
    def test_keeps_cjk_xxmi_instead_of_silently_switching(self) -> None:
        """The settings window must not be overridden at prepare time.

        A first-time user picking ``D:\\mod管理器\\WWMI`` saw the field snap
        back to the bundled tree with no error.  The launcher now keeps the
        choice and only logs a warning; a real launch failure still offers the
        bundle through ``prefer_bundled_xxmi``.
        """
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            paths = make_bundle(base)
            chosen = base / "新建文件夹" / "XXMI" / "WWMI"
            app = object.__new__(Application)
            app.portable = paths
            app.config = AppConfig(
                wwmi_dir=str(chosen),
                xxmi_exe=str(chosen.parent / "Resources" / "Bin" / "XXMI Launcher.exe"),
                bootstrapped=True,
                use_bundled_xxmi=False,
            )
            saved: list[bool] = []
            app.save_config = lambda: saved.append(True)  # type: ignore[method-assign]

            app._avoid_non_ascii_xxmi()

            self.assertEqual(app.config.wwmi_dir, str(chosen))
            self.assertEqual(
                app.config.xxmi_exe,
                str(chosen.parent / "Resources" / "Bin" / "XXMI Launcher.exe"),
            )
            self.assertFalse(app.config.use_bundled_xxmi)
            self.assertEqual(saved, [])

    def test_launch_fallback_switches_custom_to_bundle(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            paths = make_bundle(base)
            app = object.__new__(Application)
            app.portable = paths
            app.config = AppConfig(
                wwmi_dir=str(base / "XXMI" / "WWMI"),
                xxmi_exe=str(base / "XXMI" / "Resources" / "Bin" / "XXMI Launcher.exe"),
                bootstrapped=True,
            )
            saved: list[bool] = []
            app.save_config = lambda: saved.append(True)  # type: ignore[method-assign]

            self.assertTrue(app.prefer_bundled_xxmi())
            self.assertEqual(app.config.wwmi_dir, str(paths.xxmi / "WWMI"))
            self.assertTrue(app.config.use_bundled_xxmi)
            self.assertEqual(saved, [True])
            self.assertFalse(app.prefer_bundled_xxmi())

    def test_launch_fallback_releases_unreleased_bundle(self) -> None:
        """A fresh portable reuses C:\\XXMI and never extracts data\\XXMI.

        The E021 fallback must still switch to the bundled tree (bootstrap
        releases it) instead of skipping to the runtime swap, which is what
        the PC114-...-201952 package showed.
        """
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            paths = make_bundle(base)
            shutil.move(str(paths.xxmi), str(paths.payload / "XXMI"))
            self.assertFalse(paths.xxmi.exists())

            app = object.__new__(Application)
            app.portable = paths
            app.config = AppConfig(
                wwmi_dir=str(base / "XXMI" / "WWMI"),
                xxmi_exe=str(base / "XXMI" / "Resources" / "Bin" / "XXMI Launcher.exe"),
                bootstrapped=True,
            )
            saved: list[bool] = []
            app.save_config = lambda: saved.append(True)  # type: ignore[method-assign]

            self.assertTrue(app.prefer_bundled_xxmi())
            self.assertEqual(app.config.wwmi_dir, str(paths.xxmi / "WWMI"))
            self.assertTrue(app.config.use_bundled_xxmi)
            self.assertFalse(app.config.bootstrapped)
            self.assertEqual(saved, [True])

    def test_launch_fallback_skips_when_payload_bundle_incomplete(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            paths = PortablePaths(root=base, payload=base / "payload", data=base / "data")
            (paths.payload / "XXMI" / "WWMI").mkdir(parents=True)
            app = object.__new__(Application)
            app.portable = paths
            app.config = AppConfig(
                wwmi_dir=str(base / "XXMI" / "WWMI"),
                bootstrapped=True,
            )
            app.save_config = lambda: None  # type: ignore[method-assign]

            self.assertFalse(app.prefer_bundled_xxmi())
            self.assertEqual(app.config.wwmi_dir, str(base / "XXMI" / "WWMI"))

    def test_runtime_fallback_copies_universal_and_sets_marker(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            paths = make_bundle(base)
            runtimes = paths.payload / "runtimes"
            runtimes.mkdir(parents=True)
            universal = runtimes / "nvngx_dlssnr_universal.dll"
            universal.write_bytes(b"universal")
            wwmi = base / "XXMI" / "WWMI"
            (wwmi / "reshade").mkdir(parents=True)
            current = wwmi / "reshade" / "nvngx_dlssnr.dll"
            current.write_bytes(b"per-generation")

            app = object.__new__(Application)
            app.portable = paths
            app.config = AppConfig(wwmi_dir=str(wwmi), bootstrapped=True)
            app.save_config = lambda: None  # type: ignore[method-assign]

            self.assertTrue(app.runtime_fallback())
            self.assertEqual(current.read_bytes(), b"universal")
            self.assertTrue((paths.data / "force-universal-runtime").is_file())
            self.assertFalse(app.runtime_fallback())

    def test_ascii_xxmi_is_untouched(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            paths = make_bundle(base)
            original = base / "XXMI" / "WWMI"
            app = object.__new__(Application)
            app.portable = paths
            app.config = AppConfig(
                wwmi_dir=str(original),
                xxmi_exe=str(original.parent / "Resources" / "Bin" / "XXMI Launcher.exe"),
                bootstrapped=True,
            )
            app.save_config = lambda: None  # type: ignore[method-assign]

            app._avoid_non_ascii_xxmi()

            self.assertEqual(app.config.wwmi_dir, str(original))
            self.assertFalse(app.config.use_bundled_xxmi)


class LiveOvertoneIntakeTests(unittest.TestCase):
    def _app(self, base: Path):
        from wuwa_dx12_launcher.core.config import AppPaths

        paths = AppPaths(base=base / "data")
        paths.ensure()
        app = object.__new__(Application)
        app.portable = None
        app.config = AppConfig(
            mode="overtone",
            game_root=str(base / "game"),
            wwmi_dir=str(base / "WWMI"),
            overtone_auto_intake=True,
            overtone_sync_mods=True,
            overtone_shadow_intake=True,
        )
        app.paths = paths
        app.gui_window = None
        app.pending_intake = []
        app._intake_last = {}
        return app

    def test_running_game_skips_timbre_and_hints_restart(self) -> None:
        from unittest import mock

        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            library = mock.Mock(root=base / "Mods")
            (base / "Mods").mkdir()
            new_mod = base / "Mods" / "NewMod"
            new_mod.mkdir()
            app = self._app(base)
            # Legacy intake path (rollback flag); native mode returns early.
            app.config.overtone_native_backend = False

            with mock.patch.object(
                app, "overtone_deployed", return_value=True
            ), mock.patch(
                "wuwa_dx12_launcher.core.overtone_import.pending_undescribed",
                return_value=[new_mod],
            ), mock.patch(
                "wuwa_dx12_launcher.core.launcher.LaunchService.is_game_running",
                return_value=(True, "Client-Win64-Shipping.exe"),
            ), mock.patch(
                "wuwa_dx12_launcher.core.overtone_import.run_intake"
            ) as run, mock.patch(
                "wuwa_dx12_launcher.core.overtone_shadow.shadow_intake"
            ) as shadow:
                app.live_overtone_intake(library)

            # Timbre refuses while the game runs; no shadow attempt either.
            run.assert_not_called()
            shadow.assert_not_called()
            self.assertEqual(app.pending_intake, ["NewMod"])


class AlternativeWwmiHintTests(unittest.TestCase):
    def _app(self, base: Path, config: AppConfig):
        from wuwa_dx12_launcher.core.bootstrap import BootstrapService

        paths = make_bundle(base)
        app = object.__new__(Application)
        app.portable = paths
        app.config = config
        app.bootstrap = BootstrapService(paths, config)
        return app, paths

    def test_unready_installed_wwmi_is_reported(self) -> None:
        from unittest import mock

        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            custom = base / "XXMI"
            (custom / "WWMI" / "Core" / "WWMI").mkdir(parents=True)
            (custom / "WWMI" / "d3dx.ini").write_bytes(b"d3dx")
            config = AppConfig(
                wwmi_dir="",  # filled with the managed tree below
                xxmi_exe=str(
                    custom / "Resources" / "Bin" / "XXMI Launcher.exe"
                ),
                bootstrapped=True,
            )
            app, paths = self._app(base, config)
            config.wwmi_dir = str(paths.xxmi / "WWMI")

            with mock.patch(
                "wuwa_dx12_launcher.core.bootstrap.detect_xxmi_exe",
                return_value=None,
            ), mock.patch(
                "wuwa_dx12_launcher.core.bootstrap.logical_drives",
                return_value=[],
            ):
                hint = app._alternative_wwmi_hint()

            self.assertIn(str((custom / "WWMI").resolve()), hint)
            self.assertIn("高级设置", hint)

    def test_selected_custom_wwmi_has_no_hint(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            custom = base / "XXMI"
            (custom / "WWMI").mkdir(parents=True)
            app, _paths = self._app(
                base,
                AppConfig(
                    wwmi_dir=str(custom / "WWMI"),
                    bootstrapped=True,
                ),
            )
            self.assertEqual(app._alternative_wwmi_hint(), "")


if __name__ == "__main__":
    unittest.main()
