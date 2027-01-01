import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from tests.test_paths import make_game, make_wwmi
from wuwa_dx12_launcher.core.config import AppConfig, AppPaths
from wuwa_dx12_launcher.core.path_memory import remember_paths, restore_paths, suggest_paths
from wuwa_dx12_launcher.core.paths import expected_xxmi_exe
from wuwa_dx12_launcher.gui.mods_window import ModsPage


class PathMemoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.enterContext(patch.dict(os.environ, APPDATA=str(self.base)))
        self.game = self.base / "Game"
        make_game(self.game)
        self.wwmi = make_wwmi(self.base / "Custom")
        self.exe = expected_xxmi_exe(self.wwmi)
        self.exe.parent.mkdir(parents=True)
        self.exe.touch()
        self.mods = self.base / "Mods"
        self.mods.mkdir()

    def test_new_package_restores_paths_only(self):
        remember_paths(AppConfig(game_root=str(self.game), wwmi_dir=str(self.wwmi),
                                 overtone_library=str(self.mods), extra_args="private"))
        cfg = AppConfig()
        restore_paths(cfg)
        self.assertEqual(cfg.game_root, str(self.game))
        self.assertEqual(cfg.wwmi_dir, str(self.wwmi))
        self.assertEqual(cfg.xxmi_exe, str(self.exe))
        self.assertEqual(cfg.overtone_library, str(self.mods))
        self.assertNotIn("private", (AppPaths().base / "paths.json").read_text())

    def test_local_choice_wins_and_dead_cache_is_ignored(self):
        remember_paths(AppConfig(game_root=str(self.game), wwmi_dir=str(self.wwmi)))
        other = self.base / "Other"
        make_game(other)
        (self.wwmi / "d3dx.ini").unlink()
        cfg = AppConfig(game_root=str(other))
        restore_paths(cfg)
        self.assertEqual(cfg.game_root, str(other))
        self.assertFalse(cfg.wwmi_dir)

    def test_native_fallback_and_paired_exe(self):
        path = self.base / "com.timbre.app/games/wuwa/config.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"game_folder": str(self.game),
                                    "loader": {"asked": str(self.wwmi)}}))
        cfg = AppConfig()
        restore_paths(cfg)
        self.assertEqual((cfg.game_root, cfg.wwmi_dir, cfg.xxmi_exe),
                         (str(self.game), str(self.wwmi), str(self.exe)))
        self.assertEqual(suggest_paths(str(self.game), str(self.wwmi), "")[2], str(self.exe))


class ModRefreshTests(unittest.TestCase):
    def test_show_during_prefetch_queues_one_refresh(self):
        page = SimpleNamespace(_busy=True, _needs_refresh=False, refresh=Mock(),
                               after_idle=Mock(), _is_active_page=lambda: True,
                               _alive=lambda: True, buttons=[])
        ModsPage.on_show(page)
        ModsPage.on_show(page)
        page.refresh.assert_not_called()
        ModsPage._set_busy(page, False)
        ModsPage._set_busy(page, False)
        page.after_idle.assert_called_once_with(page.refresh)
