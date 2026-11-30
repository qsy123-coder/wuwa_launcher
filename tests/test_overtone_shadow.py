from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from wuwa_dx12_launcher.core.overtone_shadow import shadow_intake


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
                    'format = 43\nid = "abc"\nname = "NewMod"\nobject = "x"\n',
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
