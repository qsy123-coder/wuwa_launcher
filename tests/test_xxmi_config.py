from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from wuwa_dx12_launcher.core.dx11_injector import Dx11Launcher
from wuwa_dx12_launcher.core.models import GamePaths
from wuwa_dx12_launcher.core.xxmi_security import load_public_key, verify


class XxmiConfigSyncTests(unittest.TestCase):
    def test_selected_xxmi_gets_game_folder_and_signed_d3d12(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            xxmi = base / "picked" / "XXMI"
            wwmi = xxmi / "WWMI"
            (wwmi / "reshade").mkdir(parents=True)
            (wwmi / "d3dx.ini").write_text("[Loader]\n", encoding="utf-8")
            (wwmi / "d3d11.dll").write_bytes(b"loader")
            d3d12 = wwmi / "reshade" / "d3d12.dll"
            d3d12.write_bytes(b"reshade")
            (xxmi / "XXMI Launcher Config.json").write_text(
                json.dumps(
                    {
                        "Importers": {
                            "WWMI": {
                                "Importer": {
                                    "game_folder": r"C:\Old\Wuthering Waves Game",
                                    "extra_libraries": "",
                                    "extra_libraries_enabled": True,
                                    "deployed_migoto_signatures": {"d3d11.dll": "sig"},
                                }
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )
            game_root = base / "game" / "Wuthering Waves Game"
            game_root.mkdir(parents=True)
            game = GamePaths(
                root=game_root,
                exe=game_root / "Wuthering Waves.exe",
                win64=game_root / "Client" / "Binaries" / "Win64",
                engine_ini=game_root / "Engine.ini",
                user_engine_ini=game_root / "UserEngine.ini",
                content_dir=game_root / "Content",
            )
            launcher = Dx11Launcher(object(), game, wwmi, process_guard=object())

            launcher._sync_xxmi_config("hd")

            data = json.loads((xxmi / "XXMI Launcher Config.json").read_text("utf-8"))
            importer = data["Importers"]["WWMI"]["Importer"]
            self.assertEqual(importer["game_folder"], str(game_root))
            self.assertEqual(importer["importer_folder"], str(wwmi))
            self.assertEqual(importer["extra_libraries"], str(d3d12))
            self.assertTrue(importer["extra_libraries_enabled"])
            self.assertEqual(importer["deployed_migoto_signatures"], {"d3d11.dll": "sig"})
            public = xxmi / "Resources" / "Security" / "public_key.der"
            self.assertTrue(
                verify(
                    public,
                    importer["extra_libraries_signature"],
                    str(d3d12).encode("utf-8"),
                )
            )
            load_public_key(public)

    def test_custom_injection_libraries_are_preserved(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            xxmi = base / "picked" / "XXMI"
            wwmi = xxmi / "WWMI"
            (wwmi / "reshade").mkdir(parents=True)
            (wwmi / "d3dx.ini").write_text("[Loader]\n", encoding="utf-8")
            (wwmi / "d3d11.dll").write_bytes(b"loader")
            d3d12 = wwmi / "reshade" / "d3d12.dll"
            d3d12.write_bytes(b"reshade")
            custom1 = base / "MyInject" / "capture.dll"
            custom2 = base / "MyInject" / "overlay.dll"
            (xxmi / "XXMI Launcher Config.json").write_text(
                json.dumps(
                    {
                        "Importers": {
                            "WWMI": {
                                "Importer": {
                                    "extra_libraries": "\n".join(
                                        [
                                            str(custom1),
                                            str(wwmi / "d3d11.dll"),
                                            str(d3d12),
                                            str(custom2),
                                        ]
                                    )
                                }
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )
            game_root = base / "game" / "Wuthering Waves Game"
            game_root.mkdir(parents=True)
            game = GamePaths(
                root=game_root,
                exe=game_root / "Wuthering Waves.exe",
                win64=game_root / "Client" / "Binaries" / "Win64",
                engine_ini=game_root / "Engine.ini",
                user_engine_ini=game_root / "UserEngine.ini",
                content_dir=game_root / "Content",
            )
            launcher = Dx11Launcher(object(), game, wwmi, process_guard=object())

            launcher._sync_xxmi_config("hd")

            data = json.loads((xxmi / "XXMI Launcher Config.json").read_text("utf-8"))
            importer = data["Importers"]["WWMI"]["Importer"]
            self.assertEqual(
                importer["extra_libraries"].splitlines(),
                [str(d3d12), str(custom1), str(custom2)],
            )
            public = xxmi / "Resources" / "Security" / "public_key.der"
            self.assertTrue(
                verify(
                    public,
                    importer["extra_libraries_signature"],
                    importer["extra_libraries"].encode("utf-8"),
                )
            )


if __name__ == "__main__":
    unittest.main()
