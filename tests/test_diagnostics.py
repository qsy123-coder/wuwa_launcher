from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from wuwa_dx12_launcher.core import diag_bundle, diagnostics, startup_log


class _FakePaths:
    def __init__(self, logs: Path) -> None:
        self.logs = logs
        self.base = logs.parent
        self.cache = logs.parent / "cache"
        self.config = logs.parent / "config.json"


class _FakeConfig:
    game_root = ""
    wwmi_dir = ""
    xxmi_exe = ""

    def to_dict(self) -> dict[str, object]:
        return {"game_root": "", "wwmi_dir": "", "xxmi_exe": ""}


class _FakeDualMode:
    def status(self) -> dict[str, object]:
        return {"detected_mode": "dx11"}


class _FakeApp:
    def __init__(self, logs: Path) -> None:
        self.paths = _FakePaths(logs)
        self.portable = None
        self.config = _FakeConfig()
        self.dual_mode = _FakeDualMode()
        self.startup_error = None


class StartupLogTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.log_dir = Path(self._tmp.name) / "logs"
        env = patch.dict(
            os.environ,
            {"WUWA_LOG_DIR": str(self.log_dir), "WUWA_NO_MSGBOX": "1"},
        )
        env.start()
        self.addCleanup(env.stop)
        startup_log.reset_for_tests()
        self.addCleanup(startup_log.reset_for_tests)

    def test_bootstrap_writes_session_header(self) -> None:
        path = startup_log.bootstrap()
        self.assertIsNotNone(path)
        text = Path(path).read_text(encoding="utf-8")
        self.assertIn("session=", text)
        self.assertIn("argv=", text)
        self.assertIn("frozen=", text)

    def test_log_and_phase(self) -> None:
        startup_log.bootstrap()
        startup_log.log("hello-marker")
        startup_log.mark_phase("unit-phase", extra=7)
        text = startup_log.log_path().read_text(encoding="utf-8")
        self.assertIn("hello-marker", text)
        phase = json.loads(
            (startup_log.log_dir() / "last-run.json").read_text(encoding="utf-8")
        )
        self.assertEqual(phase["phase"], "unit-phase")
        self.assertEqual(phase["extra"], 7)

    def test_log_exception_writes_single_crash_record(self) -> None:
        startup_log.bootstrap()
        try:
            raise RuntimeError("boom-unique")
        except RuntimeError as exc:
            startup_log.log_exception(exc)
        crashes = list(startup_log.log_dir().glob("crash-*.txt"))
        self.assertEqual(len(crashes), 1)
        text = crashes[0].read_text(encoding="utf-8")
        self.assertEqual(text.count("time="), 1)
        self.assertIn("boom-unique", text)
        self.assertIn("Traceback", text)

    def test_crash_record_contains_no_repeated_header(self) -> None:
        startup_log.bootstrap()
        path = startup_log._write_crash_file("only-once")
        text = Path(path).read_text(encoding="utf-8")
        self.assertEqual(text.count("platform="), 1)
        self.assertTrue(text.rstrip().endswith("only-once"))


def _obfuscate(plain: bytes) -> bytes:
    return bytes(value ^ (0xEF if value & 1 else 0xA5) for value in plain)


class DiagnosticsBundleTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.log_dir = self.root / "logs"
        env = patch.dict(
            os.environ,
            {"WUWA_LOG_DIR": str(self.log_dir), "WUWA_NO_MSGBOX": "1"},
        )
        env.start()
        self.addCleanup(env.stop)
        startup_log.reset_for_tests()
        self.addCleanup(startup_log.reset_for_tests)
        startup_log.bootstrap()

    def test_python_text_renders(self) -> None:
        text = diag_bundle._python_text()
        self.assertIn("sys.version", text)
        self.assertIn("tkinter", text)

    def test_emergency_bundle_contains_startup_log(self) -> None:
        startup_log.log("emergency-marker")
        archive = diag_bundle.emergency_diagnostics(
            "unit-test", output_dir=self.root / "out"
        )
        self.assertIsNotNone(archive)
        with zipfile.ZipFile(archive) as zf:
            names = zf.namelist()
            self.assertIn("README.txt", names)
            self.assertTrue(any(name.endswith("startup.log") for name in names))

    def test_full_bundle_with_fake_app(self) -> None:
        app_logs = self.root / "app-data" / "logs"
        app_logs.mkdir(parents=True)
        (app_logs / "launcher.log").write_text("app-log-line\n", encoding="utf-8")
        (app_logs / "launcher.log.1").write_text("rotated-line\n", encoding="utf-8")
        (app_logs / "empty.log").write_text("", encoding="utf-8")
        app = _FakeApp(app_logs)
        self.root.joinpath("appdata-none").mkdir(exist_ok=True)

        with patch.dict(os.environ, {"APPDATA": str(self.root / "appdata-none")}):
            archive = diag_bundle.build_diagnostics(app, reason="unit-reason")
        with zipfile.ZipFile(archive) as zf:
            names = zf.namelist()
            self.assertIn("logs/app/launcher.log", names)
            self.assertIn("logs/app/launcher.log.1", names)
            self.assertIn("python.txt", names)
            self.assertIn("probe.txt", names)
            self.assertIn("summary.json", names)
            self.assertIn("app-log-line", zf.read("logs/app/launcher.log").decode())
            self.assertIn(
                "0 bytes", zf.read("logs/app/empty.log").decode()
            )
            summary = json.loads(zf.read("summary.json"))
            self.assertEqual(summary["reason"], "unit-reason")

    def test_game_client_log_is_decoded_in_bundle(self) -> None:
        app_logs = self.root / "app-data" / "logs"
        app_logs.mkdir(parents=True)
        app = _FakeApp(app_logs)
        game = self.root / "game"
        logs = game / "Client" / "Saved" / "Logs"
        logs.mkdir(parents=True)
        plain = (
            "﻿Log file open, [2026.12.08-21.39.55]\n"
            "热更完成\n"
            "Unhandled Exception: EXCEPTION_ACCESS_VIOLATION reading 0x178\n"
        ).encode("utf-8")
        (logs / "Client.log").write_bytes(_obfuscate(plain))
        app.config.game_root = str(game)

        archive = diag_bundle.build_diagnostics(app, reason="game-log")
        with zipfile.ZipFile(archive) as zf:
            text = zf.read("logs/game/Client.log").decode("utf-8", "replace")
        self.assertIn("decoded", text)
        self.assertIn("热更完成", text)
        self.assertIn("EXCEPTION_ACCESS_VIOLATION", text)

    def test_overtone_snapshot_includes_mod_inventory_and_vault(self) -> None:
        from wuwa_dx12_launcher.core.overtone_vault import save_description

        app_logs = self.root / "app-data" / "logs"
        app_logs.mkdir(parents=True)
        app = _FakeApp(app_logs)
        wwmi = self.root / "WWMI"
        mods = wwmi / "Mods"
        mod = mods / "character" / "lily" / "NewMod"
        mod.mkdir(parents=True)
        (mod / "mod.ini").write_text("[TextureOverrideX]\n", encoding="utf-8")
        (mod / "overtone.mod.toml").write_text(
            'id = "abc"\nname = "NewMod"\nobject = "lily"\n',
            encoding="utf-8",
        )
        (mod / ".overtone").mkdir()
        (mod / ".overtone" / "state.toml").write_text("x = 1\n", encoding="utf-8")
        (mods / "overtone.profile.toml").write_text(
            'version = 2\nserial = 1\n\n[drawn]\nselected = [\n'
            '  { id = "abc", was = "character/lily/NewMod" },\n]\n',
            encoding="utf-8",
        )
        app.config.wwmi_dir = str(wwmi)
        appdata = self.root / "appdata"
        (appdata / "Overtone").mkdir(parents=True)
        self.assertTrue(
            save_description(app.paths.cache, mod, "character/lily/NewMod")
        )

        with patch.dict(os.environ, {"APPDATA": str(appdata)}):
            archive = diag_bundle.build_diagnostics(app, reason="overtone-snapshot")
        with zipfile.ZipFile(archive) as zf:
            names = zf.namelist()
            self.assertIn("overtone-state.json", names)
            self.assertIn("mods-inventory.txt", names)
            self.assertIn("overtone-vault.txt", names)
            state = json.loads(zf.read("overtone-state.json"))
            self.assertEqual(state["described"], 1)
            self.assertEqual(state["mods"][0]["id"], "abc")
            self.assertEqual(len(state["vault"]), 1)
            self.assertIn("NewMod", zf.read("mods-inventory.txt").decode())

    def test_setup_logging_writes_file_and_memory(self) -> None:
        log_dir = self.root / "normal"
        logger = diagnostics.setup_logging(log_dir, debug=True)

        def close_handlers() -> None:
            for handler in list(logger.handlers):
                logger.removeHandler(handler)
                try:
                    handler.close()
                except Exception:
                    pass

        self.addCleanup(close_handlers)
        logger.info("hi-from-test")
        self.assertIn(
            "hi-from-test",
            (log_dir / "launcher.log").read_text(encoding="utf-8"),
        )
        self.assertIn("hi-from-test", diagnostics.recent_log_text())

    def test_setup_logging_bootstraps_when_missing(self) -> None:
        startup_log.reset_for_tests()
        log_dir = self.root / "fresh-normal"
        logger = diagnostics.setup_logging(log_dir)

        def close_handlers() -> None:
            for handler in list(logger.handlers):
                logger.removeHandler(handler)
                try:
                    handler.close()
                except Exception:
                    pass

        self.addCleanup(close_handlers)
        self.assertIsNotNone(startup_log.log_path())
        logger.info("bootstrapped-by-setup")
        self.assertIn(
            "bootstrapped-by-setup",
            (log_dir / "launcher.log").read_text(encoding="utf-8"),
        )

    def test_compiled_entry_uses_exe_not_minus_m(self) -> None:
        from wuwa_dx12_launcher.core import win32

        exe = self.root / "FakeLauncher.exe"
        exe.write_bytes(b"MZ")
        import sys

        with patch.object(sys, "argv", [str(exe)]), patch.object(
            sys, "_nuitka_binary_dir", str(self.root), create=True
        ), patch.object(sys, "frozen", True, create=True):
            entry = win32._compiled_entry()
        self.assertEqual(entry, exe.resolve())

    def test_cli_diagnose_survives_application_failure(self) -> None:
        from wuwa_dx12_launcher import cli

        buffer = io.StringIO()
        with patch.object(
            cli, "Application", side_effect=RuntimeError("app-init-boom")
        ), contextlib.redirect_stdout(buffer):
            code = cli.main(["--diagnose"])
        self.assertEqual(code, 0)
        payload = json.loads(buffer.getvalue())
        self.assertIn("app-init-boom", payload["error"])
        archive = Path(payload["diagnostics"])
        self.assertTrue(archive.is_file())
        with zipfile.ZipFile(archive) as zf:
            self.assertIn("README.txt", zf.namelist())


if __name__ == "__main__":
    unittest.main()
