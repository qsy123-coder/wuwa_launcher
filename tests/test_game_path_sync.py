from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from wuwa_dx12_launcher.core import overtone_mode
from wuwa_dx12_launcher.core.config import AppConfig
from wuwa_dx12_launcher.core.errors import AppError
from wuwa_dx12_launcher.core.overtone_mode import (
    OvertoneLauncher,
    ensure_overtone_install,
    ensure_overtone_library,
)
from wuwa_dx12_launcher.core.paths import build_game_paths
from wuwa_dx12_launcher.core.timbre_client import (
    TimbreClient,
    TimbreCommandError,
)
from wuwa_dx12_launcher.core.timbre_service import TimbreService
from tests.test_timbre_client import make_client


def make_game(base: Path) -> Path:
    root = base / "Wuthering Waves Game"
    win64 = root / "Client" / "Binaries" / "Win64"
    win64.mkdir(parents=True)
    (root / "Wuthering Waves.exe").write_bytes(b"MZ")
    (win64 / "Client-Win64-Shipping.exe").write_bytes(b"MZ")
    return root


class TimbreGameFolderSyncTests(unittest.TestCase):
    def _write_config(self, client: TimbreClient, data: dict) -> Path:
        path = client.game_config_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def test_stale_game_folder_is_synced_while_library_is_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            client = make_client(base)
            old_game = base / "Old Game"
            new_game = base / "KuroGames" / "Wuthering Waves Game"
            new_game.mkdir(parents=True)
            path = self._write_config(
                client,
                {
                    "mods_root": str(base / "CustomMods"),
                    "game_folder": str(old_game),
                    "loader": {"asked": "D:/XXMI/WWMI"},
                    "enable_on_import": False,
                },
            )
            changed = client.ensure_game_provision(
                library=base / "OtherMods", install=new_game
            )
            self.assertTrue(changed)
            data = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(data["game_folder"], str(new_game))
            self.assertEqual(data["mods_root"], str(base / "CustomMods"))
            self.assertEqual(data["loader"], {"asked": "D:/XXMI/WWMI"})
            self.assertIs(data["enable_on_import"], False)
            # Second call is a no-op.
            self.assertFalse(
                client.ensure_game_provision(install=new_game)
            )

    def test_nonexistent_install_does_not_clobber_existing_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            client = make_client(base)
            old_game = base / "Old Game"
            old_game.mkdir()
            path = self._write_config(
                client,
                {"mods_root": str(base / "Mods"), "game_folder": str(old_game)},
            )
            changed = client.ensure_game_provision(
                install=base / "Missing Game"
            )
            self.assertFalse(changed)
            data = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(data["game_folder"], str(old_game))

    def test_service_provision_stands_down_when_game_config_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            client = make_client(base)
            new_game = base / "New Game"
            new_game.mkdir()
            path = self._write_config(
                client,
                {"mods_root": str(base / "Mods"), "game_folder": str(base / "Old")},
            )
            service = TimbreService(client)
            with mock.patch.object(client, "stand_down") as stand_down:
                report = service.provision(install=new_game)
            self.assertTrue(report["game_config_changed"])
            stand_down.assert_called_once_with()
            self.assertEqual(
                json.loads(path.read_text(encoding="utf-8"))["game_folder"],
                str(new_game),
            )
            with mock.patch.object(client, "stand_down") as stand_down2:
                report2 = service.provision(install=new_game)
            self.assertFalse(report2["game_config_changed"])
            stand_down2.assert_not_called()


class OvertoneSettingsInstallSyncTests(unittest.TestCase):
    def test_stale_install_is_synced_preserving_library_and_crlf(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            ini = base / "Overtone" / "settings.ini"
            ini.parent.mkdir(parents=True)
            old_game = base / "D" / "Old Game"
            new_game = base / "D" / "KuroGames Launcher" / "Wuthering Waves Game"
            new_game.mkdir(parents=True)
            crlf = "\r\n"
            ini.write_text(
                crlf.join(
                    [
                        "[Overtone]",
                        "Language=zh-CN",
                        "",
                        "[Game.wuwa]",
                        f"Library={base / 'Mods'}",
                        f"Install={old_game}",
                        "Organize=1",
                        "StartClientDirectly=1",
                        "LaunchArguments=-krqlv=hd",
                        "",
                    ]
                ),
                encoding="utf-8",
                newline="",
            )
            self.assertTrue(ensure_overtone_install(new_game, path=ini))
            raw = ini.read_bytes().decode("utf-8")
            self.assertIn(f"Install={new_game}", raw)
            self.assertIn(f"Library={base / 'Mods'}", raw)
            self.assertIn("StartClientDirectly=1", raw)
            self.assertIn("\r\n", raw)
            self.assertNotIn(f"Install={old_game}", raw)
            # Already current -> no rewrite.
            self.assertFalse(ensure_overtone_install(new_game, path=ini))

    def test_missing_install_dir_keeps_old_value_and_missing_file_is_noop(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            ini = base / "Overtone" / "settings.ini"
            ini.parent.mkdir(parents=True)
            ini.write_text(
                "[Game.wuwa]\nInstall=C:\\Old Game\nLibrary=C:\\Mods\n",
                encoding="utf-8",
            )
            self.assertFalse(
                ensure_overtone_install(base / "Missing Game", path=ini)
            )
            self.assertIn("Install=C:\\Old Game", ini.read_text(encoding="utf-8"))
            self.assertFalse(
                ensure_overtone_install(base, path=base / "missing.ini")
            )

    def test_ensure_overtone_library_also_updates_stale_install(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            appdata = base / "appdata"
            mods = base / "Mods"
            mods.mkdir()
            new_game = base / "KuroGames" / "Wuthering Waves Game"
            new_game.mkdir(parents=True)
            ini = appdata / "Overtone" / "settings.ini"
            ini.parent.mkdir(parents=True)
            other_lib = base / "OtherLib"
            other_lib.mkdir()
            ini.write_text(
                "\r\n".join(
                    [
                        "[Overtone]",
                        "Settings=2",
                        "",
                        "[Game.wuwa]",
                        f"Library={other_lib}",
                        r"Install=D:\Old Game",
                        "Organize=1",
                        "",
                    ]
                ),
                encoding="utf-8",
                newline="",
            )
            with mock.patch.dict(os.environ, {"APPDATA": str(appdata)}):
                ensure_overtone_library(mods, new_game)
            text = ini.read_text(encoding="utf-8")
            self.assertIn(f"Library={other_lib}", text)
            self.assertIn(f"Install={new_game}", text)


class _FakeProvisionClient:
    def __init__(self) -> None:
        self.stand_down_calls = 0

    def stand_down(self) -> None:
        self.stand_down_calls += 1


class _FakeProvisionService:
    def __init__(self, changed: bool = False) -> None:
        self.client = _FakeProvisionClient()
        self.changed = changed
        self.calls: list[tuple] = []

    def provision(self, library=None, install=None):
        self.calls.append((library, install))
        return {"game_config_changed": self.changed}

    def game_config(self):
        return {}


class _NotFoundDeployService:
    def deploy(self):
        raise TimbreCommandError(
            "deploy_runtime",
            "NotFound",
            "not found: no Wuthering Waves install is set; choose its folder in Settings",
        )

    def game_config(self):
        return {}


class NativeProvisionSyncTests(unittest.TestCase):
    def test_native_provision_syncs_overtone_settings_and_timbre_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            appdata = base / "appdata"
            game_root = make_game(base)
            ini = appdata / "Overtone" / "settings.ini"
            ini.parent.mkdir(parents=True)
            ini.write_text(
                "[Game.wuwa]\r\n"
                "Library=" + str(base / "Mods") + "\r\n"
                "Install=D:\\Old Game\r\n"
                "Organize=1\r\n",
                encoding="utf-8",
                newline="",
            )
            config = AppConfig(
                overtone_native_backend=True,
                wwmi_dir=str(base / "WWMI"),
            )
            launcher = OvertoneLauncher(
                config, build_game_paths(game_root)
            )
            service = _FakeProvisionService(changed=True)
            with (
                mock.patch.dict(os.environ, {"APPDATA": str(appdata)}),
                mock.patch.object(launcher, "native_service", return_value=service),
                mock.patch.object(launcher, "_preferred_library", return_value=None),
            ):
                launcher.native_provision()
            self.assertEqual(service.calls[0][1], game_root)
            text = ini.read_text(encoding="utf-8")
            self.assertIn(f"Install={game_root}", text)
            self.assertIn(f"Library={base / 'Mods'}", text)
            self.assertGreaterEqual(service.client.stand_down_calls, 1)

    def test_native_deploy_not_found_hints_at_game_install_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            game_root = make_game(base)
            launcher = OvertoneLauncher(
                AppConfig(overtone_native_backend=True),
                build_game_paths(game_root),
            )
            with (
                mock.patch.object(launcher, "native_provision"),
                mock.patch.object(
                    launcher,
                    "_upgrade_legacy_library_descriptions",
                    return_value=[],
                ),
                mock.patch.object(
                    launcher, "native_service", return_value=_NotFoundDeployService()
                ),
            ):
                with self.assertRaises(AppError) as ctx:
                    launcher.native_deploy()
            err = ctx.exception
            self.assertEqual(err.code, "E030")
            self.assertIn("Timbre 未识别到游戏安装目录", err.hint or "")
            self.assertIn("no Wuthering Waves install is set", err.detail or "")
            self.assertIsInstance(err.__cause__, TimbreCommandError)


if __name__ == "__main__":
    unittest.main()
