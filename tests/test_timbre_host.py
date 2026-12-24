from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest import mock

from wuwa_dx12_launcher.core import timbre_host


class WaitOwnedTests(unittest.TestCase):
    def test_stops_timbre_when_owner_launcher_dies(self) -> None:
        proc = SimpleNamespace(
            pid=1234,
            terminate=mock.Mock(),
            kill=mock.Mock(),
            wait=mock.Mock(return_value=0),
        )
        polls = iter([None, None, 0])
        proc.poll = lambda: next(polls, 0)  # type: ignore[assignment]
        with (
            mock.patch.object(timbre_host, "_pid_alive", return_value=False),
            mock.patch.object(timbre_host.time, "sleep"),
        ):
            timbre_host._wait_owned(proc, owner_pid=999)
        proc.terminate.assert_called_once()
        proc.kill.assert_not_called()

    def test_waits_for_timbre_while_owner_is_alive(self) -> None:
        proc = SimpleNamespace(
            pid=1234,
            terminate=mock.Mock(),
            kill=mock.Mock(),
            wait=mock.Mock(return_value=0),
        )
        polls = iter([None, None, 0])
        proc.poll = lambda: next(polls, 0)  # type: ignore[assignment]
        with (
            mock.patch.object(timbre_host, "_pid_alive", return_value=True),
            mock.patch.object(timbre_host.time, "sleep") as sleep,
        ):
            timbre_host._wait_owned(proc, owner_pid=999)
        proc.terminate.assert_not_called()
        self.assertEqual(sleep.call_count, 2)


class RunHostTests(unittest.TestCase):
    def test_dead_owner_is_reported_without_starting_timbre(self) -> None:
        import json
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            result = base / "ready.json"
            request = base / "request.json"
            request.write_text(
                json.dumps(
                    {
                        "exe": str(base / "timbre.exe"),
                        "cwd": str(base),
                        "env": {},
                        "result": str(result),
                        "owner_pid": 424242,
                    }
                ),
                encoding="utf-8",
            )
            with (
                mock.patch.object(timbre_host, "_pid_alive", return_value=False),
                mock.patch.object(timbre_host.subprocess, "Popen") as popen,
            ):
                code = timbre_host.run_host(request)
            self.assertEqual(code, 1)
            popen.assert_not_called()
            payload = json.loads(result.read_text(encoding="utf-8"))
            self.assertFalse(payload["ok"])
            self.assertIn("已退出", payload["error"])


if __name__ == "__main__":
    unittest.main()
