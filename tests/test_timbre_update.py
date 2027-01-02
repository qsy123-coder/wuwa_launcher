from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from wuwa_dx12_launcher.core import timbre_update, timbre_window
from wuwa_dx12_launcher.core.overtone_mode import OvertoneLauncher


class PortableComponentTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "payload"
        self.exe = self.root / "timbre/timbre.exe"
        self.exe.parent.mkdir(parents=True)
        self.exe.write_bytes(b"old")
        self.source = self.root.parent / "new.exe"
        self.source.write_bytes(b"new-version")
        self.manifest = self.root / "manifest.json"
        self.manifest.write_text(json.dumps({
            "version": "original",
            "files": [
                {"path": "timbre/timbre.exe", "size": 3, "sha256": "old"},
                {"path": "other.dll", "size": 8, "sha256": "unchanged"},
            ],
        }))

    def test_update_rechecks_only_component_and_keeps_other_hashes(self):
        from wuwa_dx12_launcher.core.payload import PayloadStore
        timbre_update.install_portable_backend(self.source, self.exe)
        store = PayloadStore(self.root)
        self.assertEqual(store.verify(("timbre",)), [])
        self.assertEqual(store.manifest().files[1].sha256, "unchanged")
        self.assertEqual(store.manifest().version, "original")
        self.exe.write_bytes(b"bad-version")
        self.assertTrue(store.verify(("timbre",)))

    def test_manifest_commit_failure_restores_old_executable(self):
        old = self.manifest.read_bytes()
        replace = timbre_update.os.replace

        def fail_manifest(src, dest):
            if dest == self.manifest:
                raise PermissionError("locked")
            return replace(src, dest)

        with mock.patch.object(timbre_update.os, "replace", side_effect=fail_manifest):
            with self.assertRaises(PermissionError):
                timbre_update.install_portable_backend(self.source, self.exe)
        self.assertEqual(self.exe.read_bytes(), b"old")
        self.assertEqual(self.manifest.read_bytes(), old)

    def test_missing_manifest_never_replaces_exe(self):
        self.manifest.unlink()
        with self.assertRaises(RuntimeError):
            timbre_update.install_portable_backend(self.source, self.exe)
        self.assertEqual(self.exe.read_bytes(), b"old")

    def test_portable_does_not_open_freestanding_install(self):
        launcher = object.__new__(OvertoneLauncher)
        launcher.payload_root = self.root
        launcher.timbre_dir = None
        launcher.config = mock.Mock(timbre_exe=str(self.source))
        self.exe.unlink()
        from wuwa_dx12_launcher.core.errors import AppError
        with self.assertRaises(AppError):
            launcher._resolve_timbre_dir()

    def test_modern_update_restores_deployed_dll_without_legacy_host_download(self):
        import hashlib
        from wuwa_dx12_launcher.core import update_network as net

        appdata = self.root.parent / "roaming"
        game = self.root.parent / "game"
        win64 = game / "Client/Binaries/Win64"
        win64.mkdir(parents=True)
        (win64 / "d3d12.dll").write_bytes(b"deployed")
        cfg = appdata / "com.timbre.app/games/wuwa/config.json"
        cfg.parent.mkdir(parents=True)
        cfg.write_text(json.dumps({"game_folder": str(game)}))
        files = [{"name": name, "size": len(content),
                  "sha256": hashlib.sha256(content).hexdigest()}
                 for name, content in [("overtone-d3d12-runtime.dll", b"deployed"),
                                       ("overtone-dxgi.dll", b"legacy")]]
        client = mock.Mock(timbre_exe=self.exe, _proc=None)
        with (
            mock.patch.dict(timbre_update.os.environ, APPDATA=str(appdata), LOCALAPPDATA=str(appdata)),
            mock.patch.object(net, "parse_latest_products", return_value={"runtime": "27.101.1"}),
            mock.patch.object(net, "find_timbre_installer", return_value=None),
            mock.patch.object(net, "find_runtime_release", return_value={"files": files}),
            mock.patch.object(net, "download_file") as download,
            mock.patch.object(timbre_update, "kill_timbre_processes"),
        ):
            result = timbre_update.install_update_from_index(
                mock.Mock(client=client), "a" * 128 + "\nformat = 1"
            )
        download.assert_not_called()
        self.assertEqual(result["runtime_updated"], ["overtone-d3d12-runtime.dll"])
        self.assertEqual((appdata / "Overtone/payload/overtone-d3d12-runtime.dll").read_bytes(), b"deployed")

    def test_launch_current_uses_selected_mode(self):
        from wuwa_dx12_launcher.core.mode_service import DualModeService
        service = mock.Mock(overtone_only=False)
        service.config.mode = "overtone"
        DualModeService.launch_current(service)
        service.switch.assert_called_once_with("overtone", launch=True, on_status=None)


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
    INDEX = (
        'format = 1\n'
        '[[release]]\nproduct = "runtime"\nversion = "26.1224.0"\n'
        '[[release]]\nproduct = "timbre"\nversion = "26.1224.0"\n'
        '[[release]]\nproduct = "timbre"\nversion = "26.1223.0"\n'
    )

    def _launcher(self, current: str, runtime: str | None = None):
        from wuwa_dx12_launcher.core import overtone_mode

        launcher = object.__new__(OvertoneLauncher)
        launcher.config = type(
            "Config", (), {"overtone_native_backend": True}
        )()
        launcher.timbre_version = lambda: current
        current_runtime = current if runtime is None else runtime
        launcher.overtone_runtime_version = lambda _index="": current_runtime
        return launcher, overtone_mode

    def test_mirror_index_finds_update_without_timbre_ipc(self) -> None:
        launcher, overtone_mode = self._launcher("26.1223.0")
        route = overtone_mode.update_network.NetworkRoute(
            route="direct", ok=True, direct_ok=True
        )
        service = mock.Mock()
        launcher.native_service = lambda: service
        with mock.patch.object(
            overtone_mode.update_network,
            "choose_network_route",
            return_value=route,
        ), mock.patch.object(
            overtone_mode.update_network,
            "fetch_release_index",
            return_value=(self.INDEX, "direct HTTP 200 (0.4s)"),
        ):
            result = launcher.native_check_updates()
        service.provision.assert_not_called()
        service.check_updates.assert_not_called()
        self.assertEqual(result["update"]["version"], "26.1224.0")
        self.assertTrue(result["update"]["timbre_newer"])
        self.assertTrue(result["update"]["runtime_newer"])
        self.assertEqual(result["timbre"], "26.1223.0")
        self.assertEqual(result["runtime"], "26.1223.0")

    def test_mirror_index_latest_returns_no_update(self) -> None:
        launcher, overtone_mode = self._launcher("26.1224.0")
        route = overtone_mode.update_network.NetworkRoute(
            route="proxy", ok=True, proxy="http://127.0.0.1:7897", proxy_ok=True
        )
        with mock.patch.object(
            overtone_mode.update_network,
            "choose_network_route",
            return_value=route,
        ), mock.patch.object(
            overtone_mode.update_network,
            "fetch_release_index",
            return_value=(self.INDEX, "proxy HTTP 200 (0.6s)"),
        ):
            result = launcher.native_check_updates()
        self.assertIsNone(result.get("update"))
        self.assertEqual(result["timbre"], "26.1224.0")
        self.assertEqual(result["runtime"], "26.1224.0")

    def test_only_overtone_runtime_newer_still_reports_update(self) -> None:
        launcher, overtone_mode = self._launcher("26.1224.0", "26.1223.0")
        route = overtone_mode.update_network.NetworkRoute(
            route="direct", ok=True, direct_ok=True
        )
        with mock.patch.object(
            overtone_mode.update_network,
            "choose_network_route",
            return_value=route,
        ), mock.patch.object(
            overtone_mode.update_network,
            "fetch_release_index",
            return_value=(self.INDEX, "direct HTTP 200"),
        ):
            result = launcher.native_check_updates()
        update = result["update"]
        self.assertEqual(update["version"], "26.1224.0")
        self.assertFalse(update["timbre_newer"])
        self.assertTrue(update["runtime_newer"])
        self.assertEqual(result["runtime"], "26.1223.0")

    def test_only_timbre_newer_still_reports_update(self) -> None:
        launcher, overtone_mode = self._launcher("26.1223.0", "26.1224.0")
        route = overtone_mode.update_network.NetworkRoute(
            route="direct", ok=True, direct_ok=True
        )
        with mock.patch.object(
            overtone_mode.update_network,
            "choose_network_route",
            return_value=route,
        ), mock.patch.object(
            overtone_mode.update_network,
            "fetch_release_index",
            return_value=(self.INDEX, "direct HTTP 200"),
        ):
            result = launcher.native_check_updates()
        update = result["update"]
        self.assertEqual(update["version"], "26.1224.0")
        self.assertTrue(update["timbre_newer"])
        self.assertFalse(update["runtime_newer"])

    def test_offline_route_skips_index_fetch(self) -> None:
        launcher, overtone_mode = self._launcher("26.1223.0")
        route = overtone_mode.update_network.NetworkRoute(
            route="offline", ok=False, direct_detail="timeout"
        )
        with mock.patch.object(
            overtone_mode.update_network,
            "choose_network_route",
            return_value=route,
        ), mock.patch.object(
            overtone_mode.update_network,
            "fetch_release_index",
        ) as fetch:
            result = launcher.native_check_updates()
        fetch.assert_not_called()
        self.assertTrue(result.get("offline"))
        self.assertIn("网络不可用", str(result.get("error")))

    def test_index_fetch_failure_returns_offline_error(self) -> None:
        launcher, overtone_mode = self._launcher("26.1223.0")
        route = overtone_mode.update_network.NetworkRoute(
            route="direct", ok=True, direct_ok=True
        )
        with mock.patch.object(
            overtone_mode.update_network,
            "choose_network_route",
            return_value=route,
        ), mock.patch.object(
            overtone_mode.update_network,
            "fetch_release_index",
            return_value=(None, "direct: ConnectTimeout"),
        ):
            result = launcher.native_check_updates()
        self.assertTrue(result.get("offline"))
        self.assertIn("无法获取更新索引", str(result.get("error")))


class NativeInstallTests(unittest.TestCase):
    def test_native_install_uses_mirror_index(self) -> None:
        from wuwa_dx12_launcher.core import overtone_mode, timbre_update

        launcher = object.__new__(OvertoneLauncher)
        launcher.config = type(
            "Config", (), {"overtone_native_backend": True}
        )()
        service = mock.Mock()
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
            "fetch_release_index",
            return_value=("INDEX", "direct HTTP 200"),
        ), mock.patch.object(
            timbre_update,
            "install_update_from_index",
            return_value={"ok": True, "version": "26.1224.0"},
        ) as mirror_install, mock.patch.object(
            timbre_update, "install_update_silently"
        ) as native_install:
            result = launcher.native_install_update()
        mirror_install.assert_called_once_with(service, "INDEX", route=route)
        native_install.assert_not_called()
        self.assertEqual(result["version"], "26.1224.0")

    def test_native_install_never_launches_manager_when_index_unavailable(self) -> None:
        from wuwa_dx12_launcher.core import overtone_mode, timbre_update

        launcher = object.__new__(OvertoneLauncher)
        launcher.config = type(
            "Config", (), {"overtone_native_backend": True}
        )()
        service = mock.Mock()
        launcher.native_service = lambda: service
        route = overtone_mode.update_network.NetworkRoute(
            route="offline", ok=False
        )
        with mock.patch.object(
            overtone_mode.update_network,
            "choose_network_route",
            return_value=route,
        ), mock.patch.object(
            timbre_update,
            "install_update_from_index",
        ) as mirror_install, mock.patch.object(
            timbre_update,
            "install_update_silently",
            return_value={"ok": True},
        ) as native_install:
            with self.assertRaises(overtone_mode.AppError):
                launcher.native_install_update()
        mirror_install.assert_not_called()
        native_install.assert_not_called()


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


class OfficialTimbrePreservationTests(unittest.TestCase):
    def test_silent_update_preserves_preexisting_timbre_processes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            target = base / "payload" / "timbre.exe"
            target.parent.mkdir()
            target.write_bytes(b"old-timbre")
            client = _FakeClient(target)
            service = _FakeService(client)
            guard = _FakeGuard()
            kills = []

            def fake_kill(**kwargs):
                kills.append(kwargs)
                return 0

            with mock.patch.object(
                timbre_window.TimbreWindowGuard, "all_timbre",
                return_value=guard,
            ) as start_guard, mock.patch.object(
                timbre_update,
                "timbre_processes",
                return_value=[(777, r"C:\Program Files\Timbre\timbre.exe")],
            ), mock.patch.object(
                timbre_update,
                "wait_for_installed_timbre",
                return_value=None,
            ), mock.patch.object(
                timbre_update,
                "kill_timbre_processes",
                side_effect=fake_kill,
            ), mock.patch.object(
                timbre_update, "read_file_version", return_value=""
            ), mock.patch.object(timbre_update.time, "sleep"):
                timbre_update.install_update_silently(service, timeout=0.1)

            self.assertEqual(
                start_guard.call_args.kwargs["exclude_pids"], {777}
            )
            self.assertTrue(kills)
            for call in kills:
                self.assertIn(777, call.get("keep_pids", set()))

    def test_kill_timbre_processes_only_path_leaves_official_running(self) -> None:
        official = mock.Mock()
        official.info = {"pid": 888, "name": "timbre.exe",
                         "exe": r"C:\Program Files\Timbre\timbre.exe"}
        bundled = mock.Mock()
        bundled.info = {"pid": 999, "name": "timbre.exe",
                        "exe": r"C:\pkg\payload\timbre\timbre.exe"}
        with mock.patch(
            "psutil.process_iter", return_value=[official, bundled]
        ), mock.patch("psutil.wait_procs", return_value=([], [])):
            killed = timbre_update.kill_timbre_processes(
                only_path=r"C:\pkg\payload\timbre\timbre.exe"
            )
        self.assertEqual(killed, 1)
        bundled.terminate.assert_called_once()
        official.terminate.assert_not_called()


if __name__ == "__main__":
    unittest.main()
