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


class _FakeVar:
    def __init__(self, value: str = "dx11") -> None:
        self.value = value

    def get(self) -> str:
        return self.value

    def set(self, value: str) -> None:
        self.value = str(value)


class _FakeStack:
    def __init__(self, mods_page) -> None:
        self._mods_page = mods_page

    def get(self, key: str):
        return self._mods_page if key == "mods" else None


class _FakeWindow:
    _revealed = True

    def __init__(self) -> None:
        self.update_button = _FakeButton()
        self.button_shown = False
        self.show_calls: list[tuple[str, object]] = []
        self.mods_busy = False
        self.stack = _FakeStack(SimpleNamespace(_busy=False))

    def show_update_button(self, label: str, command) -> None:
        self.update_button.configure(text=label, command=command, state="normal")
        self.update_button.set_dot(True)
        self.button_shown = True
        self.show_calls.append((label, command))

    def hide_update_button(self) -> None:
        self.update_button.set_dot(False)
        self.button_shown = False


class _FakeProgress:
    def __init__(self) -> None:
        self.visible = False
        self.mode = "indeterminate"
        self.value = 0.0
        self.started = 0
        self.stopped = 0

    def configure(self, cnf=None, **kwargs) -> None:
        if cnf:
            kwargs.update(cnf)
        if "mode" in kwargs:
            self.mode = str(kwargs["mode"])

    config = configure

    def set(self, value) -> None:
        self.value = float(value)

    def start(self) -> None:
        self.visible = True
        self.started += 1

    def stop(self) -> None:
        self.stopped += 1

    def grid(self) -> None:
        self.visible = True

    def grid_remove(self) -> None:
        self.visible = False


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
    _refresh_version_chip = LaunchPage._refresh_version_chip
    _current_status_text = LaunchPage._current_status_text
    _update_activity_text = LaunchPage._update_activity_text
    _show_update_activity = LaunchPage._show_update_activity
    _hide_update_activity = LaunchPage._hide_update_activity
    _mods_page_busy = LaunchPage._mods_page_busy
    _deferred_auto_update_check = LaunchPage._deferred_auto_update_check
    _update_retry_available = LaunchPage._update_retry_available
    _announce_update_retry = LaunchPage._announce_update_retry
    _update_retry_status_for_mode = LaunchPage._update_retry_status_for_mode
    _retry_update_check = LaunchPage._retry_update_check
    _handle_update_failure = LaunchPage._handle_update_failure
    _animate_progress = LaunchPage._animate_progress
    _update_spinner_visible = LaunchPage._update_spinner_visible
    _schedule_update_spin_animate = LaunchPage._schedule_update_spin_animate
    _animate_update_spin = LaunchPage._animate_update_spin
    _trigger_overtone_update_check = LaunchPage._trigger_overtone_update_check
    _show_update_latest_note = LaunchPage._show_update_latest_note
    _clear_update_latest_note = LaunchPage._clear_update_latest_note
    _apply_install_progress = LaunchPage._apply_install_progress

    def __init__(self, check_result=None, check_error=None) -> None:
        self._update_checked = False
        self._update_checking = False
        self._update_check_manual = False
        self._update_retries = 0
        self._update_retry_job = None
        self._update_info = None
        self._updating = False
        self._pending_update = False
        self._update_check_failed = False
        self._update_failure_reason = ""
        self._update_session_latest = False
        self._update_defer_job = None
        self._update_spin_angle = 0
        self._update_spin_job = None
        self._update_latest_note = ""
        self._update_note_job = None
        self._busy = False
        self.status_text = ""
        self.progress = _FakeProgress()
        self.mode_var = _FakeVar("dx11")
        self.redraws = 0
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

    def _request_redraw(self) -> None:
        self.redraws += 1

    def _redraw(self) -> None:
        self.redraws += 1

    def _post(self, callback) -> None:
        callback()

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
        # Update detection is silent: no status text and no progress bar.
        self.assertEqual(page.status_text, "")
        self.assertFalse(page.progress.visible)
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
        self.assertTrue(page.progress.visible)
        self.assertEqual(page.progress.mode, "indeterminate")

        page._update_done({"ok": True})
        self.assertFalse(page._updating)
        self.assertFalse(page.progress.visible)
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
        # Automatic failure is silent and does not schedule automatic retries.
        self.assertTrue(error_page._update_check_failed)
        self.assertEqual(error_page.status_text, "")
        self.assertEqual(error_page.scheduled_after, [])
        self.assertFalse(error_page._update_retry_available())

        manual_page = _FakePage(check_result={"error": "offline"})
        manual_page._check_updates_async(force=True, manual=True)
        manual_page._updates_checked({"error": "offline"})
        self.assertIn("更新失败", manual_page.status_text)
        self.assertIn("offline", manual_page.status_text)
        self.assertTrue(manual_page._update_check_failed)

        empty_page = _FakePage(check_result={"update": None})
        with mock.patch.object(launch_page, "ask_confirm") as ask:
            empty_page._updates_checked({"update": None})
            self.assertEqual(empty_page.status_text, "")
            empty_page._updates_checked({"error": "offline"})
        ask.assert_not_called()
        self.assertFalse(empty_page.window.button_shown)
        self.assertEqual(empty_page.status_text, "")

    def test_auto_failure_shows_retry_only_when_overtone_mode_selected(self) -> None:
        page = _FakePage(check_error=RuntimeError("network down"))
        page.run_after = False
        page._check_updates_async()
        _fn, _done, error = page.thread_calls[0]
        error(RuntimeError("network down"))
        self.assertTrue(page._update_check_failed)
        self.assertEqual(page.status_text, "")
        self.assertFalse(page._update_retry_available())

        # Selecting the second launch mode (DX12 Overtone) surfaces retry.
        page.mode_var.set("overtone")
        self.assertTrue(page._update_retry_available())
        page._update_retry_status_for_mode("overtone")
        self.assertIn("重试检查更新", page.status_text)

        # Clicking retry runs a manual check with no progress overlay.
        before = len(page.thread_calls)
        page._retry_update_check()
        self.assertTrue(page._update_checking)
        self.assertTrue(page._update_check_manual)
        self.assertFalse(page.progress.visible)
        self.assertEqual(len(page.thread_calls), before + 1)
        _fn, done, _err = page.thread_calls[-1]
        done({"timbre": "26.1224.0", "update": None})
        self.assertFalse(page._update_check_failed)
        self.assertIn("已是最新版本 26.1224.0", page.status_text)
        self.assertFalse(page._update_retry_available())

    def test_auto_failure_while_overtone_mode_selected_announces_retry(self) -> None:
        page = _FakePage(check_result={"error": "offline"})
        page.mode_var.set("overtone")
        page._updates_checked({"error": "offline"})
        self.assertTrue(page._update_check_failed)
        self.assertTrue(page._update_retry_available())
        self.assertIn("重试检查更新", page.status_text)

    def test_auto_check_defers_while_mods_page_is_busy(self) -> None:
        page = _FakePage(check_result={"timbre": "26.1224.0", "update": None})
        page.run_after = False
        page.window.stack._mods_page._busy = True
        page._check_updates_async()
        self.assertFalse(page._update_checking)
        self.assertEqual(page.thread_calls, [])
        self.assertEqual(len(page.scheduled_after), 1)
        delay, callback = page.scheduled_after[0]
        self.assertGreaterEqual(delay, 500)
        page.window.stack._mods_page._busy = False
        callback()
        self.assertTrue(page._update_checking)
        self.assertEqual(page.status_text, "")
        self.assertFalse(page.progress.visible)

    def test_manual_check_is_silent_until_failure_result(self) -> None:
        page = _FakePage()
        page._check_updates_async(force=True, manual=True)
        self.assertEqual(page.status_text, "")
        self.assertFalse(page.progress.visible)
        page._updates_check_failed(RuntimeError("network down"))
        self.assertFalse(page._update_checking)
        self.assertFalse(page.progress.visible)
        self.assertIn("检查 Overtone / Timbre 更新失败", page.status_text)
        self.assertIn("network down", page.status_text)

    def test_retry_still_failing_keeps_retry_button_available(self) -> None:
        page = _FakePage(check_result={"error": "offline"})
        page.mode_var.set("overtone")
        page._check_updates_async(force=True, manual=True)
        page._updates_checked({"error": "offline"})
        self.assertTrue(page._update_check_failed)
        self.assertTrue(page._update_retry_available())
        self.assertIn("更新失败", page.status_text)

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

    def test_overtone_update_spinner_animates_only_while_checking(self) -> None:
        page = _FakePage(check_result={"timbre": "26.1224.0", "update": None})
        page.mode_var.set("overtone")
        page._update_checking = True
        self.assertTrue(page._update_spinner_visible())
        redraws = page.redraws
        LaunchPage._animate_update_spin(page)
        self.assertEqual(page._update_spin_angle, 30)
        self.assertGreater(page.redraws, redraws)

        page.mode_var.set("dx11")
        self.assertFalse(page._update_spinner_visible())
        angle = page._update_spin_angle
        LaunchPage._animate_update_spin(page)
        self.assertEqual(page._update_spin_angle, angle)

        page.mode_var.set("overtone")
        page._update_checking = False
        self.assertFalse(page._update_spinner_visible())

    def test_switching_to_overtone_triggers_check_with_spinner(self) -> None:
        page = _FakePage(check_result={"timbre": "26.1224.0", "update": None})
        page.mode_var.set("overtone")
        page._trigger_overtone_update_check()
        self.assertTrue(page._update_checking)
        self.assertTrue(page._update_spinner_visible())
        self.assertEqual(len(page.thread_calls), 1)
        self.assertEqual(page.status_text, "")
        page.run_after = False
        fn, done, _err = page.thread_calls[0]
        done(fn())
        self.assertFalse(page._update_checking)
        self.assertFalse(page._update_spinner_visible())
        self.assertIn("Overtone / Timbre 已是最新版本 26.1224.0", page.status_text)
        self.assertEqual(page._update_latest_note, "已是最新版本")
        page._clear_update_latest_note()
        self.assertEqual(page._update_latest_note, "")

        # Already verified latest in this session: selecting Overtone again
        # shows only the note, no new check/spinner.
        before = len(page.thread_calls)
        page.run_after = False
        page._trigger_overtone_update_check()
        self.assertEqual(len(page.thread_calls), before)
        self.assertFalse(page._update_checking)
        self.assertFalse(page._update_spinner_visible())
        self.assertEqual(page._update_latest_note, "已是最新版本")

    def test_install_progress_updates_determinate_bar_and_status(self) -> None:
        page = _FakePage()
        page._apply_install_progress(
            50, 200, "正在下载 Overtone 运行时 (1/4) dxgi 50 / 200 MB"
        )
        self.assertEqual(page.progress.mode, "determinate")
        self.assertAlmostEqual(page.progress.value, 0.25)
        self.assertTrue(page.progress.visible)
        self.assertIn("正在下载 Overtone 运行时", page.status_text)
        page._apply_install_progress(200, 200, "正在安装更新并重启后台 ...")
        self.assertAlmostEqual(page.progress.value, 1.0)
        self.assertIn("正在安装更新", page.status_text)

    def test_start_update_forwards_progress_callback_to_installer(self) -> None:
        page = _FakePage()
        received = []

        def installer(on_progress=None):
            received.append(on_progress)
            if on_progress is not None:
                on_progress(25, 100, "正在下载 Timbre 更新 25 / 100 MB")
            return {"ok": True}

        page.app.dual_mode.install_overtone_update = installer
        page.run_after = False
        self.assertTrue(page._start_update())
        fn, done, _error = page.thread_calls[0]
        result = fn()
        self.assertEqual(len(received), 1)
        self.assertEqual(page.progress.mode, "determinate")
        self.assertAlmostEqual(page.progress.value, 0.25)
        self.assertIn("正在下载 Timbre 更新", page.status_text)
        done(result)
        self.assertFalse(page._updating)
        self.assertIn("更新完成", page.status_text)

    def test_indeterminate_progress_animation_advances_and_stops(self) -> None:
        page = object.__new__(_FakePage)
        page._progress_anim_job = None
        page._progress_phase = 0.0
        page._alive = lambda: True
        page.progress = _FakeProgress()
        redraws = []
        page._redraw = lambda: redraws.append(True)
        scheduled = []
        page.after = lambda delay, cb: scheduled.append((delay, cb)) or 7

        page.progress.visible = True
        page.progress.mode = "indeterminate"
        LaunchPage._schedule_progress_animate(page)
        self.assertEqual(len(scheduled), 1)
        self.assertLessEqual(scheduled[0][0], 100)

        LaunchPage._animate_progress(page)
        self.assertAlmostEqual(page._progress_phase, 0.06)
        self.assertEqual(redraws, [True])

        page.progress.mode = "determinate"
        before = page._progress_phase
        LaunchPage._animate_progress(page)
        self.assertEqual(page._progress_phase, before)

    def test_update_prompt_lists_both_timbre_and_overtone(self) -> None:
        page = _FakePage()
        result = {
            "timbre": "26.1223.0",
            "runtime": "26.1223.0",
            "update": {
                "version": "26.1224.0",
                "timbre_latest": "26.1224.0",
                "runtime_latest": "26.1224.0",
                "timbre_newer": True,
                "runtime_newer": True,
            },
        }
        prompt = page._update_prompt(result, "26.1224.0", "更新 26.1224.0")
        self.assertIn("Timbre：26.1223.0 → 26.1224.0", prompt)
        self.assertIn("Overtone 运行时：26.1223.0 → 26.1224.0", prompt)
        self.assertIn("同时更新 Timbre 与 Overtone 运行时", prompt)

        runtime_only = {
            "timbre": "26.1224.0",
            "runtime": "26.1223.0",
            "update": {
                "version": "26.1224.0",
                "timbre_latest": "26.1224.0",
                "runtime_latest": "26.1224.0",
                "timbre_newer": False,
                "runtime_newer": True,
            },
        }
        prompt2 = page._update_prompt(runtime_only, "26.1224.0", "更新 26.1224.0")
        self.assertIn("Timbre：26.1224.0（已是最新）", prompt2)
        self.assertIn("将更新 Overtone 运行时", prompt2)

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
