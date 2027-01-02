from __future__ import annotations

import itertools
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from wuwa_dx12_launcher.core import diag_bundle, overtone_mode, window_probe
from wuwa_dx12_launcher.core import startup_log


class LaunchDiagnosticsTests(unittest.TestCase):
    def test_watch_survives_lazy_pagefile_error(self) -> None:
        game = mock.Mock(info={"name": "Client-Win64-Shipping.exe"})
        game.as_dict.return_value = {"pid": 42, **game.info}

        def failing_sample():
            yield game
            raise OSError(1455, "insufficient paging file")

        with mock.patch.object(
            overtone_mode.psutil, "process_iter", side_effect=[failing_sample(), [game]]
        ) as sample:
            for _ in range(2):
                self.assertEqual(overtone_mode._game_process_rows()[0]["pid"], 42)
            sample.assert_called_with(["name"])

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
        for process in processes:
            process.as_dict = mock.Mock(return_value=process.info)
        with mock.patch.object(
            overtone_mode.psutil, "process_iter", return_value=processes
        ):
            rows = overtone_mode._game_process_rows()
        processes[1].as_dict.assert_not_called()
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

    def test_detect_client_restart_loop_spots_three_pids(self) -> None:
        ticks = {"value": 0.0}

        def monotonic():
            ticks["value"] += 0.1
            return ticks["value"]

        with mock.patch.object(
            overtone_mode,
            "_client_pids",
            side_effect=[[100], [100, 101], [100, 101, 102]],
        ), mock.patch.object(
            overtone_mode.time, "monotonic", side_effect=monotonic
        ), mock.patch.object(overtone_mode.time, "sleep"):
            churn, pids = overtone_mode._detect_client_restart_loop(
                100, window=2.5
            )
        self.assertTrue(churn)
        self.assertEqual(pids, [100, 101, 102])

    def test_detect_client_restart_loop_accepts_stable_process(self) -> None:
        ticks = itertools.count(0.0, 0.1)
        with mock.patch.object(
            overtone_mode, "_client_pids", return_value=[100]
        ), mock.patch.object(
            overtone_mode.time, "monotonic", side_effect=lambda: next(ticks)
        ), mock.patch.object(overtone_mode.time, "sleep"):
            churn, pids = overtone_mode._detect_client_restart_loop(
                100, window=0.5
            )
        self.assertFalse(churn)
        self.assertEqual(pids, [100])

    @unittest.skipUnless(os.name == "nt", "Windows only")
    def test_process_token_summary_reports_elevation_and_integrity(self) -> None:
        text = overtone_mode._process_token_summary(os.getpid())
        self.assertIn("elevated=", text)
        self.assertIn("integrity=", text)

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

    def test_dialog_like_window_detection(self) -> None:
        self.assertTrue(
            overtone_mode._is_dialog_like_window(
                {"class": "#32770", "title": ""}
            )
        )
        self.assertTrue(
            overtone_mode._is_dialog_like_window(
                {"class": "CustomClass", "title": "", "texts": []}
            )
        )
        self.assertFalse(
            overtone_mode._is_dialog_like_window(
                {"class": "UnrealWindow", "title": "鸣潮"}
            )
        )

    def test_watch_loop_logs_dialog_text_and_screenshot(self) -> None:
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
            return [] if calls["n"] == 1 else rows_new

        dialog = {
            "pid": 50,
            "hwnd": "0x1234",
            "title": "",
            "class": "#32770",
            "rect": [100, 100, 500, 300],
            "texts": [{"class": "Static", "text": "SDK 初始化失败，请重新初始化"}],
            "text": "SDK 初始化失败，请重新初始化",
        }
        logs: list[str] = []
        with mock.patch.object(
            overtone_mode, "_game_process_rows", side_effect=fake_rows
        ), mock.patch.object(
            overtone_mode, "_log_game_process_snapshot"
        ), mock.patch.object(
            overtone_mode,
            "_parent_info",
            return_value={"pid": 40, "name": "WuWaLauncher-Standard.exe"},
        ), mock.patch.object(
            overtone_mode, "_visible_windows_for", return_value=[dialog]
        ), mock.patch.object(
            overtone_mode,
            "_save_dialog_screenshot",
            return_value=r"C:\logs\dialog-50-1234.png",
        ) as shot, mock.patch.object(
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
        shot.assert_called_once()
        text = "\n".join(logs)
        self.assertIn("#32770", text)
        self.assertIn("SDK 初始化失败", text)
        self.assertIn("dialog-50-1234.png", text)

    def test_windows_text_reports_control_texts(self) -> None:
        row = {
            "hwnd": "0x2222",
            "pid": os.getpid(),
            "title": "",
            "class": "#32770",
            "visible": True,
            "enabled": True,
            "rect": [1, 2, 300, 200],
            "owner": "0x1111",
            "texts": [{"class": "Static", "text": "请重新启动游戏"}],
            "text": "请重新启动游戏",
        }
        with mock.patch.object(
            window_probe, "enumerate_windows", return_value=[row]
        ):
            text = diag_bundle._windows_text()
        self.assertIn('"class": "#32770"', text)
        self.assertIn("请重新启动游戏", text)
        self.assertIn('"process":', text)

    def test_capture_windows_saves_dialog_screenshot_index(self) -> None:
        row = {
            "hwnd": "0x2222",
            "pid": 6452,
            "title": "",
            "class": "#32770",
            "visible": True,
            "enabled": True,
            "rect": [1, 2, 300, 200],
            "owner": "",
            "texts": [{"class": "Static", "text": "SDK 初始化失败"}],
            "text": "SDK 初始化失败",
        }
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(
            window_probe, "enumerate_windows", return_value=[row]
        ), mock.patch.object(
            window_probe, "capture_window_png", return_value=True
        ) as grab:
            index = diag_bundle._capture_windows(Path(tmp))
            self.assertTrue((Path(tmp) / "windows" / "INDEX.txt").is_file())
        grab.assert_called_once()
        self.assertEqual(len(index), 1)
        self.assertIn("win-6452-2222.png", index[0])
        self.assertIn("SDK 初始化失败", index[0])

    @unittest.skipUnless(os.name == "nt", "Windows only")
    def test_enumerate_windows_for_self_pid_returns_list(self) -> None:
        rows = window_probe.enumerate_windows(pids={os.getpid()})
        self.assertIsInstance(rows, list)


if __name__ == "__main__":
    unittest.main()
