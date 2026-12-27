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
                any("步骤=popen_timbre" in msg for msg in messages)
            )
            log_exc.assert_called_once()
            self.assertIn(
                "popen_timbre", str(log_exc.call_args.args[1])
            )
            context.assert_called_once()
            payload = json.loads(result.read_text(encoding="utf-8"))
            self.assertFalse(payload["ok"])
            self.assertIn("PermissionError", payload["error"])


if __name__ == "__main__":
    unittest.main()
