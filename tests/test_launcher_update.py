from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from wuwa_dx12_launcher.core import launcher_update, remote_http
from wuwa_dx12_launcher.core.errors import AppError
from wuwa_dx12_launcher.core.launcher_update import (
    LauncherUpdateInfo,
    check_for_update,
    cleanup_old_executable,
    download_patch,
    extract_patch_exe,
    install_patch,
    is_newer_version,
    parse_version,
    replace_executable,
)
from wuwa_dx12_launcher.gui import launch_page as launch_page_module
from wuwa_dx12_launcher.gui.launch_page import LaunchPage


class _FakeDownloadResponse:
    def __init__(self, payload: bytes, status=200):
        self.status_code = status
        self.headers = {"Content-Length": str(len(payload))}
        self._payload = payload
        self.closed = False

    def iter_content(self, chunk_size=1024):
        for index in range(0, len(self._payload), chunk_size):
            yield self._payload[index : index + chunk_size]

    def close(self):
        self.closed = True


def _make_patch_zip(path: Path, exe_name: str, exe_bytes: bytes) -> str:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(exe_name, exe_bytes)
    return hashlib.sha256(path.read_bytes()).hexdigest()


class VersionTests(unittest.TestCase):
    def test_parse_and_compare_versions(self):
        self.assertEqual(parse_version("v0.6.17"), (0, 6, 17))
        self.assertEqual(parse_version("0.6.17-beta"), (0, 6, 17))
        self.assertTrue(is_newer_version("0.6.17", "0.6.16"))
        self.assertTrue(is_newer_version("0.7.0", "0.6.99"))
        self.assertFalse(is_newer_version("0.6.17", "0.6.17"))
        self.assertFalse(is_newer_version("0.6.16", "0.6.17"))


class ManifestTests(unittest.TestCase):
    def test_check_for_update_resolves_variant_url(self):
        manifest = {
            "version": "0.6.17",
            "notes": "fix",
            "variants": {
                "WuWaLauncher-Standard.exe": {
                    "url": "files/WuWaLauncher-Standard-0.6.17-patch.zip",
                    "sha256": "AA",
                    "size": 12,
                    "exe_sha256": "BB",
                }
            },
        }
        with mock.patch.object(
            launcher_update,
            "fetch_latest_manifest",
            return_value=manifest,
        ):
            info = check_for_update(
                "https://example.test/wuwa/",
                "0.6.16",
                "WuWaLauncher-Standard.exe",
            )
        self.assertIsNotNone(info)
        self.assertEqual(info.version, "0.6.17")
        self.assertEqual(info.notes, "fix")
        self.assertEqual(
            info.url,
            "https://example.test/wuwa/files/WuWaLauncher-Standard-0.6.17-patch.zip",
        )
        self.assertEqual(info.sha256, "aa")
        self.assertEqual(info.exe_sha256, "bb")
        self.assertEqual(info.size, 12)

    def test_check_for_update_skips_same_older_and_missing_variant(self):
        manifest = {
            "version": "0.6.16",
            "variants": {"WuWaLauncher-Standard.exe": {"url": "x.zip"}},
        }
        with mock.patch.object(
            launcher_update, "fetch_latest_manifest", return_value=manifest
        ):
            self.assertIsNone(
                check_for_update(
                    "https://example.test/wuwa/",
                    "0.6.16",
                    "WuWaLauncher-Standard.exe",
                )
            )
        manifest["version"] = "0.6.17"
        with mock.patch.object(
            launcher_update, "fetch_latest_manifest", return_value=manifest
        ):
            self.assertIsNone(
                check_for_update(
                    "https://example.test/wuwa/",
                    "0.6.16",
                    "WuWaLauncher.exe",
                )
            )

    def test_fetch_manifest_error_is_wrapped(self):
        with mock.patch.object(
            remote_http,
            "request",
            side_effect=OSError("connection refused"),
        ):
            with self.assertRaises(launcher_update.UpdateCheckError):
                launcher_update.fetch_latest_manifest(
                    "https://example.test/wuwa/"
                )


class PatchDownloadTests(unittest.TestCase):
    def _info(self, payload: bytes, sha: str | None = None) -> LauncherUpdateInfo:
        return LauncherUpdateInfo(
            version="0.6.17",
            notes="",
            url="https://example.test/wuwa/files/patch.zip",
            sha256=sha if sha is not None else hashlib.sha256(payload).hexdigest(),
            size=len(payload),
            exe_sha256="",
            exe_name="WuWaLauncher-Standard.exe",
        )

    def test_download_verifies_sha_and_reports_progress(self):
        with tempfile.TemporaryDirectory() as tmp:
            payload = b"PK\x03\x04" + b"z" * 100
            info = self._info(payload)
            chunks: list[tuple[int, int, str]] = []
            with mock.patch.object(
                remote_http,
                "request",
                return_value=_FakeDownloadResponse(payload),
            ):
                dest = download_patch(
                    info,
                    Path(tmp) / "patch.zip",
                    progress=lambda c, t, m: chunks.append((c, t, m)),
                )
            self.assertEqual(dest.read_bytes(), payload)
            self.assertTrue(chunks)
            self.assertEqual(chunks[-1][0], len(payload))

    def test_retry_after_disconnect_handles_range_and_full_response(self):
        for ranged in (True, False):
            with self.subTest(ranged=ranged), tempfile.TemporaryDirectory() as tmp:
                def broken(_size):
                    yield b"abc"
                    raise ConnectionError("interrupted")
                first = _FakeDownloadResponse(b"abcdef")
                first.iter_content = broken
                retry = _FakeDownloadResponse(b"def" if ranged else b"abcdef", 206 if ranged else 200)
                if ranged:
                    retry.headers["Content-Range"] = "bytes 3-5/6"
                with mock.patch.object(remote_http, "request", side_effect=[first, retry]) as get:
                    result = download_patch(self._info(b"abcdef"), Path(tmp) / "update.zip")
                self.assertEqual(result.read_bytes(), b"abcdef")
                self.assertEqual(get.call_args.kwargs["headers"]["Range"], "bytes=3-")
                self.assertTrue(first.closed and retry.closed)

    def test_download_sha_mismatch_raises_and_cleans_part(self):
        with tempfile.TemporaryDirectory() as tmp:
            payload = b"bad payload"
            info = self._info(payload, sha="0" * 64)
            with mock.patch.object(
                remote_http,
                "request",
                return_value=_FakeDownloadResponse(payload),
            ):
                with self.assertRaises(AppError) as ctx:
                    download_patch(info, Path(tmp) / "patch.zip")
            self.assertEqual(ctx.exception.code, "E009")
            self.assertEqual(list(Path(tmp).glob("*")), [])

    def test_extract_rejects_traversal_and_missing_exe(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            bad = base / "bad.zip"
            with zipfile.ZipFile(bad, "w") as zf:
                zf.writestr("../evil.exe", b"MZ")
            with self.assertRaises(AppError):
                extract_patch_exe(bad, "WuWaLauncher-Standard.exe", base / "out")
            missing = base / "missing.zip"
            with zipfile.ZipFile(missing, "w") as zf:
                zf.writestr("other.exe", b"MZ")
            with self.assertRaises(AppError):
                extract_patch_exe(
                    missing, "WuWaLauncher-Standard.exe", base / "out"
                )

    def test_install_patch_downloads_extracts_and_replaces(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            target = base / "WuWaLauncher-Standard.exe"
            target.write_bytes(b"OLD-EXE")
            new_bytes = b"NEW-EXE-CONTENT"
            zip_path = base / "source.zip"
            zip_sha = _make_patch_zip(
                zip_path, "WuWaLauncher-Standard.exe", new_bytes
            )
            payload = zip_path.read_bytes()
            info = LauncherUpdateInfo(
                version="0.6.17",
                notes="fix",
                url="https://example.test/wuwa/files/patch.zip",
                sha256=zip_sha,
                size=len(payload),
                exe_sha256=hashlib.sha256(new_bytes).hexdigest(),
                exe_name="WuWaLauncher-Standard.exe",
            )
            with mock.patch.object(
                remote_http,
                "request",
                return_value=_FakeDownloadResponse(payload),
            ):
                result = install_patch(info, target_exe=target)
            self.assertEqual(result["version"], "0.6.17")
            self.assertTrue(result["deferred"])
            # The running exe is locked on Windows, so it is left alone until
            # the helper script swaps it after the process exits.
            self.assertEqual(target.read_bytes(), b"OLD-EXE")
            pending = Path(result["pending"])
            self.assertEqual(pending.read_bytes(), new_bytes)
            script = Path(result["swap_script"])
            self.assertTrue(script.is_file())
            script_text = script.read_text(encoding="ascii")
            self.assertIn('move /y "%TARGET%" "%OLD%"', script_text)
            self.assertIn('start "" "%TARGET%" --gui', script_text)
            self.assertEqual(
                Path(result["backup"]).name,
                "WuWaLauncher-Standard.exe.old",
            )
            # cleanup removes stale swap artifacts on the next launch
            cleanup_old_executable(target)
            self.assertFalse(pending.exists())
            self.assertFalse(script.exists())

    def test_replace_verifies_expected_sha_and_keeps_target_on_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            target = base / "WuWaLauncher-Standard.exe"
            target.write_bytes(b"OLD")
            staged = base / "staged.exe"
            staged.write_bytes(b"NEW")
            with self.assertRaises(AppError):
                replace_executable(target, staged, expected_sha256="0" * 64)
            self.assertEqual(target.read_bytes(), b"OLD")
            backup = replace_executable(
                target,
                staged,
                expected_sha256=hashlib.sha256(b"NEW").hexdigest(),
            )
            self.assertEqual(target.read_bytes(), b"NEW")
            self.assertEqual(backup.read_bytes(), b"OLD")
            # cleanup removes the .old backup
            cleanup_old_executable(target)
            self.assertFalse(backup.exists())


class _FakeProgress:
    def __init__(self):
        self.visible = False
        self.mode = "indeterminate"
        self.value = 0.0

    def configure(self, cnf=None, **kwargs):
        if cnf:
            kwargs.update(cnf)
        if "mode" in kwargs:
            self.mode = str(kwargs["mode"])

    config = configure

    def set(self, value):
        self.value = float(value)

    def start(self):
        self.visible = True

    def stop(self):
        pass

    def grid(self):
        self.visible = True

    def grid_remove(self):
        self.visible = False


class _FakePage:
    _report_launch_failure = LaunchPage._report_launch_failure
    _check_launcher_update_async = LaunchPage._check_launcher_update_async
    _launcher_update_checked = LaunchPage._launcher_update_checked
    _launcher_update_check_failed = LaunchPage._launcher_update_check_failed
    _schedule_launcher_update_prompt = LaunchPage._schedule_launcher_update_prompt
    _prompt_launcher_update = LaunchPage._prompt_launcher_update
    _start_launcher_update = LaunchPage._start_launcher_update
    _launcher_update_done = LaunchPage._launcher_update_done
    _launcher_update_failed = LaunchPage._launcher_update_failed
    _apply_install_progress = LaunchPage._apply_install_progress

    def __init__(self):
        self._launcher_update_checking = False
        self._launcher_update_check_manual = False
        self._launcher_update_checked_once = False
        self._launcher_update_info = None
        self._launcher_updating = False
        self._launcher_update_prompted_for = ""
        self._launcher_update_prompt_job = None
        self._busy = False
        self._updating = False
        self.status_text = ""
        self.banner_text = ""
        self.run_after = True
        self.after_calls = []
        self.thread_calls = []
        self.progress = _FakeProgress()
        self.primary = SimpleNamespace(
            configure=lambda **kwargs: setattr(self, "primary_cfg", kwargs)
        )
        self.mode_var = SimpleNamespace(get=lambda: "overtone")
        self.window = SimpleNamespace(
            _revealed=True,
            _modal_depth=0,
            _modal_canvas=SimpleNamespace(active=False),
            _close=mock.Mock(),
        )
        self.app = SimpleNamespace(
            config=SimpleNamespace(
                launcher_update_enabled=True,
                remote_base_url="https://example.test/wuwa/",
                failure_report_enabled=True,
            ),
            paths=SimpleNamespace(logs=Path("X:/logs")),
            app_mutex=mock.Mock(),
            save_config=mock.Mock(),
        )

    def _alive(self):
        return True

    def _set_status(self, text):
        self.status_text = text

    def _set_banner(self, text, tone="info"):
        self.banner_text = text

    def _set_busy(self, busy, text=None):
        self._busy = busy
        if text is not None:
            self.status_text = text

    def _post(self, callback):
        callback()

    def _start_text(self, mode):
        return "开始"

    def _on_start(self):
        pass

    def after(self, delay, callback):
        self.after_calls.append((delay, callback))
        if self.run_after:
            return callback()
        return len(self.after_calls)

    def after_cancel(self, _job):
        pass

    def _thread(self, fn, done, error):
        self.thread_calls.append((fn, done, error))


class LauncherUpdateUiTests(unittest.TestCase):
    def _info(self, version="0.6.17"):
        return LauncherUpdateInfo(
            version=version,
            notes="修复若干问题",
            url="https://example.test/wuwa/files/patch.zip",
            sha256="a" * 64,
            size=100,
            exe_sha256="b" * 64,
            exe_name="WuWaLauncher-Standard.exe",
        )

    def test_check_runs_in_background_and_prompts_on_new_version(self):
        page = _FakePage()
        page.run_after = False
        with mock.patch.object(
            launcher_update,
            "launcher_executable_path",
            return_value=Path("X:/WuWaLauncher-Standard.exe"),
        ), mock.patch.object(
            launcher_update,
            "check_for_update",
            return_value=self._info(),
        ) as check:
            page._check_launcher_update_async()
            self.assertTrue(page._launcher_update_checking)
            self.assertEqual(len(page.thread_calls), 1)
            fn, done, _error = page.thread_calls[0]
            result = fn()
        self.assertEqual(check.call_args.args[1], launch_page_module.__version__)
        self.assertEqual(check.call_args.args[2], "WuWaLauncher-Standard.exe")
        done(result)
        self.assertFalse(page._launcher_update_checking)
        self.assertIsNotNone(page._launcher_update_info)
        self.assertEqual(len(page.after_calls), 1)

    def test_auto_check_runs_once_but_manual_check_repeats(self):
        page = _FakePage()
        page.run_after = False
        with mock.patch.object(
            launcher_update,
            "launcher_executable_path",
            return_value=Path("X:/WuWaLauncher-Standard.exe"),
        ), mock.patch.object(
            launcher_update, "check_for_update", return_value=None
        ) as check:
            page._check_launcher_update_async()
            page._launcher_update_checking = False
            page._check_launcher_update_async()
            self.assertEqual(len(page.thread_calls), 1)
            page._check_launcher_update_async(force=True, manual=True)
            self.assertEqual(len(page.thread_calls), 2)
            self.assertEqual(check.call_count, 0)

    def test_prompt_confirm_starts_download_and_success_restarts(self):
        page = _FakePage()
        page._launcher_update_info = self._info()
        with mock.patch.object(
            launch_page_module, "ask_confirm", return_value=True
        ) as ask, mock.patch.object(
            page, "_start_launcher_update", return_value=True
        ) as start:
            page._prompt_launcher_update()
        ask.assert_called_once()
        args = ask.call_args.args
        self.assertIn("0.6.17", args[1])
        self.assertIn("修复若干问题", args[2])
        self.assertEqual(ask.call_args.kwargs["confirm_text"], "立即更新")
        start.assert_called_once()

        # Starting shows busy/progress and launches a background install.
        page._launcher_update_prompted_for = "0.6.17"
        with mock.patch.object(
            page, "_set_busy", wraps=page._set_busy
        ) as set_busy:
            self.assertTrue(page._start_launcher_update())
        self.assertTrue(page._launcher_updating)
        self.assertEqual(len(page.thread_calls), 1)
        self.assertIn("0.6.17", page.status_text)

        mutex = page.app.app_mutex
        with mock.patch.object(
            launcher_update,
            "schedule_swap_script",
            return_value=1234,
        ) as schedule:
            page._launcher_update_done(
                {
                    "version": "0.6.17",
                    "exe": "C:/WuWaLauncher-Standard.exe",
                    "pending": "C:/WuWaLauncher-Standard.exe.new",
                    "swap_script": "C:/WuWaLauncher-Standard.exe.cmd",
                    "backup": "C:/WuWaLauncher-Standard.exe.old",
                    "deferred": True,
                }
            )
        mutex.close.assert_called_once()
        schedule.assert_called_once_with("C:/WuWaLauncher-Standard.exe.cmd")
        page.app.save_config.assert_called_once()
        self.assertIn("0.6.17", page.status_text)
        self.assertEqual(len(page.after_calls), 1)
        page.window._close.assert_called_once()

    def test_prompt_defers_while_busy_or_modal_and_cancel_keeps_info(self):
        page = _FakePage()
        page.run_after = False
        page._launcher_update_info = self._info()
        page._busy = True
        page._prompt_launcher_update()
        self.assertEqual(len(page.after_calls), 1)
        self.assertEqual(page._launcher_update_prompted_for, "")

        page._busy = False
        page.window._modal_depth = 1
        page._prompt_launcher_update()
        self.assertEqual(len(page.after_calls), 2)
        self.assertEqual(page._launcher_update_prompted_for, "")

        page.window._modal_depth = 0
        with mock.patch.object(
            launch_page_module, "ask_confirm", return_value=False
        ):
            page._prompt_launcher_update()
        self.assertEqual(page._launcher_update_prompted_for, "0.6.17")
        self.assertIn("0.6.17", page.status_text)
        self.assertFalse(page._launcher_updating)

    def test_failed_update_restores_idle_state(self):
        page = _FakePage()
        page._launcher_updating = True
        page._launcher_update_info = self._info()
        page._launcher_update_failed(AppError("E009", "下载失败"))
        self.assertFalse(page._launcher_updating)
        self.assertIn("启动器更新失败", page.status_text)
        self.assertEqual(page._launcher_update_prompted_for, "")
        self.assertFalse(page._busy)


if __name__ == "__main__":
    unittest.main()
