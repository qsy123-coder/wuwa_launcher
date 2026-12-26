from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from wuwa_dx12_launcher.core import timbre_update, timbre_window
from wuwa_dx12_launcher.core.overtone_mode import OvertoneLauncher


class VersionTests(unittest.TestCase):
    def test_version_tuple_and_is_newer(self) -> None:
        self.assertEqual(timbre_update.version_tuple("26.1224.0.0"), (26, 1224))
        self.assertEqual(timbre_update.version_tuple(""), ())
        self.assertTrue(timbre_update.is_newer("26.1224.0.0", "26.1223.0.0"))
        self.assertFalse(timbre_update.is_newer("26.1223.0.0", "26.1223.0.0"))
        self.assertFalse(timbre_update.is_newer("26.1222.9.0", "26.1223.0.0"))
        self.assertFalse(timbre_update.is_newer("", "26.1223.0.0"))
        self.assertTrue(timbre_update.is_newer("26.1224.0.0", ""))

    def test_read_file_version_missing_file_is_empty(self) -> None:
        self.assertEqual(
            timbre_update.read_file_version(Path("Z:/does/not/exist/timbre.exe")),
            "",
        )

    def test_display_version_trims_trailing_zero_parts(self) -> None:
        with mock.patch.object(
            timbre_update, "read_file_version", return_value="26.1224.0.0"
        ):
            self.assertEqual(
                timbre_update.display_version("timbre.exe"), "26.1224.0"
            )
        with mock.patch.object(timbre_update, "read_file_version", return_value=""):
            self.assertEqual(timbre_update.display_version("timbre.exe"), "")

    def test_launcher_timbre_version_reads_resolved_executable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            (directory / "timbre.exe").write_bytes(b"MZ")
            launcher = object.__new__(OvertoneLauncher)
            launcher._resolve_timbre_dir = lambda: directory
            with mock.patch.object(
                timbre_update, "display_version", return_value="26.1224.0"
            ):
                self.assertEqual(launcher.timbre_version(), "26.1224.0")


class WaitForInstalledTimbreTests(unittest.TestCase):
    def test_target_in_place_update_is_detected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "timbre.exe"
            target.write_bytes(b"old")
            with mock.patch.object(
                timbre_update,
                "read_file_version",
                side_effect=lambda path: (
                    "26.1224.0.0"
                    if Path(path) == target
                    else "26.1223.0.0"
                ),
            ), mock.patch.object(
                timbre_update, "timbre_processes", return_value=[]
            ), mock.patch.object(
                timbre_update, "install_dirs_from_registry", return_value=[]
            ):
                found = timbre_update.wait_for_installed_timbre(
                    target,
                    "26.1223.0.0",
                    set(),
                    timeout=1.0,
                    poll_interval=0.05,
                )
            self.assertEqual(found, target)

    def test_new_process_is_the_completion_signal(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            target = base / "payload" / "timbre.exe"
            target.parent.mkdir()
            target.write_bytes(b"old")
            installed = base / "installed" / "timbre.exe"
            installed.parent.mkdir()
            installed.write_bytes(b"new")

            calls = {"n": 0}

            def processes():
                calls["n"] += 1
                if calls["n"] < 3:
                    return []
                return [(555, str(installed))]

            def version(path):
                p = Path(path)
                if p == target:
                    return "26.1223.0.0"
                if p == installed:
                    return "26.1224.0.0"
                return ""

            with mock.patch.object(
                timbre_update, "read_file_version", side_effect=version
            ), mock.patch.object(
                timbre_update, "timbre_processes", side_effect=processes
            ), mock.patch.object(
                timbre_update, "install_dirs_from_registry", return_value=[]
            ):
                found = timbre_update.wait_for_installed_timbre(
                    target,
                    "26.1223.0.0",
                    {100},
                    timeout=2.0,
                    poll_interval=0.01,
                )
            self.assertEqual(found, installed)

    def test_pre_existing_newer_install_is_not_completion_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            target = base / "payload" / "timbre.exe"
            target.parent.mkdir()
            target.write_bytes(b"old")
            installed = base / "installed" / "timbre.exe"
            installed.parent.mkdir()
            installed.write_bytes(b"new")

            def version(path):
                p = Path(path)
                if p == target:
                    return "26.1223.0.0"
                if p == installed:
                    return "26.1224.0.0"
                return ""

            with mock.patch.object(
                timbre_update, "read_file_version", side_effect=version
            ), mock.patch.object(
                timbre_update, "timbre_processes", return_value=[]
            ), mock.patch.object(
                timbre_update,
                "install_dirs_from_registry",
                return_value=[installed.parent],
            ):
                found = timbre_update.wait_for_installed_timbre(
                    target,
                    "26.1223.0.0",
                    set(),
                    timeout=0.4,
                    poll_interval=0.05,
                )
            self.assertIsNone(found)


class _FakeClient:
    def __init__(self, timbre_exe: Path) -> None:
        self.timbre_exe = timbre_exe
        self.closed = False
        self.stood_down = False
        self.restarts = 0
        self.fail_restarts = 0
        self._proc = None

    def close(self) -> None:
        self.closed = True

    def stand_down(self) -> None:
        self.stood_down = True

    def restart(self) -> None:
        if self.restarts < self.fail_restarts:
            self.restarts += 1
            raise RuntimeError("restart failed")
        self.restarts += 1
        self._proc = type("Proc", (), {"pid": 4321})()


class _FakeService:
    def __init__(self, client: _FakeClient) -> None:
        self.client = client
        self.calls: list[str] = []

    def provision(self) -> None:
        self.calls.append("provision")

    def install_update(self):
        self.calls.append("install_update")
        return {"ok": True}


class _FakeGuard:
    def __init__(self) -> None:
        self.stopped = False

    def start(self):
        return self

    def stop(self) -> None:
        self.stopped = True


class SilentInstallUpdateTests(unittest.TestCase):
    def test_installs_hides_syncs_binary_and_restarts_hidden_backend(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            target = base / "payload" / "timbre.exe"
            target.parent.mkdir()
            target.write_bytes(b"old-timbre")
            source = base / "installed" / "timbre.exe"
            source.parent.mkdir()
            source.write_bytes(b"new-timbre")
            client = _FakeClient(target)
            service = _FakeService(client)
            guard = _FakeGuard()

            with mock.patch.object(
                timbre_window.TimbreWindowGuard,
                "all_timbre",
                return_value=guard,
            ) as start_guard, mock.patch.object(
                timbre_update, "timbre_processes", return_value=[]
            ), mock.patch.object(
                timbre_update,
                "wait_for_installed_timbre",
                return_value=source,
            ) as wait, mock.patch.object(
                timbre_update,
                "kill_timbre_processes",
                return_value=1,
            ) as kill, mock.patch.object(
                timbre_update,
                "read_file_version",
                side_effect=lambda path: (
                    "26.1224.0.0" if Path(path) == source else "26.1223.0.0"
                ),
            ), mock.patch.object(timbre_update.time, "sleep"):
                result = timbre_update.install_update_silently(service)

            self.assertEqual(result, {"ok": True})
            self.assertEqual(service.calls, ["provision", "install_update"])
            start_guard.assert_called_once()
            self.assertTrue(guard.stopped)
            wait.assert_called_once()
            self.assertTrue(client.stood_down)
            self.assertFalse(client.closed)
            self.assertEqual(target.read_bytes(), b"new-timbre")
            self.assertEqual(client.restarts, 1)
            self.assertEqual(client._proc.pid, 4321)
            self.assertTrue(kill.called)

    def test_lazy_restart_does_not_launch_a_new_timbre_window(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "timbre.exe"
            target.write_bytes(b"old")
            source = Path(tmp) / "new.exe"
            source.write_bytes(b"new")
            client = _FakeClient(target)
            service = _FakeService(client)
            guard = _FakeGuard()
            with mock.patch.object(
                timbre_window.TimbreWindowGuard,
                "all_timbre",
                return_value=guard,
            ), mock.patch.object(
                timbre_update, "timbre_processes", return_value=[]
            ), mock.patch.object(
                timbre_update,
                "wait_for_installed_timbre",
                return_value=source,
            ), mock.patch.object(
                timbre_update, "kill_timbre_processes", return_value=0
            ), mock.patch.object(
                timbre_update, "read_file_version", return_value=""
            ), mock.patch.object(timbre_update.time, "sleep"):
                timbre_update.install_update_silently(service)
            self.assertTrue(client.stood_down)
            self.assertEqual(client.restarts, 1)

    def test_auto_restart_failure_is_logged_without_losing_update(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "timbre.exe"
            target.write_bytes(b"old")
            source = Path(tmp) / "new.exe"
            source.write_bytes(b"new")
            client = _FakeClient(target)
            client.fail_restarts = 3
            service = _FakeService(client)
            guard = _FakeGuard()
            with mock.patch.object(
                timbre_window.TimbreWindowGuard,
                "all_timbre",
                return_value=guard,
            ), mock.patch.object(
                timbre_update, "timbre_processes", return_value=[]
            ), mock.patch.object(
                timbre_update,
                "wait_for_installed_timbre",
                return_value=source,
            ), mock.patch.object(
                timbre_update, "kill_timbre_processes", return_value=0
            ), mock.patch.object(
                timbre_update, "read_file_version", return_value=""
            ), mock.patch.object(timbre_update.time, "sleep"):
                result = timbre_update.install_update_silently(service)
            self.assertEqual(result, {"ok": True})
            self.assertEqual(target.read_bytes(), b"new")
            self.assertEqual(client.restarts, 3)
            self.assertTrue(guard.stopped)

    def test_missing_new_binary_still_restarts_existing_backend(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "timbre.exe"
            target.write_bytes(b"old")
            client = _FakeClient(target)
            service = _FakeService(client)
            guard = _FakeGuard()
            with mock.patch.object(
                timbre_window.TimbreWindowGuard,
                "all_timbre",
                return_value=guard,
            ), mock.patch.object(
                timbre_update, "timbre_processes", return_value=[]
            ), mock.patch.object(
                timbre_update,
                "wait_for_installed_timbre",
                return_value=None,
            ), mock.patch.object(
                timbre_update, "kill_timbre_processes", return_value=0
            ), mock.patch.object(
                timbre_update, "read_file_version", return_value=""
            ), mock.patch.object(timbre_update.time, "sleep"):
                result = timbre_update.install_update_silently(
                    service, timeout=0.1
                )
            self.assertEqual(result, {"ok": True})
            self.assertEqual(target.read_bytes(), b"old")
            self.assertTrue(client.stood_down)
            self.assertEqual(client.restarts, 1)


class NativeUpdateCheckTests(unittest.TestCase):
    def test_native_check_asks_timbre_for_a_fresh_release_check(self) -> None:
        from wuwa_dx12_launcher.core import overtone_mode

        launcher = object.__new__(OvertoneLauncher)
        launcher.config = type(
            "Config", (), {"overtone_native_backend": True}
        )()
        service = mock.Mock()
        service.client = None
        service.check_updates.return_value = {
            "timbre": "26.1223.0",
            "update": "26.1224.0",
        }
        launcher.native_service = lambda: service
        route = overtone_mode.update_network.NetworkRoute(
            route="direct", ok=True, direct_ok=True
        )
        with mock.patch.object(
            overtone_mode.update_network,
            "choose_network_route",
            return_value=route,
        ), mock.patch.object(
            overtone_mode.update_network,
            "timbre_network_env",
            return_value={"NO_PROXY": "*"},
        ):
            result = launcher.native_check_updates()
        service.provision.assert_called_once()
        service.check_updates.assert_called_once_with(asked=True)
        self.assertEqual(result["update"], "26.1224.0")

    def test_offline_route_skips_look_at_releases(self) -> None:
        from wuwa_dx12_launcher.core import overtone_mode

        launcher = object.__new__(OvertoneLauncher)
        launcher.config = type(
            "Config", (), {"overtone_native_backend": True}
        )()
        service = mock.Mock()
        launcher.native_service = lambda: service
        route = overtone_mode.update_network.NetworkRoute(
            route="offline", ok=False, direct_detail="timeout"
        )
        with mock.patch.object(
            overtone_mode.update_network,
            "choose_network_route",
            return_value=route,
        ):
            result = launcher.native_check_updates()
        service.check_updates.assert_not_called()
        service.provision.assert_not_called()
        self.assertTrue(result.get("offline"))
        self.assertIn("网络不可用", str(result.get("error")))


class GlobalWindowGuardTests(unittest.TestCase):
    def test_all_timbre_guard_has_any_timbre_flag(self) -> None:
        guard = timbre_window.TimbreWindowGuard.all_timbre(max_seconds=12.0)
        self.assertTrue(guard.any_timbre)
        self.assertEqual(guard.root_pid, 0)
        self.assertEqual(guard.max_seconds, 12.0)
        self.assertIsNotNone(guard._stop)

    def test_target_pids_any_timbre_includes_all_timbre_processes(self) -> None:
        with mock.patch.object(
            timbre_window, "_all_timbre_pids", return_value={11, 22}
        ):
            self.assertEqual(
                timbre_window.target_pids(0, any_timbre=True), {11, 22}
            )
        self.assertEqual(timbre_window.target_pids(0), set())

    def test_pid_is_timbre_rejects_bad_pid(self) -> None:
        self.assertFalse(timbre_window.pid_is_timbre(0))
        self.assertFalse(timbre_window.pid_is_timbre(-1))


if __name__ == "__main__":
    unittest.main()
