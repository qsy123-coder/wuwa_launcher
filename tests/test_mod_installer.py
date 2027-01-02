from __future__ import annotations

import tempfile
import unittest
import zipfile
from pathlib import Path

from wuwa_dx12_launcher.core.mod_installer import install_dropped
from wuwa_dx12_launcher.core.mods import count_mod_roots


def make_mod(path: Path, ini: str = "mod.ini") -> Path:
    path.mkdir(parents=True, exist_ok=True)
    (path / ini).write_text("[TextureOverride]\n", encoding="utf-8")
    return path


def make_zip(path: Path, entries: dict[str, bytes]) -> Path:
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return path


class InstallDroppedTests(unittest.TestCase):
    def test_zip_with_single_mod_folder(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            library = base / "Mods"
            library.mkdir()
            archive = make_zip(
                base / "Pack.zip",
                {
                    "MyMod/mod.ini": b"[TextureOverride]\n",
                    "MyMod/Sub/extra.ini": b"[TextureOverride]\n",
                },
            )
            report = install_dropped([archive], library)
            self.assertEqual(report.errors, [])
            self.assertEqual(report.installed, ["MyMod"])
            self.assertTrue((library / "MyMod" / "mod.ini").is_file())
            # Counted as ONE Mod, not two ini folders.
            self.assertEqual(count_mod_roots(library).count, 1)

    def test_zip_with_mods_tree_strips_wrapper(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            library = base / "Mods"
            library.mkdir()
            archive = make_zip(
                base / "Tree.zip",
                {
                    "Pack/Mods/character/anna/ModA/mod.ini": b"",
                    "Pack/Mods/character/anna/ModA/model.glb": b"glTF",
                },
            )
            report = install_dropped([archive], library)
            self.assertEqual(report.errors, [])
            self.assertTrue(
                (library / "character" / "anna" / "ModA" / "mod.ini").is_file()
            )
            self.assertTrue(
                (library / "character" / "anna" / "ModA" / "model.glb").is_file()
            )

    def test_folder_mod_is_copied(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            library = base / "Mods"
            library.mkdir()
            source = make_mod(base / "Source" / "FolderMod")
            (source / "Textures").mkdir()
            (source / "Textures" / "a.dds").write_bytes(b"DDS")
            report = install_dropped([source], library)
            self.assertEqual(report.installed, ["FolderMod"])
            self.assertTrue((library / "FolderMod" / "Textures" / "a.dds").is_file())

    def test_native_glb_mod_without_ini(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            library = base / "Mods"
            library.mkdir()
            source = base / "Source" / "NativeMod"
            source.mkdir(parents=True)
            (source / "model.glb").write_bytes(b"glTF")
            (source / ".JASM_ModConfig.json").write_text("{}", encoding="utf-8")
            report = install_dropped([source], library)
            self.assertEqual(report.installed, ["NativeMod"])
            self.assertEqual(count_mod_roots(library).count, 1)

    def test_exe_zip_sfx_is_supported(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            library = base / "Mods"
            library.mkdir()
            exe = make_zip(
                base / "ModPack.exe",
                {"Inner/mod.ini": b"[TextureOverride]\n"},
            )
            report = install_dropped([exe], library)
            self.assertEqual(report.errors, [])
            self.assertEqual(report.installed, ["Inner"])
            self.assertTrue((library / "Inner" / "mod.ini").is_file())

    def test_loose_archive_creates_folder_from_stem(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            library = base / "Mods"
            library.mkdir()
            archive = make_zip(
                base / "LooseSkin.zip",
                {
                    "mod.ini": b"[TextureOverride]\n",
                    "Textures/a.dds": b"DDS",
                },
            )
            report = install_dropped([archive], library)
            self.assertEqual(report.installed, ["LooseSkin"])
            self.assertTrue((library / "LooseSkin" / "mod.ini").is_file())

    def test_existing_mod_is_backed_up_and_replaced(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            library = base / "Mods"
            old = make_mod(library / "ModA")
            (old / "old.txt").write_text("old", encoding="utf-8")
            backups = base / "backups"
            archive = make_zip(
                base / "Update.zip",
                {"ModA/mod.ini": b"new\n"},
            )
            report = install_dropped([archive], library, backup_root=backups)
            self.assertEqual(report.replaced, ["ModA"])
            self.assertEqual((library / "ModA" / "mod.ini").read_bytes(), b"new\n")
            self.assertFalse((library / "ModA" / "old.txt").exists())
            saved = list(backups.rglob("old.txt"))
            self.assertEqual(len(saved), 1)

    def test_zip_with_nested_glb_mod_without_ini(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            library = base / "Mods"
            library.mkdir()
            archive = make_zip(
                base / "NativePack.zip",
                {
                    "NativeMod/model.glb": b"glTF",
                    "NativeMod/textures/a.dds": b"DDS",
                },
            )
            report = install_dropped([archive], library)
            self.assertEqual(report.errors, [])
            self.assertEqual(report.installed, ["NativeMod"])
            self.assertTrue((library / "NativeMod" / "model.glb").is_file())

    def test_jasm_wrapper_with_native_glb_mod_installs_mod_tree(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            library = base / "Mods"
            library.mkdir()
            archive = make_zip(
                base / "WrapperPack.zip",
                {
                    "Pack/.JASM_ModConfig.json": b"{}",
                    "Pack/Mods/character/feixue/NativeMod/model.glb": b"glTF",
                    "Pack/Mods/character/feixue/NativeMod/a.dds": b"DDS",
                },
            )
            report = install_dropped([archive], library)
            self.assertEqual(report.errors, [])
            self.assertTrue(
                (library / "character" / "feixue" / "NativeMod" / "model.glb").is_file()
            )

    def test_zip_wrapping_single_inner_zip_is_extracted_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            library = base / "Mods"
            library.mkdir()
            inner = make_zip(
                base / "inner.zip",
                {"InnerMod/mod.ini": b"[TextureOverride]\n"},
            )
            outer = make_zip(
                base / "Outer.exe",
                {"payload.zip": inner.read_bytes()},
            )
            report = install_dropped([outer], library)
            self.assertEqual(report.errors, [])
            self.assertEqual(report.installed, ["InnerMod"])
            self.assertTrue((library / "InnerMod" / "mod.ini").is_file())

    def test_archive_without_mod_reports_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            library = base / "Mods"
            library.mkdir()
            archive = make_zip(
                base / "Tools.zip", {"readme.txt": b"hello"}
            )
            report = install_dropped([archive], library)
            self.assertEqual(report.installed, [])
            self.assertEqual(len(report.errors), 1)
            self.assertIn("没有找到 Mod 文件夹", report.errors[0])

    def test_unsupported_and_missing_are_reported(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            library = base / "Mods"
            library.mkdir()
            txt = base / "notes.txt"
            txt.write_text("x", encoding="utf-8")
            report = install_dropped([txt, base / "missing.zip"], library)
            self.assertEqual(len(report.skipped), 1)
            self.assertEqual(len(report.errors), 1)


class AppInstallTests(unittest.TestCase):
    def test_install_dropped_mods_uses_native_library_and_imports(self) -> None:
        from types import SimpleNamespace

        from wuwa_dx12_launcher.app import Application
        from wuwa_dx12_launcher.core.config import AppPaths

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            library = base / "library"
            library.mkdir()
            archive = make_zip(
                base / "Drop.zip",
                {"DropMod/mod.ini": b"[TextureOverride]\n"},
            )
            calls = []
            service = SimpleNamespace(
                game_config=lambda: {"mods_root": str(library)},
                prepare_library=lambda **kw: (
                    service.rescan(), service.describe_library(), service.rescan()
                ),
                rescan=lambda: calls.append("rescan") or {},
                describe_library=lambda: calls.append("describe") or {"written": 1},
            )
            app = Application.__new__(Application)
            app.config = SimpleNamespace(wwmi_dir=str(base / "wwmi"))
            app.paths = AppPaths(base=base / "data")
            app.dual_mode = SimpleNamespace(native_mod_service=lambda: service)
            report = app.install_dropped_mods([archive])
            self.assertEqual(report.installed, ["DropMod"])
            self.assertTrue((library / "DropMod" / "mod.ini").is_file())
            self.assertEqual(calls, ["rescan", "describe", "rescan"])
            self.assertEqual(report.described, {"written": 1})

    def test_overtone_never_redirects_failed_import_to_another_library(self):
        from types import SimpleNamespace
        from wuwa_dx12_launcher.app import Application
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as tmp:
            app = Application.__new__(Application)
            app.config = SimpleNamespace(mode="overtone", wwmi_dir=tmp)
            app.dual_mode = SimpleNamespace(
                native_mod_service=Mock(side_effect=RuntimeError("offline"))
            )
            with self.assertRaisesRegex(RuntimeError, "offline"):
                app.install_dropped_mods([])
            self.assertFalse((Path(tmp) / "Mods").exists())

    def test_native_service_failure_falls_back_to_wwmi_mods(self) -> None:
        from types import SimpleNamespace

        from wuwa_dx12_launcher.app import Application
        from wuwa_dx12_launcher.core.config import AppPaths

        def boom():
            raise RuntimeError("no timbre")

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            wwmi_mods = base / "wwmi" / "Mods"
            wwmi_mods.mkdir(parents=True)
            archive = make_zip(
                base / "Drop.zip",
                {"FallbackMod/mod.ini": b"[TextureOverride]\n"},
            )
            app = Application.__new__(Application)
            app.config = SimpleNamespace(wwmi_dir=str(base / "wwmi"))
            app.paths = AppPaths(base=base / "data")
            app.dual_mode = SimpleNamespace(native_mod_service=boom)
            report = app.install_dropped_mods([archive])
            self.assertEqual(report.installed, ["FallbackMod"])
            self.assertTrue((wwmi_mods / "FallbackMod" / "mod.ini").is_file())


if __name__ == "__main__":
    unittest.main()
