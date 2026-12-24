from __future__ import annotations

import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from wuwa_dx12_launcher.core import bootstrap as bootstrap_module
from wuwa_dx12_launcher.core.bootstrap import BootstrapService
from wuwa_dx12_launcher.core.config import AppConfig
from wuwa_dx12_launcher.core.errors import AppError, ErrorCode
from wuwa_dx12_launcher.core.mods import count_mods, count_mod_roots
from wuwa_dx12_launcher.core.paths import (
    expected_xxmi_exe,
    is_xxmi_ready,
    logical_drives,
    normalize_wwmi_selection,
)
from wuwa_dx12_launcher.core.payload import PayloadManifest, PayloadStore
from wuwa_dx12_launcher.core.portable_paths import PortablePaths
from wuwa_dx12_launcher.core.xxmi_security import (
    ensure_user_key_pair,
    normalize_extra_libraries,
    sign,
    sign_config_values,
    verify,
)


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def make_game(base: Path) -> Path:
    root = base / "Wuthering Waves Game"
    win64 = root / "Client" / "Binaries" / "Win64"
    win64.mkdir(parents=True)
    (root / "Engine").mkdir()
    (root / "Client" / "Content" / "HD").mkdir(parents=True)
    (root / "Wuthering Waves.exe").write_bytes(b"MZ")
    engine = root / "Client" / "Saved" / "Config" / "WindowsNoEditor" / "Engine.ini"
    engine.parent.mkdir(parents=True)
    engine.write_text("[SystemSettings]\n", encoding="utf-8")
    user = root / "Client" / "Config" / "UserEngine.ini"
    user.parent.mkdir(parents=True)
    user.write_text("[ConsoleVariables]\n", encoding="utf-8")
    return root


def make_payload(base: Path) -> Path:
    payload = base / "payload"
    xxmi = payload / "XXMI"
    (xxmi / "Resources" / "Bin").mkdir(parents=True)
    (xxmi / "WWMI" / "reshade").mkdir(parents=True)
    (xxmi / "WWMI" / "Mods").mkdir(parents=True)
    (xxmi / "Resources" / "Bin" / "XXMI Launcher.exe").write_bytes(b"MZ")
    (xxmi / "WWMI" / "d3dx.ini").write_text(
        "[Loader]\nloader = XXMI Launcher.exe\n", encoding="utf-8"
    )
    (xxmi / "WWMI" / "d3dx_user.ini").write_text("[Constants]\n", encoding="utf-8")
    (xxmi / "WWMI" / "d3d11.dll").write_bytes(b"wwmi")
    (xxmi / "WWMI" / "d3dcompiler_47.dll").write_bytes(b"compiler")
    (xxmi / "WWMI" / "reshade" / "d3d12.dll").write_bytes(b"reshade")
    (xxmi / "XXMI Launcher Config.json").write_text(
        json.dumps(
            {
                "Launcher": {"active_importer": "WWMI", "enabled_importers": ["WWMI"]},
                "Importers": {"WWMI": {"Importer": {}, "Migoto": {}}},
                "Security": {},
            },
            indent=4,
        ),
        encoding="utf-8",
    )

    dx12 = payload / "dx12"
    (dx12 / "wwmi_dx12" / "dxc").mkdir(parents=True)
    (dx12 / "dxgi.dll").write_bytes(b"reshade-dxgi")
    (dx12 / "wwmi_dx12.addon64").write_bytes(b"addon")
    (dx12 / "wwmi_dx12" / "IbVbHash.cso").write_bytes(b"cso")
    (dx12 / "wwmi_dx12" / "dxc" / "dxcompiler.dll").write_bytes(b"dxc")

    files = []
    for path in sorted(payload.rglob("*")):
        if path.is_file():
            files.append(
                {
                    "path": path.relative_to(payload).as_posix(),
                    "sha256": sha(path),
                    "size": path.stat().st_size,
                }
            )
    (payload / "manifest.json").write_text(
        json.dumps(
            {"schema": 1, "version": "test-1", "created": "now", "files": files},
            indent=2,
        ),
        encoding="utf-8",
    )
    return payload


class PortablePathTests(unittest.TestCase):
    def test_paths_and_data_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "app"
            root.mkdir()
            paths = PortablePaths.create(root)
            self.assertEqual(paths.data, (root / "data").resolve())
            paths.ensure()
            self.assertTrue(paths.data.is_dir())
            self.assertEqual(paths.xxmi_exe.name, "XXMI Launcher.exe")


class SecurityTests(unittest.TestCase):
    def test_generate_sign_verify_and_config(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            security = Path(temp) / "Security"
            private_path, public_path = ensure_user_key_pair(security)
            signature = sign(private_path, b"hello")
            self.assertTrue(verify(public_path, signature, b"hello"))
            self.assertFalse(verify(public_path, signature, b"other"))

            config = {"Importers": {"WWMI": {"Importer": {}}}, "Security": {}}
            extra = "a.dll\nb.dll"
            sign_config_values(config, security, extra, user="tester")
            importer = config["Importers"]["WWMI"]["Importer"]
            self.assertEqual(importer["extra_libraries"], extra)
            self.assertTrue(
                verify(
                    public_path,
                    importer["extra_libraries_signature"],
                    extra.encode("utf-8"),
                )
            )
            self.assertTrue(
                verify(
                    public_path,
                    config["Security"]["user_signature"],
                    b"tester",
                )
            )


class NormalizeTests(unittest.TestCase):
    def test_duplicate_d3d11_removed_and_signature_updated(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "XXMI"
            (root / "WWMI" / "reshade").mkdir(parents=True)
            (root / "WWMI" / "d3d11.dll").write_bytes(b"main")
            (root / "WWMI" / "reshade" / "d3d12.dll").write_bytes(b"reshade")
            security = root / "Resources" / "Security"
            private, public = ensure_user_key_pair(security)
            extra = "\n".join(
                [
                    str(root / "WWMI" / "reshade" / "d3d12.dll"),
                    str(root / "WWMI" / "d3d11.dll"),
                ]
            )
            config = {"Importers": {"WWMI": {"Importer": {}}}, "Security": {}}
            sign_config_values(config, security, extra, user="tester")
            importer = config["Importers"]["WWMI"]["Importer"]
            self.assertTrue(normalize_extra_libraries(config, root))
            expected = str(root / "WWMI" / "reshade" / "d3d12.dll")
            self.assertEqual(importer["extra_libraries"], expected)
            self.assertTrue(
                verify(
                    public,
                    importer["extra_libraries_signature"],
                    expected.encode("utf-8"),
                )
            )
            self.assertFalse(normalize_extra_libraries(config, root))


class ModsTests(unittest.TestCase):
    def test_count(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "A").mkdir()
            (root / "A" / "mod.ini").write_text("", encoding="utf-8")
            (root / "B").mkdir()
            (root / "B" / "part.ini").write_text("", encoding="utf-8")
            (root / "B" / "Sub").mkdir()
            (root / "B" / "Sub" / "mod.ini").write_text("", encoding="utf-8")
            summary = count_mods(root)
            self.assertEqual(summary.count, 3)

    def test_count_mod_roots_matches_mod_list(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "A").mkdir()
            (root / "A" / "mod.ini").write_text("", encoding="utf-8")
            (root / "B").mkdir()
            (root / "B" / "part.ini").write_text("", encoding="utf-8")
            (root / "B" / "Sub").mkdir()
            (root / "B" / "Sub" / "mod.ini").write_text("", encoding="utf-8")
            native = root / "C"
            native.mkdir()
            (native / ".JASM_ModConfig.json").write_text("{}", encoding="utf-8")
            (native / "model.glb").write_bytes(b"glTF")
            roots = count_mod_roots(root)
            self.assertEqual(roots.count, 3)
            self.assertEqual(sorted(roots.names), ["A", "B", "C"])


class PayloadTests(unittest.TestCase):
    def test_manifest_verify_and_ensure(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            payload = make_payload(base)
            manifest = PayloadManifest.load(payload / "manifest.json")
            self.assertEqual(manifest.version, "test-1")
            self.assertEqual(manifest.verify(payload), [])
            (payload / "XXMI" / "WWMI" / "d3d11.dll").write_bytes(b"bad")
            self.assertTrue(manifest.verify(payload))

            store = PayloadStore(payload)
            dest = base / "data" / "XXMI"
            self.assertTrue(store.ensure_xxmi(dest))
            self.assertTrue((dest / "WWMI" / "d3dx.ini").is_file())
            self.assertFalse(store.ensure_xxmi(dest))

    def test_verify_only_checks_requested_subtrees(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            payload = make_payload(base)
            manifest = PayloadManifest.load(payload / "manifest.json")
            # A damaged file that only the XXMI subtree covers must not leak
            # into a dx12-only check, and vice versa.  Same length, so the
            # size pass passes and the hash pass is what reports it.
            (payload / "XXMI" / "WWMI" / "d3d11.dll").write_bytes(b"WWMI")
            self.assertEqual(manifest.verify(payload, only=("dx12",)), [])
            problems = manifest.verify(payload, only=("XXMI",))
            self.assertEqual(len(problems), 1)
            self.assertIn("XXMI/WWMI/d3d11.dll", problems[0])
            self.assertIn("哈希不符", problems[0])

    def test_verify_reports_unreadable_file_instead_of_raising(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            payload = make_payload(base)
            manifest = PayloadManifest.load(payload / "manifest.json")
            # OneDrive placeholders and an antivirus holding a freshly
            # extracted DLL both surface as OSError from open(); E039 has to
            # carry the name instead of a traceback.
            thrown = OSError(22, "Invalid argument")

            def boom(_path):
                raise thrown

            expected = [item.path for item in manifest.files if item.path.startswith("dx12/")]
            with patch("wuwa_dx12_launcher.core.payload.sha256_file", boom):
                problems = manifest.verify(payload, only=("dx12",))
            self.assertEqual(len(problems), len(expected))
            self.assertTrue(all(problem.startswith("无法读取：") for problem in problems))

    def test_verify_without_hash_skips_reading(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            payload = make_payload(base)
            manifest = PayloadManifest.load(payload / "manifest.json")
            (payload / "dx12" / "dxgi.dll").write_bytes(b"x" * 20)
            self.assertEqual(manifest.verify(payload, hash=False), ["大小不符：dx12/dxgi.dll"])
            self.assertTrue(manifest.verify(payload))


class XxmiSelectionTests(unittest.TestCase):
    def _make_existing(self, base: Path) -> Path:
        root = base / "XXMI"
        (root / "WWMI").mkdir(parents=True)
        (root / "Resources" / "Bin").mkdir(parents=True)
        (root / "WWMI" / "d3dx.ini").write_text("[Loader]\n", encoding="utf-8")
        (root / "WWMI" / "d3dcompiler_47.dll").write_bytes(b"compiler")
        (root / "Resources" / "Bin" / "XXMI Launcher.exe").write_bytes(b"MZ")
        return root

    def test_is_xxmi_ready_requires_reshade_dll(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            root = self._make_existing(base)
            self.assertFalse(is_xxmi_ready(root))
            (root / "WWMI" / "d3d11.dll").write_bytes(b"wwmi")
            (root / "WWMI" / "reshade").mkdir()
            (root / "WWMI" / "reshade" / "d3d12.dll").write_bytes(b"reshade")
            self.assertTrue(is_xxmi_ready(root))
            (root / "WWMI" / "reshade" / "d3d12.dll").unlink()
            self.assertFalse(is_xxmi_ready(root))

    def test_find_existing_xxmi_skips_incomplete_install(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            existing = self._make_existing(base)
            config = AppConfig(xxmi_exe=str(existing / "Resources" / "Bin" / "XXMI Launcher.exe"))
            portable = PortablePaths.create(base / "portable")
            portable.ensure()
            service = BootstrapService(portable, config)
            with patch.object(bootstrap_module, "detect_xxmi_exe", return_value=None), patch.object(
                bootstrap_module, "logical_drives", return_value=[]
            ):
                self.assertIsNone(service.find_existing_xxmi())

                (existing / "WWMI" / "d3d11.dll").write_bytes(b"wwmi")
                (existing / "WWMI" / "reshade").mkdir()
                (existing / "WWMI" / "reshade" / "d3d12.dll").write_bytes(b"reshade")
                found = service.find_existing_xxmi()
            self.assertEqual(found, existing.resolve())

    def test_ensure_xxmi_replaces_incomplete_data_dir(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            payload = make_payload(base)
            portable = PortablePaths.create(base / "portable")
            portable.ensure()
            destination = portable.xxmi
            (destination / "WWMI").mkdir(parents=True)
            (destination / "WWMI" / "d3dx.ini").write_text("old", encoding="utf-8")
            (destination / "Resources" / "Bin").mkdir(parents=True)
            (destination / "Resources" / "Bin" / "XXMI Launcher.exe").write_bytes(b"MZ")
            (destination / "stale.marker").write_text("stale", encoding="utf-8")

            replaced = PayloadStore(payload).ensure_xxmi(destination)
            self.assertTrue(replaced)
            self.assertFalse((destination / "stale.marker").exists())
            self.assertTrue(is_xxmi_ready(destination))

    def test_normalize_wwmi_selection_accepts_root_or_wwmi(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            root = self._make_existing(base)
            (root / "WWMI" / "Core" / "WWMI").mkdir(parents=True)
            self.assertEqual(
                normalize_wwmi_selection(root), (root / "WWMI").resolve()
            )
            self.assertEqual(
                normalize_wwmi_selection(root / "WWMI"),
                (root / "WWMI").resolve(),
            )
            self.assertIsNone(normalize_wwmi_selection(base / "nope"))

    def test_expected_xxmi_exe_is_relative_to_wwmi(self) -> None:
        wwmi = Path(r"C:\XXMI\WWMI")
        self.assertEqual(
            expected_xxmi_exe(wwmi),
            Path(r"C:\XXMI\Resources\Bin\XXMI Launcher.exe"),
        )

    def test_rejected_xxmi_is_detected_without_copying_mods(self) -> None:
        """The old bootstrap copied multi-GB Mods before every first start."""
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            game_root = make_game(base)
            make_payload(base)
            portable = PortablePaths.create(base)
            portable.ensure()

            existing = self._make_existing(base)
            (existing / "WWMI" / "Core" / "WWMI").mkdir(parents=True)
            mod = existing / "WWMI" / "Mods" / "CharA" / "mod.ini"
            mod.parent.mkdir(parents=True)
            mod.write_text("[TextureOverride]\n", encoding="utf-8")

            config = AppConfig(
                game_root=str(game_root),
                xxmi_exe=str(existing / "Resources" / "Bin" / "XXMI Launcher.exe"),
                resource_tier="hd",
                portable=True,
            )
            service = BootstrapService(portable, config)
            with patch.object(
                bootstrap_module, "detect_xxmi_exe", return_value=None
            ), patch.object(
                bootstrap_module, "logical_drives", return_value=[]
            ), patch.dict(
                os.environ, {"APPDATA": str(base / "appdata")}
            ), patch(
                "wuwa_dx12_launcher.core.mode_assets.get_file_version_info",
                return_value={"ProductName": "ReShade", "FileVersion": "6.8.0.3"},
            ):
                result = service.run()

            self.assertTrue(result.bundled_xxmi)
            self.assertEqual(result.mods_count, 0)
            wwmi = (existing / "WWMI").resolve()
            self.assertEqual(result.wwmi_found, str(wwmi))
            self.assertIn(str(wwmi), result.hint)
            self.assertIn("高级设置", result.hint)
            # Nothing was copied into the bundled tree.
            self.assertFalse(
                (portable.xxmi / "WWMI" / "Mods" / "CharA").exists()
            )

    def test_no_wwmi_falls_back_with_a_settings_hint(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            game_root = make_game(base)
            make_payload(base)
            portable = PortablePaths.create(base)
            portable.ensure()
            config = AppConfig(
                game_root=str(game_root), resource_tier="hd", portable=True
            )
            service = BootstrapService(portable, config)
            with patch.object(
                BootstrapService, "find_existing_xxmi", return_value=None
            ), patch.object(
                bootstrap_module, "logical_drives", return_value=[]
            ), patch.dict(
                os.environ, {"APPDATA": str(base / "appdata")}
            ), patch(
                "wuwa_dx12_launcher.core.mode_assets.get_file_version_info",
                return_value={"ProductName": "ReShade", "FileVersion": "6.8.0.3"},
            ):
                result = service.run()

            self.assertTrue(result.bundled_xxmi)
            self.assertEqual(result.wwmi_found, "")
            self.assertIn("没有检测到 WWMI", result.hint)
            self.assertIn("高级设置", result.hint)

    def test_logical_drives_includes_current_drive(self) -> None:
        drives = logical_drives()
        if os.name == "nt":
            self.assertIn(Path.cwd().drive.rstrip(":"), drives)


class BootstrapTests(unittest.TestCase):
    def test_bundled_bootstrap_configures_and_signs(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            game_root = make_game(base)
            payload = make_payload(base)
            portable = PortablePaths.create(base)
            portable.ensure()
            config = AppConfig(
                game_root=str(game_root),
                resource_tier="hd",
                portable=True,
            )
            service = BootstrapService(portable, config)
            with patch.object(BootstrapService, "find_existing_xxmi", return_value=None), patch(
                "wuwa_dx12_launcher.core.mode_assets.get_file_version_info",
                return_value={"ProductName": "ReShade", "FileVersion": "6.8.0.3"},
            ):
                result = service.run()

            self.assertTrue(result.bundled_xxmi)
            self.assertTrue(config.bootstrapped)
            self.assertTrue((portable.xxmi / "WWMI" / "d3dx.ini").is_file())
            xxmi_config = json.loads(
                (portable.xxmi / "XXMI Launcher Config.json").read_text(
                    encoding="utf-8"
                )
            )
            importer = xxmi_config["Importers"]["WWMI"]["Importer"]
            self.assertEqual(Path(importer["game_folder"]).resolve(), game_root.resolve())
            self.assertEqual(importer["xxmi_dll_inject_mode"], "DIRECT")
            self.assertIn("d3d12.dll", importer["extra_libraries"])
            public = portable.xxmi / "Resources" / "Security" / "public_key.der"
            self.assertTrue(
                verify(
                    public,
                    importer["extra_libraries_signature"],
                    importer["extra_libraries"].encode("utf-8"),
                )
            )
            self.assertTrue((portable.data / "modes" / "baseline").is_dir())
            self.assertTrue(
                (portable.data / "config.json").is_file()
            )

    def test_bootstrap_captures_the_first_run_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            game_root = make_game(base)
            make_payload(base)
            portable = PortablePaths.create(base)
            portable.ensure()
            service = BootstrapService(
                portable, AppConfig(game_root=str(game_root), portable=True)
            )
            with patch.object(
                BootstrapService, "find_existing_xxmi", return_value=None
            ), patch.object(
                bootstrap_module, "logical_drives", return_value=[]
            ), patch.dict(
                os.environ, {"APPDATA": str(base / "appdata")}
            ), patch(
                "wuwa_dx12_launcher.core.mode_assets.get_file_version_info",
                return_value={"ProductName": "ReShade", "FileVersion": "6.8.0.3"},
            ):
                service.run()

            from wuwa_dx12_launcher.core.rollback import snapshot_status

            status = snapshot_status(portable.data)
            self.assertTrue(status["captured"])
            self.assertGreater(int(status["entries"]), 0)

    def test_reused_managed_xxmi_does_not_copy_mods(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            game_root = make_game(base)
            make_payload(base)
            portable = PortablePaths.create(base)
            portable.ensure()
            service = BootstrapService(
                portable, AppConfig(game_root=str(game_root), portable=True)
            )
            service.payload.ensure_xxmi(portable.xxmi, force=True)

            old_mod = base / "appdata" / "XXMI Launcher" / "WWMI" / "Mods" / "CharB"
            old_mod.mkdir(parents=True)
            (old_mod / "mod.ini").write_text("[TextureOverride]\n", encoding="utf-8")

            config = service.config
            config.xxmi_exe = str(
                portable.xxmi / "Resources" / "Bin" / "XXMI Launcher.exe"
            )
            config.wwmi_dir = str(portable.xxmi / "WWMI")

            with patch.object(
                bootstrap_module, "detect_xxmi_exe", return_value=None
            ), patch.object(
                bootstrap_module, "logical_drives", return_value=[]
            ), patch.dict(
                os.environ, {"APPDATA": str(base / "appdata")}
            ), patch(
                "wuwa_dx12_launcher.core.mode_assets.get_file_version_info",
                return_value={"ProductName": "ReShade", "FileVersion": "6.8.0.3"},
            ):
                result = service.run()

            # data\XXMI is reused as an "existing" install, not re-extracted.
            self.assertFalse(result.bundled_xxmi)
            self.assertEqual(result.mods_count, 0)
            self.assertFalse(
                (portable.xxmi / "WWMI" / "Mods" / "CharB").exists()
            )


class PayloadFailureTests(unittest.TestCase):
    def _patches(self, base: Path):
        return (
            patch.object(
                bootstrap_module, "logical_drives", return_value=[]
            ),
            patch.dict(os.environ, {"APPDATA": str(base / "appdata")}),
            patch(
                "wuwa_dx12_launcher.core.mode_assets.get_file_version_info",
                return_value={"ProductName": "ReShade", "FileVersion": "6.8.0.3"},
            ),
        )

    def test_e039_names_the_bad_file_and_skip_unblocks(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            game_root = make_game(base)
            payload = make_payload(base)
            portable = PortablePaths.create(base)
            portable.ensure()
            (payload / "dx12" / "dxgi.dll").write_bytes(b"x" * 20)
            config = AppConfig(
                game_root=str(game_root), resource_tier="hd", portable=True
            )
            service = BootstrapService(portable, config)
            drives, appdata, versions = self._patches(base)
            with patch.object(
                BootstrapService, "find_existing_xxmi", return_value=None
            ), drives, appdata, versions:
                with self.assertRaises(AppError) as caught:
                    service.run()

            self.assertEqual(caught.exception.code, ErrorCode.ASSET_PREPARE_FAILED)
            message = str(caught.exception)
            self.assertIn("dx12/dxgi.dll", message)
            self.assertIn("大小不符", message)
            self.assertTrue(
                (portable.data / "logs" / "payload-verify.txt").is_file()
            )

            # The user accepts the payload; the next prepare must not re-run
            # the check for this manifest version, and must clear the flag.
            self.assertEqual(service.skip_payload_verify(), "test-1")
            drives, appdata, versions = self._patches(base)
            with patch.object(
                BootstrapService, "find_existing_xxmi", return_value=None
            ), drives, appdata, versions:
                result = service.run()
            self.assertEqual(result.payload_version, "test-1")
            self.assertEqual(config.skip_payload_verify_for, "")
            self.assertEqual(
                (portable.data / "payload.version").read_text(encoding="utf-8"),
                "test-1",
            )

    def test_damaged_bundled_xxmi_does_not_block_a_user_install(self) -> None:
        """A broken file in the unused bundled XXMI must not raise E039."""
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            game_root = make_game(base)
            payload = make_payload(base)
            (payload / "XXMI" / "WWMI" / "d3dx_user.ini").write_text(
                "[Constants]\n# damaged\n", encoding="utf-8"
            )
            portable = PortablePaths.create(base)
            portable.ensure()
            existing = base / "XXMI"
            (existing / "WWMI" / "reshade").mkdir(parents=True)
            (existing / "Resources" / "Bin").mkdir(parents=True)
            (existing / "WWMI" / "d3dx.ini").write_text("[Loader]\n", encoding="utf-8")
            (existing / "WWMI" / "d3dx_user.ini").write_text(
                "[Constants]\n", encoding="utf-8"
            )
            (existing / "WWMI" / "d3d11.dll").write_bytes(b"wwmi")
            (existing / "WWMI" / "d3dcompiler_47.dll").write_bytes(b"compiler")
            (existing / "WWMI" / "reshade" / "d3d12.dll").write_bytes(b"reshade")
            (existing / "Resources" / "Bin" / "XXMI Launcher.exe").write_bytes(b"MZ")
            config = AppConfig(
                game_root=str(game_root),
                wwmi_dir=str(existing / "WWMI"),
                xxmi_exe=str(existing / "Resources" / "Bin" / "XXMI Launcher.exe"),
                resource_tier="hd",
                portable=True,
            )
            service = BootstrapService(portable, config)
            drives, appdata, versions = self._patches(base)
            with patch.object(
                bootstrap_module, "detect_xxmi_exe", return_value=None
            ), drives, appdata, versions:
                result = service.run()

            self.assertFalse(result.bundled_xxmi)
            self.assertEqual(result.xxmi, existing.resolve())


if __name__ == "__main__":
    unittest.main()
