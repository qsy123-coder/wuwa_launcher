from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from wuwa_dx12_launcher.core.timbre_client import (
    TimbreClient,
    TimbreCommandError,
    TimbreUnavailable,
    invoke_expression,
    parse_timbre_error,
)
from wuwa_dx12_launcher.core import timbre_cdp
from wuwa_dx12_launcher.core.timbre_service import TimbreService


def make_baseline(base: Path, seq: int = 66) -> tuple[Path, Path, Path]:
    timbre = base / "timbre"
    timbre.mkdir()
    (timbre / "timbre.exe").write_bytes(b"MZ")
    payload = base / "payload"
    payload.mkdir()
    for name in ("overtone-dxgi.dll", "overtone-d3d12.dll", "overtone-start.dll",
                 "dxcompiler.dll", "overtone.settings.json"):
        (payload / name).write_bytes(f"baseline-{name}".encode())
    ini = base / "payload.ini"
    ini.write_text("[Payload]\n", encoding="utf-8")
    kept = base / "kept.toml"
    kept.write_text(f"format = 1\nsequence = {seq}\nexpires = \"2027-02-21\"\n",
                    encoding="utf-8")
    return timbre, payload, kept


def make_client(base: Path, **kwargs) -> TimbreClient:
    timbre, payload, kept = make_baseline(base, kwargs.pop("seq", 66))
    kwargs.setdefault("medium_host", False)
    return TimbreClient(
        timbre,
        payload_dir=payload,
        payload_ini=base / "payload.ini",
        kept_toml=kept,
        appdata=base / "roaming",
        localappdata=base / "local",
        warmup_s=0,
        **kwargs,
    )


class InvokeExpressionTests(unittest.TestCase):
    def test_expression_carries_command_args_and_game_header(self) -> None:
        expr = invoke_expression("keep_play_tier", {"tier": "hd"})
        self.assertIn('invoke("keep_play_tier"', expr)
        self.assertIn('{"tier": "hd"}', expr)
        self.assertIn('"timbre-game"', expr)
        self.assertIn('"wuwa"', expr)

    def test_none_args_becomes_undefined(self) -> None:
        expr = invoke_expression("runtime_standing", None)
        self.assertIn('"runtime_standing",undefined', expr)


class SetGameLibraryTests(unittest.TestCase):
    def test_set_game_library_replaces_mods_root_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            client = make_client(base)
            path = client.game_config_path
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                json.dumps(
                    {
                        "mods_root": str(base / "old"),
                        "game_folder": str(base / "game"),
                        "tint": [10, 20, 30, 255],
                    }
                ),
                encoding="utf-8",
            )
            target = base / "NewMods"
            client.set_game_library(target)
            data = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(data["mods_root"], str(target))
            self.assertEqual(data["game_folder"], str(base / "game"))
            self.assertEqual(data["tint"], [10, 20, 30, 255])
            self.assertTrue(data["enable_on_import"])

    def test_service_set_library_stands_down_hidden_backend(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            client = make_client(base)
            target = base / "NewMods"
            service = TimbreService(client)
            with mock.patch.object(client, "stand_down") as stand_down:
                service.set_library(target)
            stand_down.assert_called_once_with()
            data = json.loads(
                client.game_config_path.read_text(encoding="utf-8")
            )
            self.assertEqual(data["mods_root"], str(target))


class ErrorParsingTests(unittest.TestCase):
    def test_envelope_error_is_parsed(self) -> None:
        raw = json.dumps(
            {"id": "e1", "kind": "Refused", "message": "game is running",
             "retry_in_ms": None}
        )
        err = parse_timbre_error("play_game", raw)
        self.assertEqual(err.kind, "Refused")
        self.assertEqual(err.message, "game is running")
        self.assertIsNone(err.retry_in_ms)

    def test_json_string_quoted_error_is_parsed(self) -> None:
        raw = json.dumps(
            "invalid args `tier` for command `keep_play_tier`: "
            "command keep_play_tier missing required key tier"
        )
        err = parse_timbre_error("keep_play_tier", raw)
        self.assertEqual(err.kind, "InvalidArgs")
        self.assertIn("missing required key tier", err.message)

    def test_unknown_command(self) -> None:
        err = parse_timbre_error("mod_states", "Command mod_states not found")
        self.assertEqual(err.kind, "UnknownCommand")


class InvokeTransportTests(unittest.TestCase):
    def _live_client(self, base: Path) -> TimbreClient:
        client = make_client(base)
        client._ws = object()  # type: ignore[assignment]
        client._proc = SimpleNamespace(poll=lambda: None, terminate=lambda: None,
                                       wait=lambda timeout=None: None)
        return client

    def test_success_returns_value(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            client = self._live_client(Path(tmp))
            with mock.patch.object(
                timbre_cdp, "_evaluate",
                return_value={"ok": True, "value": {"deployed": False}},
            ) as evaluate:
                value = client.invoke("runtime_standing")
            self.assertEqual(value, {"deployed": False})
            self.assertIn("runtime_standing", evaluate.call_args.args[1])
            # _evaluate compares against wall-clock time.time(), not monotonic.
            self.assertGreater(evaluate.call_args.args[2], time.time() - 5)

    def test_error_envelope_raises_command_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            client = self._live_client(Path(tmp))
            raw = json.dumps({"id": "e1", "kind": "NotFound",
                              "message": "no newer Timbre to install",
                              "retry_in_ms": None})
            with mock.patch.object(
                timbre_cdp, "_evaluate",
                return_value={"ok": False, "error": raw},
            ):
                with self.assertRaises(TimbreCommandError) as ctx:
                    client.invoke("install_update")
            self.assertEqual(ctx.exception.kind, "NotFound")
            self.assertIn("no newer Timbre", ctx.exception.message)

    def test_timeout_cleans_up_and_raises_unavailable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            client = self._live_client(Path(tmp))
            terminated = []
            client._proc = SimpleNamespace(
                poll=lambda: None, terminate=lambda: terminated.append(True),
                wait=lambda timeout=None: None,
            )
            with mock.patch.object(timbre_cdp, "_evaluate", return_value=None):
                with self.assertRaises(TimbreUnavailable):
                    client.invoke("runtime_standing")
            self.assertTrue(terminated)
            self.assertIsNone(client._ws)
            self.assertIsNone(client._proc)


class EnsureTests(unittest.TestCase):
    def test_ensure_starts_hidden_with_cdp_port_and_seeds_baseline(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            client = make_client(base)
            proc = SimpleNamespace(pid=4321, poll=lambda: None,
                                   terminate=lambda: None,
                                   wait=lambda timeout=None: None)
            ws = mock.Mock()
            with (
                mock.patch.object(timbre_cdp, "free_port", return_value=5555),
                mock.patch.object(
                    timbre_cdp, "wait_for_page",
                    return_value={"webSocketDebuggerUrl": "ws://127.0.0.1:5555/x"},
                ) as wait_page,
                mock.patch.object(timbre_cdp, "_WebSocket", return_value=ws) as ws_cls,
                mock.patch("wuwa_dx12_launcher.core.timbre_client.subprocess.Popen",
                           return_value=proc) as popen,
                mock.patch.object(client, "_hide_windows") as hide,
                mock.patch("wuwa_dx12_launcher.core.timbre_client.time.sleep"),
            ):
                client.ensure()
            self.assertTrue(client.is_running)
            hide.assert_called_once_with(4321)
            ws_cls.assert_called_once()
            self.assertGreater(wait_page.call_args.args[1], time.time() - 5)
            args, kwargs = popen.call_args
            self.assertEqual(args[0], [str(client.timbre_exe)])
            env = kwargs["env"]
            self.assertIn("--remote-debugging-port=5555",
                          env["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"])
            self.assertEqual(env["APPDATA"], str(base / "roaming"))
            self.assertEqual(env["LOCALAPPDATA"], str(base / "local"))
            # The hidden backend must not share WebView2's EBWebView
            # folder with an installed official Timbre.
            self.assertEqual(
                env["WEBVIEW2_USER_DATA_FOLDER"],
                str(base / "local" / "WuWaLauncher" / "timbre-webview"),
            )
            # Baseline seeded into isolated APPDATA.
            self.assertTrue((base / "roaming/Overtone/payload/overtone-dxgi.dll").is_file())
            self.assertTrue((base / "roaming/com.timbre.app/releases/kept.toml").is_file())
            cfg = json.loads(
                (base / "roaming/com.timbre.app/config.json").read_text(encoding="utf-8")
            )
            self.assertIs(cfg["auto_update"], False)
            self.assertIn("wuwa", cfg["games"])


class MediumHostTests(unittest.TestCase):
    def test_use_medium_host_follows_elevation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            client = make_client(Path(tmp), medium_host=None)
            with mock.patch.object(TimbreClient, "_is_elevated", return_value=True):
                self.assertTrue(client._use_medium_host())
            with mock.patch.object(TimbreClient, "_is_elevated", return_value=False):
                self.assertFalse(client._use_medium_host())

    def test_start_medium_timbre_reads_ready_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            client = make_client(base, medium_host=True)
            seen = {}

            def fake_spawn(command_line, cwd, env=None, timeout=0):
                request = command_line.rsplit("--timbre-host ", 1)[1].strip().strip('"')
                data = json.loads(Path(request).read_text(encoding="utf-8"))
                seen["data"] = data
                Path(data["result"]).write_text(
                    json.dumps({"ok": True, "timbre_pid": 1234, "helper_pid": 5678}),
                    encoding="utf-8",
                )
                return True, 0, ""

            with mock.patch(
                "wuwa_dx12_launcher.core.medium_process.spawn_medium",
                side_effect=fake_spawn,
            ):
                proc = client._start_medium_timbre({"APPDATA": str(base)})
            self.assertEqual(proc.pid, 1234)
            self.assertEqual(proc.helper_pid, 5678)
            self.assertEqual(seen["data"]["exe"], str(client.timbre_exe))
            self.assertTrue(seen["data"]["hide_windows"])

    def test_start_medium_timbre_reports_helper_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            client = make_client(base, medium_host=True)
            client.start_timeout = 1.0
            with mock.patch(
                "wuwa_dx12_launcher.core.medium_process.spawn_medium",
                return_value=(False, None, "no token"),
            ):
                with self.assertRaises(TimbreUnavailable):
                    client._start_medium_timbre({})
            client._cleanup_transport()


class SeedBaselineTests(unittest.TestCase):
    def test_repair_unsigned_newer_index_before_timbre_starts(self):
        import hashlib
        from wuwa_dx12_launcher.core import update_network

        body = b"format = 1\nsequence = 72\n"
        sig = b"ab" * 64
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(
            update_network._INDEX_SIGNATURES, {hashlib.sha256(body).hexdigest(): sig}
        ):
            client = make_client(Path(tmp))
            client.kept_path.parent.mkdir(parents=True)
            client.kept_path.write_bytes(body.replace(b"\n", b"\r\n"))
            with mock.patch.object(client, "stand_down") as stop:
                service = TimbreService(client)
                self.assertEqual(service.provision()["kept"], "repaired")
                self.assertEqual(client.kept_path.read_bytes(), sig + b"\n" + body)
                service.provision()
                stop.assert_called_once()
                client.kept_path.write_bytes(body + b"# unknown\n")
                service.provision()
                self.assertEqual(client.kept_path.read_bytes(), body + b"# unknown\n")

    def test_newer_native_kept_is_not_downgraded(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            client = make_client(base)
            dest_payload = base / "roaming/Overtone/payload"
            dest_payload.mkdir(parents=True)
            native_file = dest_payload / "overtone-dxgi.dll"
            native_file.write_bytes(b"native-newer")
            dest_kept = base / "roaming/com.timbre.app/releases/kept.toml"
            dest_kept.parent.mkdir(parents=True)
            dest_kept.write_text("sequence = 70\n", encoding="utf-8")
            report = client.seed_baseline()
            self.assertEqual(report["kept"], "newer-native")
            self.assertEqual(native_file.read_bytes(), b"native-newer")
            self.assertIn("sequence = 70", dest_kept.read_text(encoding="utf-8"))

    def test_current_offline_files_seed_without_downgrading(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            client = make_client(base)
            src = base / "payload"
            dst = client.overtone_payload
            for name in ("dxilconv.dll", "d3d10warp.dll", "NOTICES.txt", "TERMS.txt"):
                (src / name).write_bytes(name.encode())
            marker = 'product = "runtime"\nversion = "27.101.0"\n'
            (src / "changes.toml").write_text(marker, encoding="utf-8")
            client.seed_baseline()
            for item in src.iterdir():
                self.assertEqual(item.read_bytes(), (dst / item.name).read_bytes())
            (dst / "changes.toml").write_text(marker.replace("101", "102"), encoding="utf-8")
            (dst / "dxilconv.dll").unlink()
            self.assertEqual(client.seed_baseline()["kept"], "newer-native")
            self.assertFalse((dst / "dxilconv.dll").exists())

    def test_missing_payload_is_seeded(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            client = make_client(base)
            report = client.seed_baseline()
            self.assertEqual(len(report["payload_copied"]), 5)
            self.assertTrue((base / "roaming/Overtone/payload.ini").is_file())
            self.assertEqual(report["kept"], "copied")

    def test_ensure_config_preserves_existing_keys(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            client = make_client(base)
            path = base / "roaming/com.timbre.app/config.json"
            path.parent.mkdir(parents=True)
            path.write_text(
                json.dumps({"active_game": "wuwa", "auto_update": True,
                            "blur_adult": True}),
                encoding="utf-8",
            )
            client.ensure_config()
            data = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(data["active_game"], "wuwa")
            self.assertIs(data["auto_update"], False)
            self.assertIs(data["blur_adult"], True)
            self.assertIn("wuwa", data["games"])


class ServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = mock.Mock()
        self.service = TimbreService(self.client)

    def test_set_tier_validates_and_forwards(self) -> None:
        self.service.set_tier("HD")
        self.client.invoke.assert_called_once_with("keep_play_tier", {"tier": "hd"})
        with self.assertRaises(ValueError):
            self.service.set_tier("4k")

    def test_play_and_describe_forward(self) -> None:
        self.client.invoke.return_value = []
        self.assertEqual(self.service.deploy(), [])
        self.client.invoke.assert_called_with("deploy_runtime", timeout=240.0)
        self.service.play()
        self.client.invoke.assert_called_with("play_game", timeout=180.0)
        self.client.invoke.return_value = {"written": 1}
        self.assertEqual(self.service.describe_library(), {"written": 1})

    def test_set_mod_states_sends_ids_and_enabled(self) -> None:
        self.client.invoke.return_value = {}
        self.service.set_mod_states([1, 2], True)
        self.client.invoke.assert_called_once_with(
            "set_mod_states", {"ids": [1, 2], "enabled": True}, timeout=120.0
        )

    def test_update_runtime_launcher_sends_full_said_struct(self) -> None:
        self.client.invoke.side_effect = [
            {"start_client_directly": False, "launch_arguments": "-krqlv=sd",
             "keys_held": 0, "addon": None},
            {"start_client_directly": True, "launch_arguments": "-krqlv=sd",
             "keys_held": 0, "addon": None},
        ]
        result = self.service.update_runtime_launcher(start_client_directly=True)
        self.assertTrue(result["start_client_directly"])
        self.client.invoke.assert_called_with(
            "set_runtime_launcher",
            {"said": {"start_client_directly": True,
                      "launch_arguments": "-krqlv=sd", "keys_held": 0}},
        )

    def test_game_config_reads_timbre_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text('{"mods_root": "D:/Mods", "game_folder": "D:/Game"}',
                            encoding="utf-8")
            service = TimbreService(SimpleNamespace(game_config_path=path))
            self.assertEqual(service.game_config()["mods_root"], "D:/Mods")
            service2 = TimbreService(
                SimpleNamespace(game_config_path=Path(tmp) / "missing.json")
            )
            self.assertEqual(service2.game_config(), {})

    def test_check_updates_and_helpers(self) -> None:
        self.client.invoke.return_value = {"update": {"version": "26.1224.0"}}
        check = self.service.check_updates()
        self.client.invoke.assert_called_with(
            "look_at_releases", {"asked": False}, timeout=25.0
        )
        self.assertEqual(
            TimbreService.available_update(check), {"version": "26.1224.0"}
        )
        self.assertIsNone(TimbreService.available_update({"update": None}))
        lines = TimbreService.deploy_lines(
            [{"label": "placed dxgi", "did": "Wrote"}, {"label": "held", "did": "Held"}]
        )
        self.assertEqual(lines, ["placed dxgi (Wrote)", "held (Held)"])

    def test_self_test_reports_errors_without_raising(self) -> None:
        def fake_invoke(command, args=None, timeout=None):
            if command == "runtime_standing":
                return {"deployed": True}
            raise TimbreCommandError(command, "Failed", "boom")

        self.client.invoke.side_effect = fake_invoke
        report = self.service.self_test()
        self.assertTrue(report["runtime_standing"]["ok"])
        self.assertFalse(report["runtime_launcher"]["ok"])
        self.assertIn("boom", report["runtime_launcher"]["error"])


class StaleTimbreTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "Windows-only process cleanup")
    def test_reap_terminates_only_bundled_timbre_processes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            client = make_client(Path(tmp))
            exe = str(client.timbre_exe.resolve())

            ours = mock.Mock()
            ours.info = {"pid": 111, "name": "timbre.exe"}
            ours.exe.return_value = exe
            ours.children.return_value = []

            foreign = mock.Mock()
            foreign.info = {"pid": 222, "name": "timbre.exe"}
            foreign.exe.return_value = r"C:\Program Files\Timbre\timbre.exe"
            foreign.children.return_value = []

            other = mock.Mock()
            other.info = {"pid": 333, "name": "notepad.exe"}
            other.exe.return_value = r"C:\Windows\notepad.exe"

            with (
                mock.patch("psutil.process_iter", return_value=[ours, foreign, other]),
                mock.patch("psutil.wait_procs", return_value=([], [])),
            ):
                count = client._reap_stale_timbre()
            self.assertEqual(count, 1)
            ours.terminate.assert_called_once()
            foreign.terminate.assert_not_called()
            other.terminate.assert_not_called()

    def test_close_does_not_block_on_inflight_invoke(self) -> None:
        import threading

        with tempfile.TemporaryDirectory() as tmp:
            client = make_client(Path(tmp))
            ws = mock.Mock()
            proc = SimpleNamespace(
                pid=4321,
                poll=lambda: None,
                terminate=mock.Mock(),
                wait=lambda timeout=None: 0,
            )
            client._ws = ws
            client._proc = proc
            release = threading.Event()
            holding = threading.Event()

            def holder() -> None:
                with client._lock:
                    holding.set()
                    release.wait(10)

            thread = threading.Thread(target=holder, daemon=True)
            thread.start()
            holding.wait(2)
            started = time.monotonic()
            client.close()
            elapsed = time.monotonic() - started
            release.set()
            thread.join(2)
            self.assertLess(elapsed, 2.5)
            self.assertTrue(client._closed)
            self.assertGreaterEqual(ws.close.call_count, 1)
            proc.terminate.assert_called()

    def test_ensure_fails_fast_when_timbre_exits(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            client = make_client(Path(tmp), start_timeout=30.0)
            dead = SimpleNamespace(
                pid=4321,
                poll=lambda: 1,
                terminate=lambda: None,
                wait=lambda timeout=None: 0,
            )
            with (
                mock.patch.object(client, "_reap_stale_timbre"),
                mock.patch.object(
                    client, "_startup_failure_hint", return_value="WebView2 创建失败"
                ),
                mock.patch.object(
                    client, "_use_medium_host", return_value=False
                ),
                mock.patch.object(
                    timbre_cdp, "wait_for_page", return_value=None
                ) as wait_page,
                mock.patch(
                    "wuwa_dx12_launcher.core.timbre_client.subprocess.Popen",
                    return_value=dead,
                ),
                mock.patch.object(client, "_hide_windows"),
            ):
                started = time.monotonic()
                with self.assertRaises(TimbreUnavailable) as ctx:
                    client.ensure()
                elapsed = time.monotonic() - started
            self.assertLess(elapsed, 2.0)
            self.assertLessEqual(wait_page.call_count, 2)
            self.assertIn("启动后立即退出", str(ctx.exception))
            self.assertIn("WebView2 创建失败", str(ctx.exception))
            self.assertIsNone(client._ws)
            self.assertIsNone(client._proc)


if __name__ == "__main__":
    unittest.main()
