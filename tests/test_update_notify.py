from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest import mock

from wuwa_dx12_launcher.gui import launch_page, widgets
from wuwa_dx12_launcher.gui.launch_page import (
    LaunchPage,
    _update_version_text,
    _version_text,
)


class _FakeButton:
    def __init__(self) -> None:
        self.text = "更新"
        self.state = "normal"
        self.command = None
        self.dot = False
        self.dot_history: list[bool] = []

    def configure(self, cnf=None, **kwargs) -> None:
        if cnf:
            kwargs.update(cnf)
        if "text" in kwargs:
            self.text = str(kwargs["text"])
        if "state" in kwargs:
            self.state = str(kwargs["state"])
        if "command" in kwargs:
            self.command = kwargs["command"]

    def set_dot(self, visible: bool) -> None:
        self.dot = bool(visible)
        self.dot_history.append(self.dot)

    @property
    def has_dot(self) -> bool:
        return self.dot


class _FakeWindow:
    _revealed = True

    def __init__(self) -> None:
        self.update_button = _FakeButton()
        self.button_shown = False
        self.show_calls: list[tuple[str, object]] = []

    def show_update_button(self, label: str, command) -> None:
        self.update_button.configure(text=label, command=command, state="normal")
        self.update_button.set_dot(True)
        self.button_shown = True
        self.show_calls.append((label, command))

    def hide_update_button(self) -> None:
        self.update_button.set_dot(False)
        self.button_shown = False


class _FakePage:
    _check_updates_async = LaunchPage._check_updates_async
    _updates_check_failed = LaunchPage._updates_check_failed
    _updates_checked = LaunchPage._updates_checked
    _update_prompt = LaunchPage._update_prompt
    _prompt_update_available = LaunchPage._prompt_update_available
    _start_update = LaunchPage._start_update
    _resume_pending_update = LaunchPage._resume_pending_update
    _on_update_click = LaunchPage._on_update_click
    _update_done = LaunchPage._update_done
    _update_failed = LaunchPage._update_failed
    _set_version_chip = LaunchPage._set_version_chip
    _current_status_text = LaunchPage._current_status_text
    _schedule_update_retry = LaunchPage._schedule_update_retry
    _retry_auto_update_check = LaunchPage._retry_auto_update_check

    def __init__(self, check_result=None, check_error=None) -> None:
        self._update_checked = False
        self._update_checking = False
        self._update_check_manual = False
        self._update_retries = 0
        self._update_retry_job = None
        self._update_info = None
        self._updating = False
        self._pending_update = False
        self._busy = False
        self.status_text = ""
        self.run_after = True
        self.scheduled_after: list[tuple[int, object]] = []
        self.window = _FakeWindow()
        self.thread_calls: list[tuple] = []
        self.installer_calls = 0
        self.checker_calls = 0

        def checker():
            self.checker_calls += 1
            if check_error is not None:
                raise check_error
            return check_result

        def installer():
            self.installer_calls += 1
            return {"ok": True}

        self.app = SimpleNamespace(
            config=SimpleNamespace(overtone_update_check=True),
            dual_mode=SimpleNamespace(
                check_overtone_update=checker,
                install_overtone_update=installer,
            ),
        )

    def _alive(self) -> bool:
        return True

    def _set_status(self, text: str) -> None:
        self.status_text = text

    def refresh_values(self) -> None:
        pass

    def _refresh_values(self) -> None:
        pass

    def after(self, delay: int, callback):
        self.scheduled_after.append((delay, callback))
        if self.run_after:
            callback()
        return len(self.scheduled_after)

    def after_cancel(self, _job) -> None:
        pass

    def _thread(self, fn, done, error) -> None:
        self.thread_calls.append((fn, done, error))


class UpdateNotifyTests(unittest.TestCase):
    def test_detection_shows_dot_button_and_popup_confirm_starts_update(self) -> None:
        result = {
            "timbre": "26.1223.0",
            "update": {"version": "26.1224.0"},
        }
        page = _FakePage(check_result=result)
        page._check_updates_async()
        self.assertTrue(page._update_checking)
        self.assertEqual(len(page.thread_calls), 1)
        fn, done, _error = page.thread_calls[0]
        updated = fn()
        with mock.patch.object(
            launch_page, "ask_confirm", return_value=True
        ) as ask:
            done(updated)

        ask.assert_called_once()
        _page, title, prompt = ask.call_args.args[:3]
        self.assertIn("新版本", title)
        self.assertIn("26.1224.0", prompt)
        self.assertIn("当前版本：26.1223.0", prompt)
        self.assertEqual(ask.call_args.kwargs["confirm_text"], "立即更新")
        self.assertEqual(ask.call_args.kwargs["cancel_text"], "稍后")
        self.assertFalse(page._update_checking)
        self.assertTrue(page.window.button_shown)
        self.assertTrue(page.window.update_button.has_dot)
        self.assertEqual(page.window.show_calls[0][0], "更新 26.1224.0")
        # Confirming the popup starts the native installer directly.
        self.assertEqual(page.window.update_button.text, "正在更新 ...")
        self.assertEqual(page.window.update_button.state, "disabled")
        self.assertTrue(page._updating)
        self.assertEqual(page.installer_calls, 0)  # installer runs via _thread
        self.assertEqual(len(page.thread_calls), 2)
        self.assertIn("正在通过 Timbre 更新包更新", page.status_text)

        page._update_done({"ok": True})
        self.assertFalse(page._updating)
        self.assertFalse(page.window.button_shown)
        self.assertFalse(page.window.update_button.has_dot)

    def test_cancel_keeps_red_dot_button_and_button_click_can_update(self) -> None:
        result = {"update": {"version": "26.1225.0"}}
        page = _FakePage(check_result=result)
        with mock.patch.object(
            launch_page, "ask_confirm", return_value=False
        ) as ask:
            page._updates_checked(result)
        self.assertEqual(ask.call_count, 1)
        self.assertTrue(page.window.button_shown)
        self.assertTrue(page.window.update_button.has_dot)
        self.assertFalse(page._updating)
        self.assertIn("26.1225.0", page.status_text)
        self.assertIn("红点", page.status_text)
        self.assertEqual(len(page.thread_calls), 0)

        # Clicking the red-dot button prompts again and starts on confirm.
        with mock.patch.object(launch_page, "ask_confirm", return_value=True):
            page._on_update_click()
        self.assertTrue(page._updating)
        self.assertEqual(len(page.thread_calls), 1)

    def test_every_forced_check_prompts_again_but_auto_check_runs_once(self) -> None:
        result = {"update": {"version": "26.1224.0"}}
        page = _FakePage(check_result=result)
        page._check_updates_async()
        first_fn, first_done, _ = page.thread_calls[0]
        with mock.patch.object(
            launch_page, "ask_confirm", return_value=False
        ) as ask:
            first_done(first_fn())
            self.assertEqual(ask.call_count, 1)

            # A normal automatic refresh does not repeat the network check.
            page._check_updates_async()
            self.assertEqual(len(page.thread_calls), 1)

            # An explicit top-bar refresh forces another check + popup.
            page._check_updates_async(force=True)
            self.assertEqual(len(page.thread_calls), 2)
            self.assertTrue(page._update_checking)
            # An overlapping forced check is ignored.
            page._check_updates_async(force=True)
            self.assertEqual(len(page.thread_calls), 2)
            second_fn, second_done, _ = page.thread_calls[1]
            second_done(second_fn())
            self.assertEqual(ask.call_count, 2)

    def test_check_error_and_empty_update_keep_ui_quiet(self) -> None:
        error_page = _FakePage(check_error=RuntimeError("network down"))
        error_page.run_after = False
        error_page._check_updates_async()
        fn, _done, error = error_page.thread_calls[0]
        with self.assertRaises(RuntimeError):
            fn()
        error(RuntimeError("network down"))
        self.assertFalse(error_page._update_checking)
        self.assertFalse(error_page.window.button_shown)
        # Automatic failures schedule a retry with backoff.
        self.assertEqual(error_page._update_retries, 1)
        self.assertEqual(len(error_page.scheduled_after), 1)
        self.assertGreaterEqual(error_page.scheduled_after[0][0], 3000)

        manual_page = _FakePage(check_result={"error": "offline"})
        manual_page._check_updates_async(force=True, manual=True)
        manual_page._updates_checked({"error": "offline"})
        self.assertEqual(manual_page._update_retries, 0)
        self.assertIn("更新失败", manual_page.status_text)
        self.assertIn("offline", manual_page.status_text)

        empty_page = _FakePage(check_result={"update": None})
        with mock.patch.object(launch_page, "ask_confirm") as ask:
            empty_page._updates_checked({"update": None})
            empty_page._updates_checked({"error": "offline"})
        ask.assert_not_called()
        self.assertFalse(empty_page.window.button_shown)

    def test_confirm_while_busy_defers_until_busy_clears(self) -> None:
        page = _FakePage()
        page._busy = True
        self.assertFalse(page._start_update())
        self.assertTrue(page._pending_update)
        self.assertFalse(page._updating)
        self.assertEqual(len(page.thread_calls), 0)
        self.assertIn("完成后将自动开始更新", page.status_text)

        # While still busy the pending update stays queued.
        page._resume_pending_update()
        self.assertTrue(page._pending_update)
        self.assertEqual(len(page.thread_calls), 0)

        page._busy = False
        page._resume_pending_update()
        self.assertFalse(page._pending_update)
        self.assertTrue(page._updating)
        self.assertEqual(len(page.thread_calls), 1)

    def test_update_failed_keeps_dot_for_retry(self) -> None:
        page = _FakePage()
        page._updating = True
        page.window.show_update_button("更新 26.1224.0", page._on_update_click)
        page._update_failed(RuntimeError("boom"))
        self.assertFalse(page._updating)
        self.assertEqual(page.window.update_button.text, "重试更新")
        self.assertTrue(page.window.update_button.has_dot)
        self.assertIn("更新失败", page.status_text)

    def test_version_helpers_accept_strings_and_dicts(self) -> None:
        self.assertEqual(_update_version_text({"version": "1.2.3"}), "1.2.3")
        self.assertEqual(_update_version_text({"name": "v2"}), "v2")
        self.assertEqual(_update_version_text("v3"), "v3")
        self.assertEqual(_update_version_text(None), "")
        self.assertEqual(_version_text({"id": "runtime 1.0"}), "runtime 1.0")
        self.assertEqual(_version_text(123), "123")

    def test_flat_button_set_dot_redraws_only_on_change(self) -> None:
        button = widgets.FlatButton.__new__(widgets.FlatButton)
        button._dot = False
        draws = []
        button._draw = lambda: draws.append(True)
        widgets.FlatButton.set_dot(button, True)
        self.assertTrue(button.has_dot)
        self.assertEqual(draws, [True])
        widgets.FlatButton.set_dot(button, True)
        self.assertEqual(draws, [True])
        widgets.FlatButton.set_dot(button, False)
        self.assertFalse(button.has_dot)
        self.assertEqual(draws, [True, True])


if __name__ == "__main__":
    unittest.main()
