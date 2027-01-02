from __future__ import annotations

import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace


class _FakeService:
    def __init__(self, mods, *, enable_on_import=True, set_result=None):
        self.mods = list(mods)
        self.config = {"enable_on_import": enable_on_import, "mods_root": ""}
        self.set_result = (
            set_result
            if set_result is not None
            else {"plan": {"steps": [{"mod_id": mods[0]["id"]}]}, "changed": {"rows": [{}]}}
        )
        self.calls = []

    def game_config(self):
        self.calls.append(("game_config", None))
        return dict(self.config)

    def mod_index(self):
        self.calls.append(("mod_index", None))
        return [dict(item) for item in self.mods]

    def set_mod_states(self, ids, enabled):
        self.calls.append(("set_mod_states", (list(ids), bool(enabled))))
        for item in self.mods:
            if int(item["id"]) in ids:
                item["enabled"] = bool(enabled)
        return self.set_result


class OvertoneHotTests(unittest.TestCase):
    def test_matches_single_and_multi_root_targets(self) -> None:
        from wuwa_dx12_launcher.core.overtone_hot import match_imported_mod_ids

        with tempfile.TemporaryDirectory() as tmp:
            lib = Path(tmp) / "Mods"
            pkg = lib / "Pack"
            sub_a = pkg / "sheath"
            sub_b = pkg / "sword"
            other = lib / "Other"
            for p in (sub_a, sub_b, other):
                p.mkdir(parents=True, exist_ok=True)
            service = _FakeService(
                [
                    {"id": 1, "path": str(pkg), "enabled": False},
                    {"id": 2, "path": str(sub_a), "enabled": False},
                    {"id": 3, "path": str(sub_b), "enabled": False},
                    {"id": 4, "path": str(other), "enabled": False},
                ]
            )
            # Exact package target + a parent target covering nested roots.
            self.assertEqual(match_imported_mod_ids(service, lib, [pkg]), [1])
            self.assertEqual(
                match_imported_mod_ids(service, lib, ["Pack/sheath"]), [2]
            )
            self.assertEqual(match_imported_mod_ids(service, lib, [lib / "missing"]), [])
            # A parent target with no exact native entry still finds contained roots.
            self.assertEqual(
                match_imported_mod_ids(
                    service, lib, [pkg],
                    index=[{"id": 2, "path": str(sub_a)}, {"id": 3, "path": str(sub_b)}],
                ),
                [2, 3],
            )

    def test_enables_new_mod_and_reports_profile_update(self) -> None:
        from wuwa_dx12_launcher.core.overtone_hot import hot_sync_after_install

        with tempfile.TemporaryDirectory() as tmp:
            lib = Path(tmp) / "Mods"
            target = lib / "NewMod"
            target.mkdir(parents=True)
            service = _FakeService(
                [{"id": 7, "path": str(target), "enabled": False}]
            )
            report = hot_sync_after_install(service, lib, [target])
            self.assertEqual(report.matched_ids, [7])
            self.assertEqual(report.pending_ids, [7])
            self.assertEqual(report.enabled_ids, [7])
            self.assertTrue(report.profile_updated)
            self.assertIn("set_mod_states", [name for name, _ in service.calls])
            self.assertTrue(service.mods[0]["enabled"])
            self.assertEqual(report.to_dict()["error"], "")

    def test_already_enabled_mod_is_not_toggled_again(self) -> None:
        from wuwa_dx12_launcher.core.overtone_hot import hot_sync_after_install

        with tempfile.TemporaryDirectory() as tmp:
            lib = Path(tmp) / "Mods"
            target = lib / "OldMod"
            target.mkdir(parents=True)
            service = _FakeService(
                [{"id": 3, "path": str(target), "enabled": True}]
            )
            report = hot_sync_after_install(service, lib, [target])
            self.assertEqual(report.matched_ids, [3])
            self.assertEqual(report.enabled_ids, [])
            self.assertEqual(report.skipped_reason, "新 Mod 已在 profile 中启用")
            self.assertNotIn("set_mod_states", [n for n, _ in service.calls])

    def test_enable_on_import_false_skips_enabling(self) -> None:
        from wuwa_dx12_launcher.core.overtone_hot import hot_sync_after_install

        with tempfile.TemporaryDirectory() as tmp:
            lib = Path(tmp) / "Mods"
            target = lib / "NewMod"
            target.mkdir(parents=True)
            service = _FakeService(
                [{"id": 5, "path": str(target), "enabled": False}],
                enable_on_import=False,
            )
            report = hot_sync_after_install(service, lib, [target])
            self.assertFalse(report.enable_on_import)
            self.assertEqual(report.enabled_ids, [])
            self.assertEqual(report.skipped_reason, "enable_on_import=false")
            self.assertNotIn("set_mod_states", [n for n, _ in service.calls])

    def test_service_errors_are_reported_without_raising(self) -> None:
        from wuwa_dx12_launcher.core.overtone_hot import hot_sync_after_install

        class Broken(_FakeService):
            def set_mod_states(self, ids, enabled):
                raise RuntimeError("ipc refused")

        with tempfile.TemporaryDirectory() as tmp:
            lib = Path(tmp) / "Mods"
            target = lib / "NewMod"
            target.mkdir(parents=True)
            service = Broken([{"id": 9, "path": str(target), "enabled": False}])
            report = hot_sync_after_install(service, lib, [target])
            self.assertIn("ipc refused", report.error)
            self.assertEqual(report.enabled_ids, [])

        report = hot_sync_after_install(None, lib, [target])
        self.assertIn("没有可用的 Timbre 服务", report.skipped_reason)

    def test_app_install_calls_set_mod_states_for_new_mod(self) -> None:
        from wuwa_dx12_launcher.app import Application
        from wuwa_dx12_launcher.core.config import AppPaths

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            library = base / "library"
            library.mkdir()
            archive = base / "HotDrop.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("HotDrop/mod.ini", b"[TextureOverride]\n")
            calls: list[str] = []
            target = library / "HotDrop"

            class Service:
                def prepare_library(self, *, describe):
                    return self.rescan(), self.describe_library(), self.rescan()

                def game_config(self):
                    return {"mods_root": str(library), "enable_on_import": True}

                def rescan(self):
                    calls.append("rescan")
                    return {}

                def describe_library(self):
                    calls.append("describe")
                    return {"written": 1}

                def mod_index(self):
                    calls.append("mod_index")
                    return [
                        {
                            "id": 11,
                            "path": str(target),
                            "enabled": False,
                        }
                    ]

                def set_mod_states(self, ids, enabled):
                    calls.append(f"set_mod_states:{ids}:{enabled}")
                    return {
                        "plan": {"steps": [{"mod_id": ids[0]}]},
                        "changed": {"rows": [{"id": ids[0]}]},
                    }

            service = Service()
            app = Application.__new__(Application)
            app.config = SimpleNamespace(wwmi_dir=str(base / "wwmi"))
            app.paths = AppPaths(base=base / "data")
            app.dual_mode = SimpleNamespace(
                native_mods_root=lambda: library,
                native_mod_service=lambda: service,
            )
            report = app.install_dropped_mods([archive])
            self.assertEqual(report.errors, [])
            self.assertEqual(report.installed, ["HotDrop"])
            self.assertEqual(
                calls,
                [
                    "rescan",
                    "describe",
                    "rescan",
                    "mod_index",
                    "set_mod_states:[11]:True",
                ],
            )
            self.assertEqual(report.hot_sync.get("enabled_ids"), [11])
            self.assertTrue(report.hot_sync.get("profile_updated"))


if __name__ == "__main__":
    unittest.main()
