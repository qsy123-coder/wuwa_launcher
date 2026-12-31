from __future__ import annotations

import json
import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from wuwa_dx12_launcher.core import failure_report, remote_http
from wuwa_dx12_launcher.core.errors import AppError


class _FakeResponse:
    def __init__(self, status_code=200, payload=None, text=""):
        self.status_code = status_code
        self._payload = payload
        self.text = text or (json.dumps(payload) if payload is not None else "")

    def json(self):
        if self._payload is None:
            raise ValueError("no json")
        return self._payload

    def close(self):
        pass


class RemoteConfigTests(unittest.TestCase):
    def test_remote_config_fields_round_trip(self):
        from wuwa_dx12_launcher.core.config import AppConfig

        cfg = AppConfig.from_dict(
            {
                "remote_base_url": "https://example.test/wuwa/",
                "failure_report_enabled": False,
                "launcher_update_enabled": 0,
            }
        )
        self.assertEqual(cfg.remote_base_url, "https://example.test/wuwa/")
        self.assertIs(cfg.failure_report_enabled, False)
        self.assertIs(cfg.launcher_update_enabled, False)
        data = cfg.to_dict()
        self.assertEqual(data["remote_base_url"], "https://example.test/wuwa/")
        self.assertIs(data["failure_report_enabled"], False)


class FailureReportBuildTests(unittest.TestCase):
    def test_build_report_contains_error_config_and_logs(self):
        with tempfile.TemporaryDirectory() as tmp:
            logs_dir = Path(tmp) / "logs"
            logs_dir.mkdir()
            (logs_dir / "startup.log").write_text("boom line\n", encoding="utf-8")
            (logs_dir / "last-run.json").write_text('{"phase": "exit"}', encoding="utf-8")
            local = Path(tmp) / "local"
            (local / "Overtone" / "wuwa").mkdir(parents=True)
            (local / "Overtone" / "timbre.log").write_text(
                "timbre line\n", encoding="utf-8"
            )
            (local / "Overtone" / "wuwa" / "overtone.log").write_text(
                "overtone line\n", encoding="utf-8"
            )
            config = SimpleNamespace(
                game_root=str(Path(tmp) / "game"),
                wwmi_dir=str(Path(tmp) / "wwmi"),
                mode="overtone",
                overtone_library="",
                proxy=SimpleNamespace(url="http://user:secret@proxy:7897"),
            )
            context = failure_report.build_context(
                SimpleNamespace(config=config, paths=SimpleNamespace(logs=logs_dir)),
                version="0.6.17",
                logs_dir=logs_dir,
            )
            context["localappdata"] = str(local)
            exc = AppError(
                "E030",
                "Overtone 运行时部署失败",
                hint="检查游戏目录",
                detail="deploy_runtime NotFound",
            )
            report = failure_report.build_report(
                exc, target="overtone", trigger="start_failed", context=context
            )
            self.assertEqual(report["schema"], 1)
            self.assertRegex(report["id"], r"^[A-Za-z0-9_-]{8,96}$")
            self.assertEqual(report["version"], "0.6.17")
            self.assertEqual(report["target"], "overtone")
            self.assertEqual(report["error"]["code"], "E030")
            self.assertIn("检查游戏目录", report["error"]["hint"])
            self.assertIn("deploy_runtime NotFound", report["error"]["detail"])
            self.assertIn("AppError", report["error"]["traceback"])
            # Proxy credentials must never be shipped.
            self.assertNotIn("proxy", report["context"]["config"])
            self.assertNotIn("secret", json.dumps(report, ensure_ascii=False))
            names = set(report["logs"])
            self.assertIn("logs/startup.log", names)
            self.assertIn("logs/last-run.json", names)
            self.assertIn("overtone/timbre.log", names)
            self.assertIn("overtone/overtone.log", names)
            self.assertIn("boom line", report["logs"]["logs/startup.log"]["text"])

    def test_log_tails_are_bounded(self):
        with tempfile.TemporaryDirectory() as tmp:
            logs_dir = Path(tmp) / "logs"
            logs_dir.mkdir()
            big = "x" * (failure_report.MAX_LOG_TAIL + 4096)
            (logs_dir / "startup.log").write_text(big, encoding="utf-8")
            context = failure_report.build_context(
                SimpleNamespace(
                    config=SimpleNamespace(),
                    paths=SimpleNamespace(logs=logs_dir),
                ),
                version="0.6.17",
                logs_dir=logs_dir,
            )
            report = failure_report.build_report(
                RuntimeError("boom"), context=context
            )
            entry = report["logs"]["logs/startup.log"]
            self.assertTrue(entry["truncated"])
            self.assertLessEqual(
                len(entry["text"].encode("utf-8")),
                failure_report.MAX_LOG_TAIL,
            )


class FailureReportUploadTests(unittest.TestCase):
    def test_post_report_uses_token_and_parses_response(self):
        calls = []

        def fake_request(method, url, **kwargs):
            calls.append((method, url, kwargs))
            return _FakeResponse(200, {"ok": True, "id": "wr_1", "bytes": 123})

        with mock.patch.object(
            remote_http, "request", side_effect=fake_request
        ):
            result = failure_report.post_report(
                {"id": "wr_1"}, "https://example.test/wuwa"
            )
        self.assertEqual(result, {"ok": True, "id": "wr_1", "bytes": 123})
        method, url, kwargs = calls[0]
        self.assertEqual(method, "POST")
        self.assertEqual(url, "https://example.test/wuwa/v1/reports")
        self.assertEqual(
            kwargs["headers"]["X-Wuwa-Token"], failure_report.CLIENT_TOKEN
        )

    def test_async_report_success_removes_pending_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            logs_dir = Path(tmp) / "logs"
            logs_dir.mkdir()
            app = SimpleNamespace(
                config=SimpleNamespace(game_root="", wwmi_dir=""),
                paths=SimpleNamespace(logs=logs_dir),
            )
            posted = []

            def fake_post(payload, base_url, **kwargs):
                posted.append((payload, base_url))
                return {"ok": True, "id": payload["id"], "bytes": 10}

            with mock.patch.object(
                failure_report, "post_report", side_effect=fake_post
            ):
                thread = failure_report.report_launch_failure_async(
                    AppError("E030", "failed"),
                    target="overtone",
                    app=app,
                    base_url="https://example.test/wuwa/",
                    version="0.6.17",
                    logs_dir=logs_dir,
                )
                self.assertIsNotNone(thread)
                thread.join(5)
            self.assertEqual(len(posted), 1)
            self.assertEqual(posted[0][0]["target"], "overtone")
            pending = logs_dir / "failure-reports"
            self.assertEqual(list(pending.glob("*.json")), [])

    def test_failed_upload_stays_pending_and_flushes(self):
        with tempfile.TemporaryDirectory() as tmp:
            logs_dir = Path(tmp) / "logs"
            logs_dir.mkdir()
            with mock.patch.object(
                failure_report,
                "post_report",
                return_value={"ok": False, "error": "offline"},
            ):
                thread = failure_report.report_launch_failure_async(
                    AppError("E030", "failed"),
                    target="overtone",
                    base_url="https://example.test/wuwa/",
                    logs_dir=logs_dir,
                )
                thread.join(5)
            files = list((logs_dir / "failure-reports").glob("*.json"))
            self.assertEqual(len(files), 1)
            with mock.patch.object(
                failure_report,
                "post_report",
                return_value={"ok": True, "id": "x", "bytes": 99},
            ):
                result = failure_report.send_pending_reports(
                    "https://example.test/wuwa/", logs_dir
                )
            self.assertEqual(result, {"sent": 1, "failed": 0, "remaining": 0})
            self.assertEqual(list((logs_dir / "failure-reports").glob("*.json")), [])


class LaunchFailureHookTests(unittest.TestCase):
    def test_report_launch_failure_delegates_with_overtone_target(self):
        from wuwa_dx12_launcher.gui.launch_page import LaunchPage

        page = object.__new__(LaunchPage)
        page._log = mock.Mock()
        page.app = SimpleNamespace(
            config=SimpleNamespace(
                failure_report_enabled=True,
                remote_base_url="https://example.test/wuwa/",
            ),
            paths=SimpleNamespace(logs=Path("X:/logs")),
        )
        exc = AppError("E030", "failed")
        with mock.patch(
            "wuwa_dx12_launcher.core.failure_report.report_launch_failure_async"
        ) as report:
            LaunchPage._report_launch_failure(page, exc)
        report.assert_called_once()
        kwargs = report.call_args.kwargs
        self.assertEqual(kwargs["target"], "overtone")
        self.assertEqual(kwargs["base_url"], "https://example.test/wuwa/")
        self.assertEqual(kwargs["trigger"], "start_failed")
        self.assertIs(kwargs["app"], page.app)

    def test_start_failed_reports_only_second_mode(self):
        from wuwa_dx12_launcher.gui.launch_page import LaunchPage

        def make_page():
            page = object.__new__(LaunchPage)
            page._report_launch_failure = mock.Mock()
            page._set_busy = mock.Mock()
            page._thread = mock.Mock()
            page._set_status = mock.Mock()
            page._set_banner = mock.Mock()
            page.primary = mock.Mock()
            page.mode_var = SimpleNamespace(get=lambda: "overtone")
            page.app = SimpleNamespace(
                dual_mode=SimpleNamespace(
                    restore_baseline=lambda on_status=None: {}
                )
            )
            return page

        overtone = make_page()
        LaunchPage._start_failed(overtone, AppError("E030", "failed"), "overtone")
        overtone._report_launch_failure.assert_called_once()

        dx12 = make_page()
        LaunchPage._start_failed(dx12, AppError("E030", "failed"), "dx12")
        dx12._report_launch_failure.assert_not_called()

        dx11 = make_page()
        dx11._report_launch_failure = mock.Mock()
        dx11._prepare = mock.Mock()
        dx11.app.prefer_bundled_xxmi = lambda: False
        dx11.app.runtime_fallback = lambda: False
        LaunchPage._start_failed(dx11, AppError("E032", "failed"), "dx11")
        dx11._report_launch_failure.assert_not_called()


if __name__ == "__main__":
    unittest.main()
