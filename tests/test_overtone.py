from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from wuwa_dx12_launcher.core.config import AppConfig
from wuwa_dx12_launcher.core.errors import AppError
from wuwa_dx12_launcher.core.mode_assets import ModeAssetStore
from wuwa_dx12_launcher.core.overtone_mode import (
    OVERTONE_FILES,
    SETTINGS_FILE,
    OvertoneLauncher,
    build_overtone_args,
    detect_installed_tier,
    ensure_fade_key_free,
    find_payload_dir,
    parse_run_line,
    settings_valid,
    verify_payload,
)
from wuwa_dx12_launcher.core.paths import build_game_paths


def make_game(base: Path) -> Path:
    root = base / "Wuthering Waves Game"
    win64 = root / "Client" / "Binaries" / "Win64"
    win64.mkdir(parents=True)
    (root / "Engine").mkdir()
    (root / "Client" / "Content").mkdir(parents=True)
    (root / "Wuthering Waves.exe").write_bytes(b"MZ")
    (win64 / "Client-Win64-Shipping.exe").write_bytes(b"MZ")
    return root


def make_payload(base: Path) -> Path:
    payload = base / "payload"
    payload.mkdir()
    for index, name in enumerate(OVERTONE_FILES):
        (payload / name).write_bytes(f"payload-{index}".encode())
    return payload


class OvertoneArgsTests(unittest.TestCase):
    def test_dx12_tokens_and_tier(self) -> None:
        args = build_overtone_args("hd")
        self.assertEqual(args, ["-dx12", "-d3d12", "-krqlv=hd"])

    def test_filters_conflicting_tokens(self) -> None:
        args = build_overtone_args("uhd", "-dx11 -krqlv=sd -novid")
        self.assertEqual(args, ["-dx12", "-d3d12", "-krqlv=uhd", "-novid"])

    def test_rejects_unknown_tier(self) -> None:
        with self.assertRaises(AppError):
            build_overtone_args("4k")

    def test_tier_detection_prefers_hd(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = make_game(Path(tmp))
            game = build_game_paths(root)
            self.assertEqual(detect_installed_tier(game), "sd")
            (game.content_dir / "UHD").mkdir()
            self.assertEqual(detect_installed_tier(game), "uhd")
            (game.content_dir / "HD").mkdir()
            self.assertEqual(detect_installed_tier(game), "hd")


class OvertoneLogTests(unittest.TestCase):
    def test_parses_run_line(self) -> None:
        text = (
            "garbage\n"
            "=== run started 2026-11-21 00:29:29 by overtone 26.1114.0 in "
            "Wuthering Waves, process 35872 ===\n"
        )
        run = parse_run_line(text)
        self.assertIsNotNone(run)
        assert run is not None
        self.assertEqual(run["version"], "26.1114.0")
        self.assertEqual(run["pid"], "35872")
        self.assertEqual(run["game"], "Wuthering Waves")

    def test_ignores_other_lines(self) -> None:
        self.assertIsNone(parse_run_line("00:29:29:649 INFO native loaded"))


class OvertonePayloadTests(unittest.TestCase):
    def test_explicit_payload_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            payload = make_payload(Path(tmp))
            self.assertEqual(find_payload_dir(payload), payload)

    def test_missing_explicit_payload(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(AppError):
                find_payload_dir(Path(tmp) / "nope")

    def test_hash_drift_is_refused_unless_allowed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            payload = make_payload(Path(tmp))
            with self.assertRaises(AppError):
                verify_payload(payload)
            hashes = verify_payload(payload, allow_drift=True)
            self.assertEqual(set(hashes), set(OVERTONE_FILES))

    def test_stage_and_plan(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = make_game(base)
            payload = make_payload(base)
            game = build_game_paths(root)
            store = ModeAssetStore(
                base / "appdata",
                game,
                base / "wwmi",
                require_legacy_proxy=False,
                overtone_payload=payload,
                overtone_allow_drift=True,
            )
            store.ensure_overtone()
            self.assertTrue((store.overtone / "dxgi.dll").is_file())
            plan = store.overtone_plan()
            installs = {
                item.target.name
                for item in plan.files
                if item.action == "install"
            }
            self.assertEqual(
                installs,
                {"dxgi.dll", "d3d12.dll", "dxcompiler.dll", "overtone.settings.json"},
            )
            removes = {item.target.name for item in plan.files if item.action == "remove"}
            self.assertIn("wwmi_dx12.addon64", removes)

    def test_launcher_reports_missing_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = make_game(Path(tmp))
            game = build_game_paths(root)
            launcher = OvertoneLauncher(AppConfig(), game)
            problems = launcher.verify()
            self.assertEqual(len(problems), 4)


def write_settings(path: Path, fade: str = "F7", with_value: bool = False) -> None:
    entry = {"key": "FadeKey", "kind": "key", "default": fade}
    if with_value:
        entry["value"] = fade
    path.write_text(
        json.dumps(
            {
                "version": 2,
                "groups": [{"name": "Keys", "developer": False}],
                "settings": [
                    {"key": "OverlayKey", "kind": "key", "default": "Home"},
                    entry,
                    {"key": "ReloadKey", "kind": "key", "default": "F10"},
                ],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )


class FadeKeyTests(unittest.TestCase):
    def test_stock_f7_is_moved(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "overtone.settings.json"
            write_settings(path, "F7")
            old, new = ensure_fade_key_free(path)
            self.assertEqual((old, new), ("F7", "Shift+F7"))
            data = json.loads(path.read_text(encoding="utf-8"))
            fade = [item for item in data["settings"] if item["key"] == "FadeKey"][0]
            self.assertEqual(fade["default"], "Shift+F7")
            self.assertTrue(settings_valid(path))
            # A saved user value moves too, but a custom key is left alone.
            write_settings(path, "F7", with_value=True)
            ensure_fade_key_free(path)
            data = json.loads(path.read_text(encoding="utf-8"))
            fade = [item for item in data["settings"] if item["key"] == "FadeKey"][0]
            self.assertEqual(fade["value"], "Shift+F7")

    def test_custom_key_is_kept(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "overtone.settings.json"
            write_settings(path, "F8")
            before = path.read_text(encoding="utf-8")
            old, new = ensure_fade_key_free(path)
            self.assertEqual((old, new), ("F8", "F8"))
            self.assertEqual(path.read_text(encoding="utf-8"), before)

    def test_garbage_is_not_valid(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "overtone.settings.json"
            path.write_text("not json", encoding="utf-8")
            self.assertFalse(settings_valid(path))
            self.assertEqual(ensure_fade_key_free(path), ("", ""))

    def test_plan_keeps_saved_settings_and_allows_drift(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = make_game(base)
            payload = make_payload(base)
            game = build_game_paths(root)
            store = ModeAssetStore(
                base / "appdata",
                game,
                base / "wwmi",
                require_legacy_proxy=False,
                overtone_payload=payload,
                overtone_allow_drift=True,
            )
            store.ensure_overtone()
            store.install_plan(store.overtone_plan())

            settings = game.win64 / "overtone.settings.json"
            write_settings(settings, "F7")
            self.assertEqual(ensure_fade_key_free(settings)[1], "Shift+F7")
            saved = settings.read_text(encoding="utf-8")

            # A later switch must not reset the saved settings file...
            store.install_plan(store.overtone_plan())
            self.assertEqual(settings.read_text(encoding="utf-8"), saved)
            # ...and its drift must not fail the plan or the deployed check.
            self.assertEqual(store.verify_plan(store.overtone_plan()), [])
            # The dummy payload DLLs cannot match the real pins, but the
            # settings file must not be reported as a problem.
            self.assertFalse(
                any(
                    SETTINGS_FILE in problem
                    for problem in store.overtone_deployed_problems()
                )
            )


if __name__ == "__main__":
    unittest.main()
