from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from wuwa_dx12_launcher.core.overtone_import import (
    IntakeReport,
    find_timbre,
    mark_intake_result,
    pending_undescribed,
    undescribed_mods,
)


def add_mod(root: Path, relative: str, converted: bool) -> Path:
    path = root / relative
    path.mkdir(parents=True)
    (path / ".JASM_ModConfig.json").write_text("{}", encoding="utf-8")
    if converted:
        (path / "overtone.mod.toml").write_text(
            'id = "x"\nname = "x"\nobject = "lily"\n', encoding="utf-8"
        )
    return path


class UndescribedTests(unittest.TestCase):
    def test_lists_only_unconverted_mod_roots(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Mods"
            root.mkdir()
            add_mod(root, "character/lily/Alpha", converted=True)
            beta = add_mod(root, "character/hsin/Beta", converted=False)
            gamma = add_mod(root, "character/others/Gamma", converted=False)
            names = {path.name for path in undescribed_mods(root)}
            self.assertEqual(names, {"Beta", "Gamma"})
            self.assertIn(beta, undescribed_mods(root))
            self.assertIn(gamma, undescribed_mods(root))

    def test_converted_copies_inside_overtone_are_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Mods"
            root.mkdir()
            add_mod(root, "character/lily/Alpha", converted=True)
            # A converted mod also carries .overtone/base/overtone.mod.toml;
            # the walker must stop at the mod root and not report it again.
            base = root / "character/lily/Alpha/.overtone/base"
            base.mkdir(parents=True)
            (base / "overtone.mod.toml").write_text('id = "x"\n', encoding="utf-8")
            self.assertEqual(undescribed_mods(root), [])


class FindTimbreTests(unittest.TestCase):
    def test_explicit_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "timbre.exe"
            exe.write_bytes(b"MZ")
            self.assertEqual(find_timbre(exe), exe)

    def test_bundled_folder(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bundle = Path(tmp) / "timbre"
            bundle.mkdir()
            exe = bundle / "timbre.exe"
            exe.write_bytes(b"MZ")
            self.assertEqual(find_timbre(None, bundle), exe)

    def test_missing_explicit_path_falls_back(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "nope.exe"
            found = find_timbre(missing)
            # Either a real install exists on this machine or none is found;
            # a missing explicit path must never be returned.
            self.assertNotEqual(found, missing)


class IntakeStateTests(unittest.TestCase):
    def test_helper_mod_is_not_retried_until_it_changes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Mods"
            root.mkdir()
            beta = add_mod(root, "character/lily/Beta", converted=False)
            state = Path(tmp) / "overtone-intake.json"
            self.assertEqual([path.name for path in pending_undescribed(root, state)], ["Beta"])
            mark_intake_result(root, state, [beta])
            self.assertEqual(pending_undescribed(root, state), [])
            # An update/reinstall changes the folder's newest mtime or count.
            (beta / "mod.ini").write_text("[TextureOverride]\n", encoding="utf-8")
            self.assertEqual(
                [path.name for path in pending_undescribed(root, state)], ["Beta"]
            )


class ReportTests(unittest.TestCase):
    def test_summary_counts(self) -> None:
        report = IntakeReport(
            before_converted=6,
            after_converted=9,
            newly_described=["character/lily/New"],
            after_undescribed=["character/others/FX"],
        )
        text = report.summary()
        self.assertIn("已导入 1 个 Mod", text)
        self.assertIn("6 → 9", text)
        self.assertIn("仍有 1 个 Timbre 未描述", text)

    def test_error_summary(self) -> None:
        self.assertIn("未找到", IntakeReport(error="未找到 timbre.exe").summary())


if __name__ == "__main__":
    unittest.main()
