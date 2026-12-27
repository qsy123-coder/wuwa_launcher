from __future__ import annotations

import ctypes
import os
import unittest
from ctypes import wintypes
from types import SimpleNamespace
from unittest import mock

from wuwa_dx12_launcher.core import medium_process as mp
from wuwa_dx12_launcher.core.errors import AppError, ErrorCode
from wuwa_dx12_launcher.gui import launch_page as launch_page_module
from wuwa_dx12_launcher.gui.launch_page import LaunchPage


class SpawnMediumTests(unittest.TestCase):
    def _common(self):
        return (
            mock.patch.object(mp, "_configure"),
            mock.patch.object(mp, "_log_route"),
            mock.patch.object(mp._kernel32, "CloseHandle"),
        )

    def test_explorer_medium_token_is_preferred(self):
        p1, p2, p3 = self._common()
        with p1, p2, p3, mock.patch.object(
            mp, "explorer_pid", return_value=123
        ), mock.patch.object(
            mp, "_duplicate_pid_token", return_value=(111, "")
        ), mock.patch.object(
            mp, "_token_elevated", return_value=False
        ), mock.patch.object(
            mp, "_token_integrity_rid", return_value=0x2000
        ), mock.patch.object(
            mp, "_spawn_with_token", return_value=(True, 0, "")
        ) as spawn, mock.patch.object(
            mp, "_candidate_medium_pids"
        ) as candidates, mock.patch.object(
            mp, "_synthesized_medium_token"
        ) as synth:
            result = mp.spawn_medium("cmd", ".")
        self.assertEqual(result, (True, 0, ""))
        spawn.assert_called_once()
        candidates.assert_not_called()
        synth.assert_not_called()

    def test_elevated_explorer_falls_back_to_other_medium_process(self):
        p1, p2, p3 = self._common()
        with p1, p2, p3, mock.patch.object(
            mp, "explorer_pid", return_value=123
        ), mock.patch.object(
            mp,
            "_duplicate_pid_token",
            side_effect=[(111, ""), (222, "")],
        ), mock.patch.object(
            mp, "_token_elevated", side_effect=[True, False]
        ), mock.patch.object(
            mp, "_token_integrity_rid", return_value=0x2000
        ), mock.patch.object(
            mp, "_candidate_medium_pids", return_value=[(55, "runtimebroker.exe")]
        ), mock.patch.object(
            mp, "_spawn_with_token", return_value=(True, 0, "")
        ) as spawn, mock.patch.object(
            mp, "_synthesized_medium_token"
        ) as synth:
            result = mp.spawn_medium("cmd", ".")
        self.assertEqual(result, (True, 0, ""))
        spawn.assert_called_once()
        self.assertEqual(spawn.call_args.args[0], 222)
        synth.assert_not_called()

    def test_synthesized_medium_token_used_when_no_medium_process(self):
        p1, p2, p3 = self._common()
        with p1, p2, p3, mock.patch.object(
            mp, "explorer_pid", return_value=None
        ), mock.patch.object(
            mp, "_candidate_medium_pids", return_value=[]
        ), mock.patch.object(
            mp, "_synthesized_medium_token", return_value=(333, "")
        ), mock.patch.object(
            mp, "_spawn_with_token", return_value=(True, 0, "")
        ) as spawn, mock.patch.object(
            mp, "_direct_spawn"
        ) as direct:
            result = mp.spawn_medium("cmd", ".")
        self.assertEqual(result, (True, 0, ""))
        self.assertEqual(spawn.call_args.args[0], 333)
        direct.assert_not_called()

    def test_direct_launch_is_last_resort(self):
        p1, p2, p3 = self._common()
        with p1, p2, p3, mock.patch.object(
            mp, "explorer_pid", return_value=123
        ), mock.patch.object(
            mp, "_duplicate_pid_token", return_value=(111, "")
        ), mock.patch.object(
            mp, "_token_elevated", return_value=True
        ), mock.patch.object(
            mp, "_candidate_medium_pids", return_value=[]
        ), mock.patch.object(
            mp, "_synthesized_medium_token", return_value=(None, "boom")
        ), mock.patch.object(
            mp, "_direct_spawn", return_value=(True, 7, "")
        ) as direct:
            result = mp.spawn_medium("cmd", ".")
        self.assertEqual(result, (True, 7, ""))
        direct.assert_called_once()

    def test_all_routes_failing_reports_reasons(self):
        p1, p2, p3 = self._common()
        with p1, p2, p3, mock.patch.object(
            mp, "explorer_pid", return_value=None
        ), mock.patch.object(
            mp, "_candidate_medium_pids", return_value=[]
        ), mock.patch.object(
            mp, "_synthesized_medium_token", return_value=(None, "no-token")
        ), mock.patch.object(
            mp, "_direct_spawn", return_value=(False, None, "direct=denied")
        ):
            started, code, error = mp.spawn_medium("cmd", ".")
        self.assertFalse(started)
        self.assertIsNone(code)
        self.assertIn("explorer", error)
        self.assertIn("no-token", error)

    def test_each_route_failure_is_logged(self):
        p1, p2, p3 = self._common()
        with p1, p2, p3, mock.patch.object(
            mp, "explorer_pid", return_value=123
        ), mock.patch.object(
            mp, "_duplicate_pid_token", return_value=(111, "")
        ), mock.patch.object(
            mp, "_token_elevated", return_value=True
        ), mock.patch.object(
            mp, "_candidate_medium_pids", return_value=[]
        ), mock.patch.object(
            mp, "_synthesized_medium_token", return_value=(333, "")
        ), mock.patch.object(
            mp, "_spawn_with_token", return_value=(True, 1, "")
        ), mock.patch.object(mp, "_log_route") as log:
            started, code, _error = mp.spawn_medium("cmd", ".")
        self.assertTrue(started)
        self.assertEqual(code, 1)
        messages = " ".join(
            str(call.args[0]) for call in log.call_args_list
        )
        self.assertIn("进程已提权", messages)
        self.assertIn("同会话中权限候选进程 0 个", messages)
        self.assertIn("exit_code=1", messages)

    @unittest.skipUnless(os.name == "nt", "Windows only")
    def test_synthesized_token_has_user_default_dacl(self):
        mp._configure()
        token, error = mp._synthesized_medium_token()
        self.assertIsNotNone(token, error)
        try:
            ok, dacl_error = mp._apply_user_default_dacl(token)
            self.assertTrue(ok, dacl_error)
            size = wintypes.DWORD(0)
            mp._advapi32.GetTokenInformation(
                token, 6, None, 0, ctypes.byref(size)
            )
            self.assertGreater(size.value, 0)
        finally:
            if token:
                mp._kernel32.CloseHandle(token)


class LaunchElevationTests(unittest.TestCase):
    def _page(self):
        page = object.__new__(LaunchPage)
        calls = []

        class Mutex:
            closed = False

            def close(self):
                self.closed = True

        mutex = Mutex()
        page.app = SimpleNamespace(
            dual_mode=SimpleNamespace(require_admin=True),
            app_mutex=mutex,
            save_config=lambda: None,
        )
        page.window = SimpleNamespace(_close=lambda: calls.append("close"))
        page.mutex = mutex
        page.close_calls = calls
        page.status_updates = []
        page.banners = []
        page.after_calls = []
        page._relaunching_admin = False
        page._set_status = lambda text: page.status_updates.append(text)
        page._set_banner = lambda text, tone: page.banners.append((text, tone))
        page.after = lambda delay, cb: page.after_calls.append((delay, cb))
        return page

    def test_needs_admin_tracks_require_admin_and_is_admin(self):
        page = self._page()
        with mock.patch(
            "wuwa_dx12_launcher.core.win32.is_admin", return_value=False
        ):
            self.assertTrue(page._needs_admin_for_start())
        with mock.patch(
            "wuwa_dx12_launcher.core.win32.is_admin", return_value=True
        ):
            self.assertFalse(page._needs_admin_for_start())
        page.app.dual_mode.require_admin = False
        self.assertFalse(page._needs_admin_for_start())

    def test_offer_admin_relaunch_releases_mutex_before_elevating(self):
        page = self._page()
        with mock.patch.object(
            launch_page_module, "ask_confirm", return_value=True
        ), mock.patch(
            "wuwa_dx12_launcher.core.win32.relaunch_self_as_admin",
            return_value=42,
        ) as relaunch:
            self.assertTrue(page._offer_admin_relaunch("需要权限"))
        self.assertTrue(page.mutex.closed)
        self.assertIsNone(page.app.app_mutex)
        relaunch.assert_called_once_with(["--gui"])
        self.assertEqual(len(page.after_calls), 1)
        page.after_calls[0][1]()
        self.assertEqual(page.close_calls, ["close"])

    def test_offer_admin_relaunch_cancel_does_nothing(self):
        page = self._page()
        with mock.patch.object(
            launch_page_module, "ask_confirm", return_value=False
        ), mock.patch(
            "wuwa_dx12_launcher.core.win32.relaunch_self_as_admin"
        ) as relaunch:
            self.assertFalse(page._offer_admin_relaunch("需要权限"))
        relaunch.assert_not_called()
        self.assertFalse(page.mutex.closed)

    def test_start_offers_admin_relaunch_instead_of_starting(self) -> None:
        page = self._page()
        page._ready = True
        page._busy = False
        page._overtone_only = False
        page.mode_var = SimpleNamespace(get=lambda: "dx11")
        page._needs_admin_for_start = lambda: True
        with mock.patch.object(
            page, "_offer_admin_relaunch", return_value=True
        ) as offer, mock.patch.object(
            launch_page_module, "ProcessGuard"
        ) as guard:
            page.start("dx11")
        offer.assert_called_once()
        guard.assert_not_called()

    def test_maybe_offer_admin_only_for_admin_error_codes(self):
        page = self._page()
        with mock.patch.object(
            page, "_offer_admin_relaunch", return_value=True
        ) as offer:
            self.assertTrue(
                page._maybe_offer_admin(
                    AppError(ErrorCode.ADMIN_REQUIRED, "需要管理员权限")
                )
            )
            offer.assert_called_once()
            self.assertFalse(
                page._maybe_offer_admin(RuntimeError("其他错误"))
            )

    def test_handle_error_offers_admin_relaunch_for_admin_errors(self):
        page = self._page()
        page._set_busy = lambda *args, **kwargs: None
        page._log = SimpleNamespace(error=lambda *args, **kwargs: None)
        with mock.patch.object(
            page, "_maybe_offer_admin", return_value=True
        ) as offer, mock.patch.object(
            launch_page_module, "show_error"
        ) as show:
            page._handle_error(
                AppError(ErrorCode.ADMIN_REQUIRED, "需要管理员权限")
            )
        offer.assert_called_once()
        show.assert_not_called()


class CliStartupTests(unittest.TestCase):
    def test_gui_start_does_not_request_elevation(self):
        from wuwa_dx12_launcher import cli

        app = SimpleNamespace(app_mutex=None, run_gui=lambda: None)
        instance = SimpleNamespace(already_running=False, close=lambda: None)
        with mock.patch(
            "wuwa_dx12_launcher.core.win32.is_admin", return_value=False
        ), mock.patch(
            "wuwa_dx12_launcher.core.win32.relaunch_self_as_admin"
        ) as relaunch, mock.patch(
            "wuwa_dx12_launcher.core.win32.SingleInstance",
            return_value=instance,
        ), mock.patch.object(
            cli.startup_log, "log"
        ), mock.patch.object(
            cli.startup_log, "mark_phase"
        ):
            code = cli._run_gui(app, [])
        self.assertEqual(code, 0)
        relaunch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
