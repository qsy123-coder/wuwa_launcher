from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from wuwa_dx12_launcher.core.overtone_shadow import _stage_mods, shadow_intake


def make_mod(root: Path) -> Path:
    mod = root / "Mods" / "NewMod"
    mod.mkdir(parents=True)
    (mod / "mod.ini").write_text("[TextureOverrideX]\n", encoding="utf-8")
    return mod


def make_appdata(root: Path) -> Path:
    real = root / "appdata-real" / "Overtone"
    (real / "payload").mkdir(parents=True)
    (real / "payload" / "dxcompiler.dll").write_bytes(b"dxc")
    (real / "payload.ini").write_text("; payload\n", encoding="utf-8")
    return real


class StageTests(unittest.TestCase):
    def test_overtone_state_is_copied_not_hardlinked(self) -> None:
        """A worn Mod's live state writes must not reach Timbre mid-import."""
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            mod = make_mod(base)
            state = mod / ".overtone"
            state.mkdir()
            (state / "state.toml").write_text("x = 1\n", encoding="utf-8")
            (mod / "texture.dds").write_bytes(b"tex")

            mapping, linked, copied = _stage_mods([mod], base / "stage")
            staged = mapping[mod]

            (state / "state.toml").write_text("x = 2\n", encoding="utf-8")
            self.assertEqual(
                (staged / ".overtone" / "state.toml").read_text(
                    encoding="utf-8"
                ),
                "x = 1\n",
            )
            # Big assets stay hardlinked, so staging is still cheap.
            self.assertTrue(
                os.path.samefile(mod / "texture.dds", staged / "texture.dds")
            )
            self.assertGreaterEqual(copied, 1)


class ShadowIntakeTests(unittest.TestCase):
    def _run(self, mod: Path, base: Path, real: Path, runner):
        timbre = base / "timbre.exe"
        timbre.write_bytes(b"MZ")
        with mock.patch(
            "wuwa_dx12_launcher.core.overtone_import.timbre_running",
            return_value=False,
        ):
            return shadow_intake(
                None,
                [mod],
                timbre,
                base / "cache",
                base / "game",
                overtone_appdata=real,
                runner=runner,
            )

    def test_describes_and_copies_back(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            mod = make_mod(base)
            real = make_appdata(base)

            def fake(work: Path, env: dict[str, str], timeout: float):
                stage = work / "Mods" / mod.name
                (stage / "overtone.mod.toml").write_text(
                    'format = 97\nid = "abc"\nname = "NewMod"\nobject = "x"\n',
                    encoding="utf-8",
                )
                meta = stage / ".overtone"
                meta.mkdir()
                (meta / "state.toml").write_text("x = 1\n", encoding="utf-8")
                log = Path(env["LOCALAPPDATA"]) / "Overtone" / "timbre.log"
                log.parent.mkdir(parents=True, exist_ok=True)
                log.write_text("intake took 1 drops\n", encoding="utf-8")
                return True, log.read_text(encoding="utf-8")

            report = self._run(mod, base, real, fake)

            self.assertEqual(report.error, "")
            self.assertEqual(report.described, [str(mod)])
            self.assertTrue((mod / "overtone.mod.toml").is_file())
            self.assertTrue((mod / ".overtone" / "state.toml").is_file())
            self.assertEqual(
                list((base / "cache").glob("wuwa-overtone-shadow-*")), []
            )

    def test_newer_build_metadata_is_stripped_and_moved_aside(self) -> None:
        """Timbre refuses to overwrite a newer build's description.

        The stage must not carry it, and the live copy has to be moved aside
        before the fresh format 97 lands, or the runtime keeps refusing the
        Mod ("a newer build wrote this").
        """
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            mod = make_mod(base)
            (mod / "overtone.mod.toml").write_text(
                'format = 120\nid = "old"\n', encoding="utf-8"
            )
            meta = mod / ".overtone"
            meta.mkdir()
            (meta / "import.toml").write_text(
                "version = 10\nderive  = 600\n", encoding="utf-8"
            )
            (meta / "base").mkdir()
            (meta / "base" / "overtone.mod.toml").write_text(
                'format = 120\nid = "old"\n', encoding="utf-8"
            )
            real = make_appdata(base)
            seen: dict[str, bool] = {}

            def fake(work: Path, env: dict[str, str], timeout: float):
                stage = work / "Mods" / mod.name
                # The stage was stripped before Timbre started.
                seen["root_toml"] = (stage / "overtone.mod.toml").exists()
                seen["base_toml"] = (
                    stage / ".overtone" / "base" / "overtone.mod.toml"
                ).exists()
                seen["import"] = (stage / ".overtone" / "import.toml").exists()
                (stage / "overtone.mod.toml").write_text(
                    'format = 97\nid = "new"\n', encoding="utf-8"
                )
                log = Path(env["LOCALAPPDATA"]) / "Overtone" / "timbre.log"
                log.parent.mkdir(parents=True, exist_ok=True)
                log.write_text("intake took 1 drops\n", encoding="utf-8")
                return True, log.read_text(encoding="utf-8")

            report = self._run(mod, base, real, fake)

            self.assertEqual(report.error, "")
            self.assertEqual(report.described, [str(mod)])
            self.assertEqual(
                seen, {"root_toml": False, "base_toml": False, "import": False}
            )
            self.assertIn(
                'format = 97',
                (mod / "overtone.mod.toml").read_text(encoding="utf-8"),
            )
            backups = sorted(p.name for p in mod.rglob("*.newer-*.bak"))
            self.assertEqual(len(backups), 3)
            self.assertTrue(
                any(name.startswith("overtone.mod.toml.newer-") for name in backups)
            )
            self.assertTrue(
                any(name.startswith("import.toml.newer-") for name in backups)
            )

    def test_nested_description_is_written_back_in_its_own_folder(self) -> None:
        """An installer Mod keeps Timbre's ``Mods/<char>/`` layout."""
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            installer = base / "Mods" / "Installer"
            nested = installer / "Mods" / "feixue"
            nested.mkdir(parents=True)
            (nested / "feixue.ini").write_text(
                "[TextureOverrideF]\n", encoding="utf-8"
            )
            real = make_appdata(base)

            def fake(work: Path, env: dict[str, str], timeout: float):
                stage = work / "Mods" / installer.name / "Mods" / "feixue"
                (stage / "overtone.mod.toml").write_text(
                    'format = 97\nid = "abc"\n', encoding="utf-8"
                )
                log = Path(env["LOCALAPPDATA"]) / "Overtone" / "timbre.log"
                log.parent.mkdir(parents=True, exist_ok=True)
                log.write_text("intake took 1 drops\n", encoding="utf-8")
                return True, log.read_text(encoding="utf-8")

            timbre = base / "timbre.exe"
            timbre.write_bytes(b"MZ")
            with mock.patch(
                "wuwa_dx12_launcher.core.overtone_import.timbre_running",
                return_value=False,
            ):
                report = shadow_intake(
                    None,
                    [installer],
                    timbre,
                    base / "cache",
                    base / "game",
                    overtone_appdata=real,
                    runner=fake,
                )

            self.assertEqual(report.error, "")
            self.assertTrue((nested / "overtone.mod.toml").is_file())
            self.assertFalse((installer / "overtone.mod.toml").exists())

    def test_zero_drops_is_explained(self) -> None:
        """A folder Timbre never accepted as a Mod must not look like a timeout."""
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            mod = make_mod(base)
            real = make_appdata(base)

            def fake(work: Path, env: dict[str, str], timeout: float):
                log = Path(env["LOCALAPPDATA"]) / "Overtone" / "timbre.log"
                log.parent.mkdir(parents=True, exist_ok=True)
                log.write_text(
                    "intake  took 0 drops in: 0 described | ms=1\n",
                    encoding="utf-8",
                )
                return True, log.read_text(encoding="utf-8")

            report = self._run(mod, base, real, fake)

            self.assertEqual(report.drops, 0)
            self.assertEqual(report.described, [])
            self.assertIn("0 drops", report.error)
            self.assertFalse((mod / "overtone.mod.toml").exists())

    def test_unreadable_description_is_not_copied(self) -> None:
        """Timbre from another generation must not poison the live Mod."""
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            mod = make_mod(base)
            real = make_appdata(base)

            def fake(work: Path, env: dict[str, str], timeout: float):
                stage = work / "Mods" / mod.name
                (stage / "overtone.mod.toml").write_text(
                    'format = 120\nid = "new"\n', encoding="utf-8"
                )
                log = Path(env["LOCALAPPDATA"]) / "Overtone" / "timbre.log"
                log.parent.mkdir(parents=True, exist_ok=True)
                log.write_text(
                    "intake  took 1 drops in: 1 described | ms=1\n",
                    encoding="utf-8",
                )
                return True, log.read_text(encoding="utf-8")

            report = self._run(mod, base, real, fake)

            self.assertEqual(report.described, [])
            self.assertEqual(report.written_format, 120)
            self.assertIn("format 120", report.error)
            self.assertFalse((mod / "overtone.mod.toml").exists())

    def test_copy_back_follows_a_jasm_rename_during_the_import(self) -> None:
        """JASM toggles by renaming; the staged path goes stale mid-import."""
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            mod = make_mod(base)
            (mod / ".JASM_ModConfig.json").write_text(
                '{"Id": "stable-id"}', encoding="utf-8"
            )
            real = make_appdata(base)
            renamed = mod.parent / ("DISABLED_" + mod.name)

            def fake(work: Path, env: dict[str, str], timeout: float):
                stage = work / "Mods" / mod.name
                (stage / "overtone.mod.toml").write_text(
                    'format = 97\nid = "new"\n', encoding="utf-8"
                )
                log = Path(env["LOCALAPPDATA"]) / "Overtone" / "timbre.log"
                log.parent.mkdir(parents=True, exist_ok=True)
                log.write_text(
                    "intake  took 1 drops in: 1 described | ms=1\n",
                    encoding="utf-8",
                )
                mod.rename(renamed)
                return True, log.read_text(encoding="utf-8")

            report = self._run(mod, base, real, fake)

            self.assertEqual(report.error, "")
            self.assertEqual(report.described, [str(renamed)])
            self.assertTrue((renamed / "overtone.mod.toml").is_file())
            self.assertFalse(mod.exists())

    def test_copy_back_follows_a_rename_by_jasm_id(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            mod = make_mod(base)
            (mod / ".JASM_ModConfig.json").write_text(
                '{"Id": "stable-id"}', encoding="utf-8"
            )
            real = make_appdata(base)
            renamed = mod.parent / "Completely Different Name"

            def fake(work: Path, env: dict[str, str], timeout: float):
                stage = work / "Mods" / mod.name
                (stage / "overtone.mod.toml").write_text(
                    'format = 97\nid = "new"\n', encoding="utf-8"
                )
                log = Path(env["LOCALAPPDATA"]) / "Overtone" / "timbre.log"
                log.parent.mkdir(parents=True, exist_ok=True)
                log.write_text("intake took 1 drops\n", encoding="utf-8")
                mod.rename(renamed)
                return True, log.read_text(encoding="utf-8")

            report = self._run(mod, base, real, fake)

            self.assertEqual(report.error, "")
            self.assertTrue((renamed / "overtone.mod.toml").is_file())

    def test_failure_leaves_the_live_mod_untouched(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            mod = make_mod(base)
            real = make_appdata(base)

            report = self._run(
                mod, base, real, lambda work, env, timeout: (False, "timed out")
            )

            self.assertIn("没有完成导入", report.error)
            self.assertEqual(report.described, [])
            self.assertFalse((mod / "overtone.mod.toml").exists())
            self.assertFalse((mod / ".overtone").exists())
            self.assertEqual(
                list((base / "cache").glob("wuwa-overtone-shadow-*")), []
            )

    def test_refuses_while_timbre_is_running(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            mod = make_mod(base)
            real = make_appdata(base)
            timbre = base / "timbre.exe"
            timbre.write_bytes(b"MZ")
            with mock.patch(
                "wuwa_dx12_launcher.core.overtone_import.timbre_running",
                return_value=True,
            ):
                report = shadow_intake(
                    None,
                    [mod],
                    timbre,
                    base / "cache",
                    base / "game",
                    overtone_appdata=real,
                )
            self.assertIn("Timbre 正在运行", report.error)


if __name__ == "__main__":
    unittest.main()
