from __future__ import annotations

import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from wuwa_dx12_launcher.core.config import AppConfig
from wuwa_dx12_launcher.core.errors import AppError
from wuwa_dx12_launcher.core.mode_assets import ModeAssetStore
from wuwa_dx12_launcher.core.overtone_import import jasm_mods_dir
from wuwa_dx12_launcher.core.overtone_mode import (
    OVERTONE_FILES,
    OvertoneLauncher,
    clear_stale_dxgi_run_records,
    build_overtone_args,
    detect_installed_tier,
    tier_fallback_plan,
    ensure_fade_key_free,
    ensure_overtone_library,
    find_payload_dir,
    is_overtone_file,
    parse_run_line,
    runtime_version,
    verify_payload,
)
from wuwa_dx12_launcher.core.overtone_mods import set_official_mode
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

    def test_follow_game_drops_krqlv(self) -> None:
        args = build_overtone_args("hd", "", follow_game=True)
        self.assertEqual(args, ["-dx12", "-d3d12"])
        args = build_overtone_args("hd", "-novid", follow_game=True)
        self.assertEqual(args, ["-dx12", "-d3d12", "-novid"])

    def test_follow_game_still_filters_user_krqlv(self) -> None:
        args = build_overtone_args("uhd", "-krqlv=sd -dx11", follow_game=True)
        self.assertEqual(args, ["-dx12", "-d3d12"])

    def test_tier_detection_prefers_hd(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = make_game(Path(tmp))
            game = build_game_paths(root)
            self.assertEqual(detect_installed_tier(game), "sd")
            (game.content_dir / "UHD").mkdir()
            self.assertEqual(detect_installed_tier(game), "uhd")
            (game.content_dir / "HD").mkdir()
            self.assertEqual(detect_installed_tier(game), "hd")


class TierFallbackPlanTests(unittest.TestCase):
    def test_explicit_tier_falls_back_to_sd(self) -> None:
        self.assertEqual(tier_fallback_plan("hd"), [("sd", False)])
        self.assertEqual(tier_fallback_plan("uhd"), [("sd", False)])

    def test_sd_has_nothing_to_fall_back_to(self) -> None:
        self.assertEqual(tier_fallback_plan("sd"), [])

    def test_unknown_tier_still_falls_back_to_sd(self) -> None:
        self.assertEqual(tier_fallback_plan(""), [("sd", False)])

    def test_sd_is_always_a_fallback(self) -> None:
        # WuWa 的 SD 就是所有安装都有的基础包，不存在 Client/Content/SD 目录，
        # 所以目录探测里没有 sd 也必须允许回退。
        self.assertEqual(tier_fallback_plan("hd", {"hd"}), [("sd", False)])
        self.assertEqual(
            tier_fallback_plan("hd", {"uhd", "hd"}), [("sd", False)]
        )
        self.assertEqual(
            tier_fallback_plan("hd", {"hd", "sd"}), [("sd", False)]
        )
        self.assertEqual(tier_fallback_plan("hd", set()), [("sd", False)])

    def test_installed_tiers_reads_content_dirs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = make_game(Path(tmp))
            game = build_game_paths(root)
            launcher = OvertoneLauncher(AppConfig(), game)
            self.assertEqual(launcher._installed_tiers(), set())
            (game.content_dir / "HD").mkdir()
            self.assertEqual(launcher._installed_tiers(), {"hd"})

    def test_follow_game_is_off_by_default(self) -> None:
        # 3.8.x 的 Kuro 封装缺少 -krqlv 时会卡在引擎初始化前，见
        # overtone_mode 模块注释；这个开关只留作排查。
        self.assertFalse(AppConfig().overtone_follow_game_tier)
        self.assertTrue(AppConfig().overtone_tier_fallback)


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
                {
                    "dxgi.dll",
                    "d3d12.dll",
                    "version.dll",
                    "dxcompiler.dll",
                    "overtone.settings.json",
                },
            )
            removes = {item.target.name for item in plan.files if item.action == "remove"}
            self.assertIn("wwmi_dx12.addon64", removes)

    def test_launcher_reports_missing_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = make_game(Path(tmp))
            game = build_game_paths(root)
            launcher = OvertoneLauncher(AppConfig(), game)
            problems = launcher.verify()
            self.assertEqual(len(problems), 5)


NL = chr(13) + chr(10)


def _ini(*runtime_lines: str) -> str:
    return NL.join(
        [
            "[Overtone]",
            "Settings=2",
            "Defaults=2",
            "",
            "[Game.wuwa]",
            r"Library=F:\XXMI\WWMI\Mods",
            "",
            "[Runtime.wuwa]",
            *runtime_lines,
            "",
        ]
    )


class OvertoneRestageTests(unittest.TestCase):
    def test_stale_staged_copy_is_replaced(self) -> None:
        """A version bump must replace the staged host, not keep the old one.

        ``ensure_overtone`` used to return as soon as all four names existed,
        so the 26.1114 English ``dxgi.dll`` stayed staged under a 26.1130
        payload and every deploy copied it back into Win64.
        """
        from wuwa_dx12_launcher.core import mode_assets as assets
        from wuwa_dx12_launcher.core import overtone_mode as runtime

        new = b"zh-cn dxgi host" * 64
        files = {
            "overtone-dxgi.dll": ("dxgi.dll", hashlib.sha256(new).hexdigest())
        }
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = make_game(base)
            payload = base / "payload"
            payload.mkdir()
            (payload / "overtone-dxgi.dll").write_bytes(new)
            game = build_game_paths(root)
            with mock.patch.object(assets, "OVERTONE_FILES", files), mock.patch.object(
                assets, "OVERTONE_WIN64_FILES", ("dxgi.dll",)
            ), mock.patch.object(runtime, "OVERTONE_FILES", files):
                store = ModeAssetStore(
                    base / "appdata",
                    game,
                    base / "wwmi",
                    require_legacy_proxy=False,
                    overtone_payload=payload,
                )
                store.overtone.mkdir(parents=True, exist_ok=True)
                (store.overtone / "dxgi.dll").write_bytes(b"old english host")
                store.ensure_overtone()
                self.assertEqual(
                    (store.overtone / "dxgi.dll").read_bytes(), new
                )


class FadeKeyTests(unittest.TestCase):
    def _write(self, tmp: Path, text: str) -> Path:
        path = tmp / "settings.ini"
        path.write_text(text, encoding="utf-8", newline="")
        return path

    def _lines(self, path: Path) -> list[str]:
        return path.read_text(encoding="utf-8").splitlines()

    def test_stock_f7_is_moved_and_other_lines_survive(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write(Path(tmp), _ini("NoProximityFade=1", "FadeKey=F7"))
            old, new = ensure_fade_key_free(path)
            self.assertEqual((old, new), ("F7", "Shift+F7"))
            lines = self._lines(path)
            index = lines.index("[Runtime.wuwa]")
            self.assertIn("NoProximityFade=1", lines[index + 1 :])
            self.assertIn("FadeKey=Shift+F7", lines[index + 1 :])
            self.assertIn("[Game.wuwa]", lines)
            self.assertIn(r"Library=F:\XXMI\WWMI\Mods", lines)
            self.assertIn(bytes([13, 10]), path.read_bytes())

    def test_missing_line_is_added_inside_runtime(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write(Path(tmp), _ini("NoProximityFade=1"))
            old, new = ensure_fade_key_free(path)
            self.assertEqual((old, new), ("F7", "Shift+F7"))
            lines = self._lines(path)
            index = lines.index("[Runtime.wuwa]")
            self.assertIn("FadeKey=Shift+F7", lines[index + 1 :])
            self.assertNotIn("FadeKey", lines[:index])

    def test_custom_key_is_kept(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write(Path(tmp), _ini("NoProximityFade=1", "FadeKey=F8"))
            before = path.read_bytes()
            old, new = ensure_fade_key_free(path)
            self.assertEqual((old, new), ("F8", "F8"))
            self.assertEqual(path.read_bytes(), before)

    def test_missing_section_is_appended(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write(
                Path(tmp),
                NL.join(["[Overtone]", "Settings=2", "", "[Game.wuwa]", "Library=X", ""]),
            )
            ensure_fade_key_free(path)
            lines = self._lines(path)
            self.assertIn("[Runtime.wuwa]", lines)
            self.assertIn("FadeKey=Shift+F7", lines)

    def test_fadekey_in_another_section_is_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write(
                Path(tmp),
                NL.join(
                    [
                        "[Overtone]",
                        "FadeKey=F7",
                        "",
                        "[Runtime.wuwa]",
                        "NoProximityFade=1",
                        "",
                    ]
                ),
            )
            ensure_fade_key_free(path)
            lines = self._lines(path)
            overtone_index = lines.index("[Overtone]")
            self.assertEqual(lines[overtone_index + 1], "FadeKey=F7")
            runtime_index = lines.index("[Runtime.wuwa]")
            self.assertIn("FadeKey=Shift+F7", lines[runtime_index + 1 :])

    def test_missing_file_is_a_noop(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(ensure_fade_key_free(Path(tmp) / "nope.ini"), ("", ""))

    def test_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write(Path(tmp), _ini("FadeKey=Shift+F7"))
            before = path.read_bytes()
            self.assertEqual(ensure_fade_key_free(path), ("Shift+F7", "Shift+F7"))
            self.assertEqual(path.read_bytes(), before)


class JasmModsTests(unittest.TestCase):
    def test_reads_mods_folder_from_jasm_settings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            local = Path(tmp) / "local"
            mods = Path(tmp) / "XXMI" / "WWMI" / "Mods"
            mods.mkdir(parents=True)
            settings = local / "JASM" / "ApplicationData_WuWa" / "LocalSettings.json"
            settings.parent.mkdir(parents=True)
            settings.write_text(
                json.dumps(
                    {"ModManagerOptions": json.dumps({"ModsFolderPath": str(mods)})}
                ),
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {"LOCALAPPDATA": str(local)}):
                self.assertEqual(jasm_mods_dir(), mods)

    def test_missing_jasm_returns_none(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"LOCALAPPDATA": tmp}):
                self.assertIsNone(jasm_mods_dir())


class AutoIntakeTests(unittest.TestCase):
    def test_new_undescribed_mod_starts_timbre_once(self) -> None:
        from wuwa_dx12_launcher.core.overtone_import import IntakeReport

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            library = base / "Mods"
            mod = library / "character" / "lily" / "Beta"
            mod.mkdir(parents=True)
            (mod / ".JASM_ModConfig.json").write_text("{}", encoding="utf-8")
            bundle = base / "timbre"
            bundle.mkdir()
            (bundle / "timbre.exe").write_bytes(b"MZ")
            state = base / "intake.json"
            launcher = OvertoneLauncher(
                AppConfig(),
                None,
                timbre_dir=bundle,
                intake_state=state,
            )
            report = IntakeReport(before_converted=0, after_converted=1)
            with mock.patch(
                "wuwa_dx12_launcher.core.overtone_import.run_intake",
                return_value=report,
            ) as run:
                info = launcher._auto_intake({"library": str(library)})
            self.assertIsNotNone(info)
            self.assertEqual(run.call_count, 1)
            self.assertEqual(run.call_args.kwargs["bundled"], bundle)

    def test_disabled_mod_import_hints_to_enable_it(self) -> None:
        from wuwa_dx12_launcher.core.overtone_import import IntakeReport

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            library = base / "Mods"
            mod = library / "character" / "lily" / "DISABLED_Beta"
            mod.mkdir(parents=True)
            (mod / ".JASM_ModConfig.json").write_text("{}", encoding="utf-8")
            bundle = base / "timbre"
            bundle.mkdir()
            (bundle / "timbre.exe").write_bytes(b"MZ")
            launcher = OvertoneLauncher(
                AppConfig(),
                None,
                timbre_dir=bundle,
                intake_state=base / "intake.json",
            )

            def fake_run_intake(*args, **kwargs):
                # Timbre describes the folder but the prefix stays, so the
                # profile keeps it disabled and Overtone never draws it.
                (mod / "overtone.mod.toml").write_text(
                    'format = 98\nid = "x"\n', encoding="utf-8"
                )
                return IntakeReport(before_converted=0, after_converted=1)

            statuses: list[str] = []
            with mock.patch(
                "wuwa_dx12_launcher.core.overtone_import.run_intake",
                side_effect=fake_run_intake,
            ):
                info = launcher._auto_intake(
                    {"library": str(library)}, statuses.append
                )
            self.assertIsNotNone(info)
            self.assertTrue(
                any("DISABLED_" in text and "启用" in text for text in statuses),
                statuses,
            )


class EnsureOvertoneLibraryTests(unittest.TestCase):
    def _mod(self, mods: Path, name: str, described: bool) -> None:
        path = mods / name
        path.mkdir(parents=True, exist_ok=True)
        (path / ".JASM_ModConfig.json").write_text("{}", encoding="utf-8")
        if described:
            (path / "overtone.mod.toml").write_text(
                chr(10).join(['format = 98', 'id = "x"', 'name = "x"', ""]),
                encoding="utf-8",
            )

    def test_creates_settings_and_profile(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            appdata = Path(tmp) / "appdata"
            mods = Path(tmp) / "Mods"
            install = Path(tmp) / "Game"
            install.mkdir()
            self._mod(mods, "Alpha", described=True)
            self._mod(mods, "Beta", described=False)
            with mock.patch.dict(os.environ, {"APPDATA": str(appdata)}):
                info = ensure_overtone_library(mods, install)
            ini = appdata / "Overtone" / "settings.ini"
            text = ini.read_text(encoding="utf-8")
            self.assertIn(f"Library={mods}", text)
            self.assertIn(f"Install={install}", text)
            self.assertIn("Organize=1", text)
            profile = mods / "overtone.profile.toml"
            self.assertIn("[drawn]", profile.read_text(encoding="utf-8"))
            self.assertTrue(info["created_settings"])
            self.assertTrue(info["created_profile"])
            self.assertEqual(info["total"], 2)
            self.assertEqual(info["described"], 1)

    def test_overlay_language_is_written_on_create(self) -> None:
        """``[Overtone] Language=`` is what makes the zh-CN build draw Chinese."""
        with tempfile.TemporaryDirectory() as tmp:
            appdata = Path(tmp) / "appdata"
            mods = Path(tmp) / "Mods"
            install = Path(tmp) / "Game"
            install.mkdir()
            with mock.patch.dict(os.environ, {"APPDATA": str(appdata)}), mock.patch(
                "wuwa_dx12_launcher.core.overtone_mode.system_overtone_language",
                return_value="zh-CN",
            ):
                info = ensure_overtone_library(mods, install)
            text = (appdata / "Overtone" / "settings.ini").read_text(encoding="utf-8")
            self.assertIn("Language=zh-CN", text)
            self.assertEqual(info["language"], "zh-CN")

    def test_missing_language_is_filled_and_custom_kept(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            appdata = Path(tmp) / "appdata"
            ini = appdata / "Overtone" / "settings.ini"
            ini.parent.mkdir(parents=True)
            nl = chr(13) + chr(10)
            ini.write_text(
                nl.join(["[Overtone]", "Settings=2", "Defaults=2", "",
                         "[Game.wuwa]", "Library=X", ""]),
                encoding="utf-8",
                newline="",
            )
            mods = Path(tmp) / "Mods"
            install = Path(tmp) / "Game"
            install.mkdir()
            with mock.patch.dict(os.environ, {"APPDATA": str(appdata)}), mock.patch(
                "wuwa_dx12_launcher.core.overtone_mode.system_overtone_language",
                return_value="zh-CN",
            ):
                ensure_overtone_library(mods, install)
            self.assertIn("Language=zh-CN", ini.read_text(encoding="utf-8"))

            # A language the user already chose is never overwritten.
            text = ini.read_text(encoding="utf-8").replace("Language=zh-CN", "Language=ja")
            ini.write_text(text, encoding="utf-8", newline="")
            with mock.patch.dict(os.environ, {"APPDATA": str(appdata)}), mock.patch(
                "wuwa_dx12_launcher.core.overtone_mode.system_overtone_language",
                return_value="zh-CN",
            ):
                ensure_overtone_library(mods, install)
            self.assertIn("Language=ja", ini.read_text(encoding="utf-8"))

    def test_existing_valid_library_is_kept(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            appdata = Path(tmp) / "appdata"
            other = Path(tmp) / "OtherLib"
            other.mkdir()
            ini = appdata / "Overtone" / "settings.ini"
            ini.parent.mkdir(parents=True)
            nl = chr(13) + chr(10)
            ini.write_text(
                nl.join(
                    [
                        "[Overtone]",
                        "Settings=2",
                        "",
                        "[Game.wuwa]",
                        f"Library={other}",
                        r"Install=C:\Game",
                        "Organize=1",
                        "",
                    ]
                ),
                encoding="utf-8",
                newline="",
            )
            mods = Path(tmp) / "Mods"
            install = Path(tmp) / "Game"
            install.mkdir()
            with mock.patch.dict(os.environ, {"APPDATA": str(appdata)}):
                info = ensure_overtone_library(mods, install)
            self.assertIn(f"Library={other}", ini.read_text(encoding="utf-8"))
            self.assertFalse(info["created_settings"])

    def test_existing_profile_is_untouched(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            appdata = Path(tmp) / "appdata"
            mods = Path(tmp) / "Mods"
            mods.mkdir()
            nl = chr(10)
            profile = mods / "overtone.profile.toml"
            profile.write_text(
                nl.join(["version = 2", "serial = 9", "[drawn]", "selected = []", ""]),
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {"APPDATA": str(appdata)}):
                info = ensure_overtone_library(mods, Path(tmp) / "Game")
            self.assertIn("serial = 9", profile.read_text(encoding="utf-8"))
            self.assertFalse(info["created_profile"])

    def test_managed_library_is_switched_to_jasm(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            appdata = Path(tmp) / "appdata"
            managed = Path(tmp) / "portable" / "Mods"
            jasm = Path(tmp) / "jasm" / "Mods"
            managed.mkdir(parents=True)
            self._mod(jasm, "Alpha", described=True)
            ini = appdata / "Overtone" / "settings.ini"
            ini.parent.mkdir(parents=True)
            nl = chr(13) + chr(10)
            ini.write_text(
                nl.join(
                    [
                        "[Overtone]",
                        "Settings=2",
                        "",
                        "[Game.wuwa]",
                        f"Library={managed}",
                        r"Install=C:\Game",
                        "Organize=1",
                        "",
                    ]
                ),
                encoding="utf-8",
                newline="",
            )
            with mock.patch.dict(os.environ, {"APPDATA": str(appdata)}):
                info = ensure_overtone_library(
                    jasm, Path(tmp) / "Game", managed_mods=managed
                )
            text = ini.read_text(encoding="utf-8")
            self.assertIn(f"Library={jasm}", text)
            self.assertEqual(info["library"], str(jasm))
            self.assertTrue((jasm / "overtone.profile.toml").is_file())
            self.assertEqual((info["total"], info["described"]), (1, 1))

    def test_zero_described_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            appdata = Path(tmp) / "appdata"
            mods = Path(tmp) / "Mods"
            self._mod(mods, "Beta", described=False)
            with mock.patch.dict(os.environ, {"APPDATA": str(appdata)}):
                info = ensure_overtone_library(mods, Path(tmp) / "Game")
            self.assertEqual((info["total"], info["described"]), (1, 0))
            self.assertIn("需要 Timbre 导入", info["note"])

    def test_official_mode_counts_newer_descriptions(self) -> None:
        """Official Timbre writes a newer format; the launcher must count it, not re-import."""
        with tempfile.TemporaryDirectory() as tmp:
            appdata = Path(tmp) / "appdata"
            mods = Path(tmp) / "Mods"
            self._mod(mods, "Newer", described=True)
            (mods / "Newer" / "overtone.mod.toml").write_text(
                'format = 120\nid = "x"\n', encoding="utf-8"
            )
            with mock.patch.dict(os.environ, {"APPDATA": str(appdata)}):
                info = ensure_overtone_library(mods, Path(tmp) / "Game")
            self.assertEqual((info["total"], info["described"]), (1, 0))
            with mock.patch.dict(os.environ, {"APPDATA": str(appdata)}):
                info = ensure_overtone_library(
                    mods, Path(tmp) / "Game", official=True
                )
            self.assertEqual((info["total"], info["described"]), (1, 1))
            self.assertIn("官方托管", info["note"])


class OfficialHostTests(unittest.TestCase):
    def test_signature_identifies_a_newer_host(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            host = Path(tmp) / "dxgi.dll"
            host.write_bytes(
                b"MZ" + b"\x00" * 1024 + b"by overtone" + b"\x00" * 128
                + b"overtone.log"
            )
            self.assertTrue(is_overtone_file("overtone-dxgi.dll", host))
            other = Path(tmp) / "other.dll"
            other.write_bytes(b"MZ" + b"\x00" * 512 + b"ReShade")
            self.assertFalse(is_overtone_file("overtone-dxgi.dll", other))

    def test_signature_identifies_the_start_stub(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            stub = Path(tmp) / "version.dll"
            stub.write_bytes(b"MZ" + b"\x00" * 1024 + b"OvertoneStartStub")
            self.assertTrue(is_overtone_file("overtone-start.dll", stub))
            other = Path(tmp) / "version.dll"
            other.write_bytes(b"MZ" + b"\x00" * 512 + b"ReShade")
            self.assertFalse(is_overtone_file("overtone-start.dll", other))

    def test_runtime_version_is_read_from_the_host(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            host = Path(tmp) / "dxgi.dll"
            host.write_bytes(b"MZ" + b"\x00" * 256 + b"26.1201.0\x00")
            self.assertEqual(runtime_version(host), "26.1201.0")

    def test_official_verify_checks_presence_not_pins(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = make_game(base)
            game = build_game_paths(root)
            launcher = OvertoneLauncher(
                AppConfig(overtone_official=True),
                game,
            )
            for name in launcher.deployed_files():
                (game.win64 / name).write_bytes(b"official bytes " + name.encode())
            self.assertEqual(launcher.verify(), [])
            pinned = OvertoneLauncher(AppConfig(), game)
            self.assertTrue(pinned.verify())


class OfficialStoreTests(unittest.TestCase):
    def test_official_restages_the_changing_appdata_payload(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = make_game(base)
            game = build_game_paths(root)
            (base / "appdata" / "Overtone").mkdir(parents=True)
            payload = make_payload(base / "appdata" / "Overtone")
            store = ModeAssetStore(
                base / "appdata",
                game,
                base / "wwmi",
                require_legacy_proxy=False,
                overtone_payload=payload,
                overtone_official=True,
            )
            store.ensure_overtone()
            self.assertEqual(
                (store.overtone / "dxgi.dll").read_bytes(),
                (payload / "overtone-dxgi.dll").read_bytes(),
            )
            # The official Timbre updates the payload in place; the next
            # launch must restage the new bytes even though the staged copy
            # was complete.
            (payload / "overtone-dxgi.dll").write_bytes(b"next official host")
            store.ensure_overtone()
            self.assertEqual(
                (store.overtone / "dxgi.dll").read_bytes(),
                b"next official host",
            )


class LocalRuntimeVersionTests(unittest.TestCase):
    INDEX = """[[release]]
product = "runtime"
version = "26.1224.0"
[[release.file]]
name = "overtone-dxgi.dll"
size = 10
sha256 = "old-dxgi"
[[release]]
product = "runtime"
version = "26.1231.0"
[[release.file]]
name = "overtone-dxgi.dll"
size = 10
sha256 = "new-dxgi"
[[release.file]]
name = "overtone-d3d12-runtime.dll"
size = 20
sha256 = "{runtime_hash}"
"""

    def _launcher(self, base: Path, root: Path, runtime_hash: str):
        index = self.INDEX.format(runtime_hash=runtime_hash)
        appdata = base / "appdata"
        payload = appdata / "Overtone" / "payload"
        payload.mkdir(parents=True, exist_ok=True)
        local = base / "local"
        local.mkdir()
        (appdata / "com.timbre.app" / "releases").mkdir(parents=True)
        (appdata / "com.timbre.app" / "releases" / "kept.toml").write_text(
            index, encoding="utf-8"
        )
        launcher = OvertoneLauncher(
            AppConfig(), build_game_paths(root)
        )
        return launcher, payload, appdata, local, index

    def test_changes_toml_detects_version_after_runtime_dlls_move(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = make_game(base)
            launcher, payload, appdata, local, index = self._launcher(
                base, root, "unused"
            )
            (payload / "changes.toml").write_text(
                'product = "runtime"\nversion = "26.1231.0"\n',
                encoding="utf-8",
            )
            with mock.patch.dict(
                os.environ,
                {
                    "APPDATA": str(appdata),
                    "LOCALAPPDATA": str(local),
                },
            ):
                self.assertEqual(
                    launcher.overtone_runtime_version(index), "26.1231.0"
                )
                self.assertEqual(
                    launcher.current_overtone_version(), "26.1231.0"
                )

    def test_deployed_d3d12_runtime_hash_detects_version(self) -> None:
        import hashlib

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = make_game(base)
            win64 = root / "Client" / "Binaries" / "Win64"
            runtime_bytes = (
                b"MZ" + b"\x00" * 128 + b"by overtone" + b"overtone.log"
            )
            (win64 / "d3d12.dll").write_bytes(runtime_bytes)
            digest = hashlib.sha256(runtime_bytes).hexdigest()
            launcher, payload, appdata, local, index = self._launcher(
                base, root, digest
            )
            with mock.patch.dict(
                os.environ,
                {
                    "APPDATA": str(appdata),
                    "LOCALAPPDATA": str(local),
                },
            ):
                self.assertEqual(
                    launcher.overtone_runtime_version(index), "26.1231.0"
                )
                self.assertEqual(
                    launcher.current_overtone_version(), "26.1231.0"
                )


class DxgiRunRecordCleanupTests(unittest.TestCase):
    def _write(self, local: Path, text: str) -> Path:
        path = local / "Overtone" / "dxgi-runs.txt"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def test_removes_only_dead_unfinished_handed_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            local = Path(tmp)
            lines = [
                "# header",
                "version 1",
                "10.0.1 handed 111.aaa",
                "10.0.1 presented 111.aaa",
                "10.0.1 handed 222.bbb",
                "10.0.1 ended 222.bbb",
                "10.0.1 handed 99999999.ccc",
            ]
            path = self._write(local, chr(10).join(lines) + chr(10))
            removed = clear_stale_dxgi_run_records(local)
            self.assertEqual(removed, 1)
            kept = path.read_text(encoding="utf-8")
            self.assertIn("presented 111.aaa", kept)
            self.assertIn("ended 222.bbb", kept)
            self.assertNotIn("99999999.ccc", kept)
            self.assertTrue(kept.startswith("# header" + chr(10) + "version 1"))

    def test_keeps_live_game_run_record(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            local = Path(tmp)
            text = "version 1" + chr(10) + "10.0.1 handed 4242.ddd" + chr(10)
            path = self._write(local, text)
            with mock.patch(
                "wuwa_dx12_launcher.core.overtone_mode._dxgi_run_pid_is_game",
                return_value=True,
            ):
                removed = clear_stale_dxgi_run_records(local)
            self.assertEqual(removed, 0)
            self.assertEqual(path.read_text(encoding="utf-8"), text)

    def test_missing_file_and_healthy_records_are_untouched(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            local = Path(tmp)
            self.assertEqual(clear_stale_dxgi_run_records(local), 0)
            text = (
                "version 1"
                + chr(10)
                + "10.0.1 handed 1.a"
                + chr(10)
                + "10.0.1 presented 1.a"
                + chr(10)
            )
            path = self._write(local, text)
            self.assertEqual(clear_stale_dxgi_run_records(local), 0)
            self.assertEqual(path.read_text(encoding="utf-8"), text)

if __name__ == "__main__":

    unittest.main()
