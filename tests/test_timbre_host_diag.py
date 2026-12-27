from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from wuwa_dx12_launcher.core import timbre_host


class TimbreHostDiagnosticsTests(unittest.TestCase):
    def test_token_summary_reports_elevation_and_integrity(self) -> None:
        text = timbre_host._token_summary()
        self.assertIn("elevated=", text)
        self.assertIn("integrity=", text)

    def test_run_host_logs_step_and_traceback_when_popen_fails(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            request = root / "request.json"
            result = root / "ready.json"
            request.write_text(
                json.dumps(
                    {
                        "exe": str(root / "timbre.exe"),
                        "cwd": str(root),
                        "env": {},
                        "result": str(result),
                        "hide_windows": False,
                        "owner_pid": 0,
                    }
                ),
                encoding="utf-8",
            )
            denied = PermissionError(13, "拒绝访问", None, 5)
            with mock.patch.object(
                timbre_host.subprocess, "Popen", side_effect=denied
            ), mock.patch.object(
                timbre_host,
                "_create_process_native",
                side_effect=OSError(5, "拒绝访问"),
            ), mock.patch.object(
                timbre_host, "_log_failure_context"
            ) as context, mock.patch.object(
                timbre_host.startup_log, "log"
            ) as log, mock.patch.object(
                timbre_host.startup_log, "log_exception"
            ) as log_exc:
                code = timbre_host.run_host(request)
            self.assertEqual(code, 1)
            messages = [
                str(call.args[0]) for call in log.call_args_list
            ]
            self.assertTrue(
                any("subprocess.Popen 失败" in msg for msg in messages)
            )
            self.assertTrue(
                any("步骤=native_create_process" in msg for msg in messages)
            )
            log_exc.assert_called_once()
            self.assertIn(
                "native_create_process", str(log_exc.call_args.args[1])
            )
            context.assert_called_once()
            payload = json.loads(result.read_text(encoding="utf-8"))
            self.assertFalse(payload["ok"])
            self.assertIn("OSError", payload["error"])

    def test_run_host_uses_native_create_process_when_popen_denied(self) -> None:
        class FakeProc:
            pid = 4321

            def poll(self):
                return 0

            def wait(self, timeout=None):
                return 0

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            request = root / "request.json"
            result = root / "ready.json"
            request.write_text(
                json.dumps(
                    {
                        "exe": str(root / "timbre.exe"),
                        "cwd": str(root),
                        "env": {},
                        "result": str(result),
                        "hide_windows": False,
                        "owner_pid": 0,
                    }
                ),
                encoding="utf-8",
            )
            denied = PermissionError(13, "拒绝访问", None, 5)
            with mock.patch.object(
                timbre_host.subprocess, "Popen", side_effect=denied
            ), mock.patch.object(
                timbre_host, "_create_process_native", return_value=FakeProc()
            ) as native, mock.patch.object(
                timbre_host, "_log_failure_context"
            ) as context, mock.patch.object(
                timbre_host.startup_log, "log"
            ) as log:
                code = timbre_host.run_host(request)
            self.assertEqual(code, 0)
            native.assert_called_once()
            context.assert_not_called()
            messages = " ".join(
                str(call.args[0]) for call in log.call_args_list
            )
            self.assertIn("改用 CreateProcessW", messages)
            self.assertIn("方式=native", messages)
            payload = json.loads(result.read_text(encoding="utf-8"))
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["timbre_pid"], 4321)


if __name__ == "__main__":
    unittest.main()
