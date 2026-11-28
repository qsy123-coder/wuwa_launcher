from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from wuwa_dx12_launcher.core.config import AppConfig
from wuwa_dx12_launcher.core.ini_manager import IniDocument
from wuwa_dx12_launcher.core.mode_assets import ModeAssetStore
from wuwa_dx12_launcher.core.paths import build_game_paths
from wuwa_dx12_launcher.core.reshade_filters import (
    CHAIN_PROXY_NAME,
    ReshadeFilters,
    split_paths,
)


def make_tree(base: Path) -> tuple[Path, Path]:
    root = base / "Wuthering Waves Game"
    win64 = root / "Client" / "Binaries" / "Win64"
    win64.mkdir(parents=True)
    (root / "Wuthering Waves.exe").write_bytes(b"MZ")
    reshade = base / "wwmi" / "reshade"
    (reshade / "reshade-shaders" / "Shaders").mkdir(parents=True)
    (reshade / "reshade-shaders" / "Textures").mkdir(parents=True)
    (base / "wwmi" / "d3dx.ini").write_text("[Loader]\n", encoding="utf-8")
    return root, base / "wwmi"


class SplitPathsTests(unittest.TestCase):
    def test_semicolons_and_newlines(self) -> None:
        self.assertEqual(
            split_paths("A;B\nC|D"), ["A", "B", "C", "D"]
        )

    def test_empty(self) -> None:
        self.assertEqual(split_paths(""), [])
        self.assertEqual(split_paths(" ; ; "), [])


class ApplyTests(unittest.TestCase):
    def test_merges_paths_and_sets_preset(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root, wwmi = make_tree(base)
            game = build_game_paths(root)
            preset = base / "presets" / "柔和.ini"
            preset.parent.mkdir()
            preset.write_text("Techniques=\n", encoding="utf-8")
            ini = wwmi / "reshade" / "ReShade.ini"
            ini.write_text(
                "[GENERAL]\nEffectSearchPaths=.\\old\\**\nPerformanceMode=2\n"
                "PresetPath=old.ini\n\n[INPUT]\nKeyOverlay=36,0,0,0\n",
                encoding="utf-8",
            )
            config = AppConfig(reshade_enabled=True, reshade_preset=str(preset))
            result = ReshadeFilters(config, game, wwmi).apply_for_launch("dx11")
            self.assertTrue(result["applied"])
            doc = IniDocument.load(ini)
            shaders = doc.get("GENERAL", "EffectSearchPaths")
            self.assertIn(".\\old\\**", shaders)
            self.assertIn("reshade-shaders\\Shaders\\**", shaders)
            self.assertEqual(doc.get("GENERAL", "PresetPath"), str(preset))
            self.assertEqual(doc.get("GENERAL", "PerformanceMode"), "2")
            self.assertEqual(doc.get("INPUT", "KeyOverlay"), "36,0,0,0")

    def test_disabled_leaves_file_untouched(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root, wwmi = make_tree(base)
            game = build_game_paths(root)
            ini = wwmi / "reshade" / "ReShade.ini"
            ini.write_text("[GENERAL]\nPresetPath=keep.ini\n", encoding="utf-8")
            before = ini.read_bytes()
            config = AppConfig(reshade_enabled=False)
            result = ReshadeFilters(config, game, wwmi).apply_for_launch("dx11")
            self.assertFalse(result["applied"])
            self.assertEqual(ini.read_bytes(), before)

    def test_preset_name_resolved_from_dirs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root, wwmi = make_tree(base)
            game = build_game_paths(root)
            presets = base / "my-presets"
            presets.mkdir()
            target = presets / "Cinematic.ini"
            target.write_text("Techniques=\n", encoding="utf-8")
            config = AppConfig(
                reshade_enabled=True,
                reshade_preset="Cinematic",
                reshade_preset_dirs=str(presets),
            )
            filters = ReshadeFilters(config, game, wwmi)
            self.assertEqual(filters.resolve_preset(), target)
            self.assertTrue(
                any(item.path == target for item in filters.list_presets())
            )


class LightPresetTests(unittest.TestCase):
    def _apply(self, tmp: Path, chained: bool, light: bool = True):
        base = tmp
        root, wwmi = make_tree(base)
        game = build_game_paths(root)
        user_preset = base / "heavy.ini"
        user_preset.write_text("Techniques=MXAO@qUINT_mxao.fx\n", encoding="utf-8")
        config = AppConfig(
            reshade_enabled=True,
            reshade_preset=str(user_preset),
            reshade_light_for_overtone=light,
        )
        ini = wwmi / "reshade" / "ReShade.ini"
        ini.write_text("[GENERAL]\nPresetPath=heavy.ini\n", encoding="utf-8")
        filters = ReshadeFilters(
            config, game, wwmi, presets_dir=base / "app-presets"
        )
        result = filters.apply("dx11", chained=chained)
        return result, IniDocument.load(ini)

    def test_chained_uses_light_preset(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            result, doc = self._apply(base, chained=True)
            preset = Path(doc.get("GENERAL", "PresetPath"))
            self.assertEqual(preset.name, "WuWa Overtone Light.ini")
            text = preset.read_text(encoding="utf-8")
            self.assertIn("Clarity@Clarity.fx", text)
            techniques = [
                line for line in text.splitlines() if line.startswith("Techniques=")
            ]
            self.assertEqual(len(techniques), 1)
            self.assertNotIn("MXAO", techniques[0])
            self.assertNotIn("SuperDepth3D", techniques[0])
            self.assertEqual(doc.get("GENERAL", "PerformanceMode"), "1")
            self.assertEqual(doc.get("GENERAL", "SkipLoadingDisabledEffects"), "1")
            self.assertTrue(result["applied"])

    def test_plain_run_keeps_user_preset(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            _, doc = self._apply(base, chained=False)
            self.assertTrue(
                doc.get("GENERAL", "PresetPath").endswith("heavy.ini")
            )
            self.assertNotEqual(doc.get("GENERAL", "PerformanceMode"), "1")

    def test_light_can_be_disabled(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            _, doc = self._apply(base, chained=True, light=False)
            self.assertTrue(
                doc.get("GENERAL", "PresetPath").endswith("heavy.ini")
            )


class ChainPlanTests(unittest.TestCase):
    def _staged_store(self, base: Path, root: Path, wwmi: Path, **kwargs) -> ModeAssetStore:
        from wuwa_dx12_launcher.core.overtone_mode import OVERTONE_WIN64_FILES

        game = build_game_paths(root)
        store = ModeAssetStore(
            base / "appdata",
            game,
            wwmi,
            require_legacy_proxy=False,
            overtone_allow_drift=True,
            **kwargs,
        )
        store.overtone.mkdir(parents=True)
        for name in OVERTONE_WIN64_FILES:
            (store.overtone / name).write_bytes(b"runtime")
        return store

    def test_overtone_plan_installs_chain_proxy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root, wwmi = make_tree(base)
            proxy = base / "dxgi.dll"
            proxy.write_bytes(b"MZ-fake")
            store = self._staged_store(
                base,
                root,
                wwmi,
                reshade_chain=True,
                reshade_chain_source=proxy,
            )
            with patch(
                "wuwa_dx12_launcher.core.mode_assets.is_reshade_proxy",
                return_value=True,
            ):
                plan = store.overtone_plan()
            installs = {
                item.target.name: item.source
                for item in plan.files
                if item.action == "install"
            }
            self.assertEqual(installs.get(CHAIN_PROXY_NAME), proxy)

    def test_chain_disabled_removes_proxy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root, wwmi = make_tree(base)
            store = self._staged_store(base, root, wwmi)
            plan = store.overtone_plan()
            removes = {
                item.target.name for item in plan.files if item.action == "remove"
            }
            self.assertIn(CHAIN_PROXY_NAME, removes)


if __name__ == "__main__":
    unittest.main()
