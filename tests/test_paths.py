from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from wuwa_dx12_launcher.core.config import AppConfig
from wuwa_dx12_launcher.core.paths import (
    build_game_paths,
    check_environment,
    clean_path_input,
    detect_addon,
    detect_tiers,
    find_wwmi_near,
    inspect_reshade_log,
    is_game_root,
    is_xxmi_ready,
    missing_xxmi_parts,
    normalize_game_path,
    parse_reshade_addon_path,
    validate_wwmi_dir,
    wwmi_version,
)


def make_game(root: Path) -> None:
    (root / "Client" / "Binaries" / "Win64").mkdir(parents=True, exist_ok=True)
    (root / "Client" / "Content" / "HD").mkdir(parents=True, exist_ok=True)
    (root / "Client" / "Content" / "UHD").mkdir(parents=True, exist_ok=True)
    (root / "Engine").mkdir(parents=True, exist_ok=True)
    (root / "Wuthering Waves.exe").write_bytes(b"MZ")


def make_wwmi(base: Path) -> Path:
    wwmi = base / "WWMI"
    (wwmi / "Core" / "WWMI").mkdir(parents=True)
    (wwmi / "d3dx.ini").write_text("[Loader]\n", encoding="utf-8")
    (wwmi / "Core" / "WWMI" / "WuWa-Model-Importer.ini").write_text(
        "global $wwmi_version = 1.2.3\n", encoding="utf-8"
    )
    return wwmi


def make_addon(win64: Path) -> None:
    win64.mkdir(parents=True, exist_ok=True)
    (win64 / "dxgi.dll").write_bytes(b"dummy")
    (win64 / "wwmi_dx12.addon64").write_bytes(b"addon")
    (win64 / "wwmi_dx12").mkdir()
    (win64 / "wwmi_dx12" / "IbVbHash.cso").write_bytes(b"cso")
    (win64 / "wwmi_dx12" / "dxc").mkdir()
    (win64 / "wwmi_dx12" / "dxc" / "dxcompiler.dll").write_bytes(b"dxc")


class PathTests(unittest.TestCase):
    def test_game_root_and_normalize(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "Wuthering Waves Game"
            make_game(root)
            self.assertTrue(is_game_root(root))
            self.assertEqual(normalize_game_path(root), root.resolve())
            self.assertEqual(
                normalize_game_path(root / "Client" / "Binaries" / "Win64"),
                root.resolve(),
            )
            self.assertEqual(
                normalize_game_path(root / "Wuthering Waves.exe"), root.resolve()
            )
            paths = build_game_paths(root)
            self.assertEqual(paths.win64, root / "Client" / "Binaries" / "Win64")

    def test_tiers(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "Wuthering Waves Game"
            make_game(root)
            tiers = detect_tiers(root)
            self.assertEqual([tier.name for tier in tiers if tier.installed], ["uhd", "hd"])

    def test_wwmi_validation(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            wwmi = make_wwmi(Path(temp))
            self.assertTrue(validate_wwmi_dir(wwmi))
            self.assertEqual(wwmi_version(wwmi), "1.2.3")

    def test_reshade_addon_path(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            win64 = Path(temp) / "Win64"
            win64.mkdir()
            (win64 / "ReShade.ini").write_text(
                "[ADDON]\nAddonPath=addons\n", encoding="utf-8"
            )
            addon_dir, ini = parse_reshade_addon_path(win64)
            self.assertEqual(addon_dir, (win64 / "addons").resolve())
            self.assertEqual(ini, win64 / "ReShade.ini")

    def test_check_environment_ready(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            root = base / "Wuthering Waves Game"
            make_game(root)
            wwmi = make_wwmi(base)
            make_addon(root / "Client" / "Binaries" / "Win64")

            config = AppConfig(game_root=str(root), wwmi_dir=str(wwmi))
            with patch(
                "wuwa_dx12_launcher.core.paths.get_file_version_info",
                return_value={"ProductName": "ReShade", "FileVersion": "6.8.1.0"},
            ):
                report = check_environment(config)
            self.assertTrue(report.ready)
            self.assertEqual(report.selected_tier, "hd")
            self.assertEqual(report.issues, [])

    def test_user_selected_tier_is_not_overridden(self) -> None:
        # 目录检测会把 UHD 和 HD 都算成已安装；用户手选 uhd 时不能被
        # 自动检测改回 hd，否则游戏会去找没装的 HD 资源。
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            root = base / "Wuthering Waves Game"
            make_game(root)
            wwmi = make_wwmi(base)
            make_addon(root / "Client" / "Binaries" / "Win64")
            config = AppConfig(
                game_root=str(root),
                wwmi_dir=str(wwmi),
                resource_tier="uhd",
                resource_tier_user_set=True,
            )
            with patch(
                "wuwa_dx12_launcher.core.paths.get_file_version_info",
                return_value={"ProductName": "ReShade", "FileVersion": "6.8.1.0"},
            ):
                report = check_environment(config)
            self.assertEqual(report.selected_tier, "uhd")

    def test_reshade_log_limited_addon(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            win64 = Path(temp)
            (win64 / "ReShade.log").write_text(
                "Initializing crosire's ReShade version '6.8.0.2158'\n"
                "Searching for add-ons (*.addon, *.addon64) in 'x' ...\n"
                "Skipped loading add-on from 'x\\wwmi_dx12.addon64' because this build "
                "of ReShade has only limited add-on functionality.\n",
                encoding="utf-8",
            )
            status, detail = inspect_reshade_log(win64)
            self.assertEqual(status, "limited")
            self.assertIn("add-on", detail)

    def test_reshade_log_loaded_addon(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            win64 = Path(temp)
            (win64 / "ReShade.log").write_text(
                "Initializing crosire's ReShade version '6.8.0.3'\n"
                "Searching for add-ons (*.addon, *.addon64) in 'x' ...\n"
                "Loading add-on from 'x\\wwmi_dx12.addon64' ...\n",
                encoding="utf-8",
            )
            status, detail = inspect_reshade_log(win64)
            self.assertEqual(status, "loaded")
            self.assertIn("已", detail)

    def test_reshade_log_newer_dll_is_unknown(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            win64 = Path(temp)
            log = win64 / "ReShade.log"
            log.write_text(
                "Initializing crosire's ReShade version '6.8.0.2158'\n"
                "Skipped loading add-on from 'x\\wwmi_dx12.addon64' because this build "
                "of ReShade has only limited add-on functionality.\n",
                encoding="utf-8",
            )
            dll = win64 / "dxgi.dll"
            dll.write_bytes(b"new")
            log_mtime = log.stat().st_mtime
            os.utime(dll, (log_mtime + 10, log_mtime + 10))
            status, detail = inspect_reshade_log(win64)
            self.assertEqual(status, "unknown")
            self.assertIn("早于", detail)

    def test_detect_addon_reports_limited_build(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            win64 = Path(temp)
            (win64 / "wwmi_dx12.addon64").write_bytes(b"addon")
            (win64 / "wwmi_dx12" / "dxc").mkdir(parents=True)
            (win64 / "wwmi_dx12" / "IbVbHash.cso").write_bytes(b"cso")
            (win64 / "wwmi_dx12" / "dxc" / "dxcompiler.dll").write_bytes(b"dxc")
            (win64 / "ReShade.log").write_text(
                "Initializing crosire's ReShade version '6.8.0.2158'\n"
                "Skipped loading add-on from 'x\\wwmi_dx12.addon64' because this build "
                "of ReShade has only limited add-on functionality.\n",
                encoding="utf-8",
            )
            info = detect_addon(win64, win64)
            self.assertFalse(info.build_supported)
            self.assertEqual(info.log_status, "limited")

    def test_check_environment_dxgi_conflict(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            root = base / "Wuthering Waves Game"
            make_game(root)
            wwmi = make_wwmi(base)
            make_addon(root / "Client" / "Binaries" / "Win64")
            config = AppConfig(game_root=str(root), wwmi_dir=str(wwmi))
            with patch(
                "wuwa_dx12_launcher.core.paths.get_file_version_info",
                return_value={"ProductName": "OtherProxy", "FileVersion": "1.0"},
            ):
                report = check_environment(config)
            self.assertFalse(report.ready)
            self.assertEqual(report.issues[0].code, "E006")


    def test_find_wwmi_near_recovers_inner_folders(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            wwmi = make_wwmi(base)
            (wwmi / "Mods").mkdir()
            self.assertEqual(find_wwmi_near(wwmi / "Mods"), wwmi.resolve())
            self.assertEqual(find_wwmi_near(wwmi / "Core"), wwmi.resolve())

    def test_find_wwmi_near_recovers_launcher_root(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "WuWaLauncher"
            wwmi = root / "data" / "XXMI" / "WWMI"
            (wwmi / "Core" / "WWMI").mkdir(parents=True)
            (wwmi / "d3dx.ini").write_text("[Loader]\n", encoding="utf-8")
            self.assertEqual(find_wwmi_near(root), wwmi.resolve())
            self.assertEqual(find_wwmi_near(root / "data"), wwmi.resolve())

    def test_missing_xxmi_parts(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "XXMI"
            (root / "WWMI" / "Core" / "WWMI").mkdir(parents=True)
            (root / "WWMI" / "d3dx.ini").write_text("[Loader]\n", encoding="utf-8")
            (root / "Resources" / "Bin").mkdir(parents=True)
            (root / "Resources" / "Bin" / "XXMI Launcher.exe").write_bytes(b"MZ")
            self.assertEqual(
                missing_xxmi_parts(root),
                ["d3d11.dll", "d3dcompiler_47.dll", "reshade\\d3d12.dll"],
            )
            self.assertFalse(is_xxmi_ready(root))
            (root / "WWMI" / "d3d11.dll").write_bytes(b"wwmi")
            (root / "WWMI" / "d3dcompiler_47.dll").write_bytes(b"compiler")
            (root / "WWMI" / "reshade").mkdir()
            (root / "WWMI" / "reshade" / "d3d12.dll").write_bytes(b"reshade")
            self.assertEqual(missing_xxmi_parts(root), [])
            self.assertTrue(is_xxmi_ready(root))

    def test_find_wwmi_near_returns_none(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            empty = Path(temp) / "empty"
            empty.mkdir()
            self.assertIsNone(find_wwmi_near(empty))


class CleanPathInputTests(unittest.TestCase):
    def test_strips_explorer_copy_quotes(self) -> None:
        self.assertEqual(
            clean_path_input('"D:\\XXMI\\WWMI"'), "D:\\XXMI\\WWMI"
        )
        self.assertEqual(
            clean_path_input("  'D:\\模组\\WWMI'  "), "D:\\模组\\WWMI"
        )

    def test_expands_environment_variables(self) -> None:
        with patch.dict(os.environ, {"WUWA_TEST_ROOT": "D:\\XXMI"}):
            self.assertEqual(
                clean_path_input("%WUWA_TEST_ROOT%\\WWMI"), "D:\\XXMI\\WWMI"
            )

    def test_keeps_chinese_characters(self) -> None:
        self.assertEqual(
            clean_path_input("D:\\mod管理器\\WWMI"), "D:\\mod管理器\\WWMI"
        )


if __name__ == "__main__":
    unittest.main()
