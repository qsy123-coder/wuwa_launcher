from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest import mock

from wuwa_dx12_launcher.core import diag_bundle, overtone_mode
from wuwa_dx12_launcher.core import startup_log


class LaunchDiagnosticsTests(unittest.TestCase):
    def test_game_process_rows_keeps_only_game_processes(self) -> None:
        processes = [
            SimpleNamespace(
                info={
                    "pid": 10,
                    "ppid": 4,
                    "name": "Client-Win64-Shipping.exe",
                    "exe": r"C:\game\Client-Win64-Shipping.exe",
                    "cmdline": ["Client-Win64-Shipping.exe", "-dx12"],
                    "create_time": 1700000000,
                }
            ),
            SimpleNamespace(
                info={
                    "pid": 11,
                    "ppid": 4,
                    "name": "explorer.exe",
                    "exe": r"C:\Windows\explorer.exe",
                    "cmdline": ["explorer.exe"],
                    "create_time": 1700000000,
                }
            ),
            SimpleNamespace(
                info={
                    "pid": 12,
                    "ppid": 4,
                    "name": "Wuthering Waves.exe",
                    "exe": r"C:\game\Wuthering Waves.exe",
                    "cmdline": [],
                    "create_time": None,
                }
            ),
        ]
        with mock.patch.object(
            overtone_mode.psutil, "process_iter", return_value=processes
        ):
            rows = overtone_mode._game_process_rows()
        self.assertEqual([row["pid"] for row in rows], [10, 12])
        self.assertIn("-dx12", rows[0]["cmdline"])
        self.assertEqual(rows[1]["ppid"], 4)

    def test_watch_loop_logs_new_process_parent_and_window(self) -> None:
        rows_first: list[dict[str, object]] = []
        rows_new = [
            {
                "pid": 50,
                "ppid": 40,
                "name": "Client-Win64-Shipping.exe",
                "exe": r"C:\game\Client-Win64-Shipping.exe",
                "cmdline": "",
                "created": "",
            }
        ]
        calls = {"n": 0}

        def fake_rows():
            calls["n"] += 1
            return rows_first if calls["n"] == 1 else rows_new

        logs: list[str] = []
        with mock.patch.object(
            overtone_mode, "_game_process_rows", side_effect=fake_rows
        ), mock.patch.object(
            overtone_mode, "_log_game_process_snapshot"
        ), mock.patch.object(
            overtone_mode,
            "_parent_info",
            return_value={"pid": 40, "name": "Wuthering Waves.exe"},
        ), mock.patch.object(
            overtone_mode,
            "_visible_windows_for",
            return_value=[{"pid": 50, "title": "Wuthering Waves", "class": "UE"}],
        ), mock.patch.object(
            overtone_mode, "_watch_pid_exit"
        ), mock.patch.object(
            overtone_mode.threading, "Thread"
        ) as thread, mock.patch.object(
            overtone_mode.time, "sleep"
        ), mock.patch.object(
            overtone_mode.time, "monotonic", side_effect=[0.0, 0.0, 0.0, 1.0]
        ):
            thread.return_value.start.return_value = None
            with mock.patch.object(
                overtone_mode.startup_log,
                "log",
                side_effect=lambda *a, **k: logs.append(str(a[0])),
            ):
                overtone_mode._game_process_watch_loop(duration=0.05)
        text = "\n".join(logs)
        self.assertIn("进程出现", text)
        self.assertIn("Wuthering Waves.exe", text)
        self.assertIn("游戏窗口出现", text)

    def test_exit_watcher_logs_exit_code(self) -> None:
        logs: list[str] = []
        fake_proc = mock.Mock()
        fake_proc.wait.return_value = 7
        with mock.patch.object(
            overtone_mode.psutil, "Process", return_value=fake_proc
        ), mock.patch.object(
            startup_log, "log", side_effect=lambda *a, **k: logs.append(str(a[0]))
        ):
            overtone_mode._watch_pid_exit(123, "Client-Win64-Shipping.exe", 0.0)
        self.assertIn("exit_code=7", logs[-1])

    def test_processes_text_returns_json_rows(self) -> None:
        fake = SimpleNamespace(
            info={
                "pid": 9,
                "ppid": 4,
                "name": "Client-Win64-Shipping.exe",
                "exe": r"C:\game\Client-Win64-Shipping.exe",
                "cmdline": ["Client-Win64-Shipping.exe", "-dx12"],
                "create_time": 1700000000,
                "username": "PC\\Administrator",
            }
        )
        with mock.patch(
            "psutil.process_iter", return_value=[fake]
        ):
            text = diag_bundle._processes_text()
        self.assertIn('"ppid": 4', text)
        self.assertIn("Client-Win64-Shipping.exe", text)


if __name__ == "__main__":
    unittest.main()
