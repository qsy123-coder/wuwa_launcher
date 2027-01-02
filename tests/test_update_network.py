from __future__ import annotations

import os
import unittest
from unittest import mock

from wuwa_dx12_launcher.core import update_network
from wuwa_dx12_launcher.core.update_network import (
    NetworkRoute,
    choose_network_route,
    system_proxy_url,
    timbre_network_env,
)


class DownloadRetryTests(unittest.TestCase):
    def test_final_range_retry_clears_previous_error(self):
        import hashlib
        import tempfile
        from pathlib import Path

        def response(data):
            result = mock.MagicMock()
            result.__enter__.return_value = result
            result.status_code = 206
            result.headers = {"Content-Range": "bytes 0-1/4" if data == b"ab" else "bytes 2-3/4"}
            result.iter_content.return_value = [data]
            return result

        with (
            tempfile.TemporaryDirectory() as tmp,
            mock.patch.dict(os.environ, LOCALAPPDATA=tmp),
            mock.patch("requests.Session") as session,
            mock.patch.object(update_network.time, "sleep"),
        ):
            get = session.return_value.get
            get.side_effect = [response(b"ab"), TimeoutError(), response(b"cd")]
            dest = Path(tmp) / "runtime.dll"
            update_network.download_file(
                "https://example.org/runtime.dll", dest, size=4, chunk_size=2,
                route=NetworkRoute(route="direct", ok=True, direct_ok=True),
                sha256=hashlib.sha256(b"abcd").hexdigest(),
            )
            self.assertEqual(dest.read_bytes(), b"abcd")
            self.assertEqual(get.call_count, 3)
            dest.unlink()
            update_network.download_file(
                "https://example.org/runtime.dll", dest, size=4,
                sha256=hashlib.sha256(b"abcd").hexdigest(),
            )
            self.assertEqual(dest.read_bytes(), b"abcd")
            self.assertEqual(get.call_count, 3)

    def test_new_session_resumes_and_finishes_with_verified_hash(self):
        import hashlib
        import tempfile
        from pathlib import Path
        digest = hashlib.sha256(b"abcdef").hexdigest()
        with (tempfile.TemporaryDirectory() as tmp,
              mock.patch.dict(os.environ, LOCALAPPDATA=tmp),
              mock.patch("requests.Session") as session):
            part = update_network.download_cache(digest).with_suffix(".part")
            part.parent.mkdir(parents=True)
            part.write_bytes(b"ab")
            result = session.return_value.get.return_value.__enter__.return_value
            result.status_code = 206
            result.headers = {"Content-Range": "bytes 2-5/6"}
            result.iter_content.return_value = [b"cdef"]
            target = Path(tmp) / "game.dll"
            update_network.download_file(
                "https://example.org/game.dll", target, size=6, sha256=digest,
                route=NetworkRoute(route="direct", ok=True, direct_ok=True),
            )
            self.assertEqual(session.return_value.get.call_args.kwargs["headers"]["Range"], "bytes=2-5")
            self.assertEqual(target.read_bytes(), b"abcdef")

    def test_wrong_range_is_not_appended(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            part = Path(tmp) / "file.part"
            part.write_bytes(b"ab")
            reply = mock.Mock(status_code=206, headers={"Content-Range": "bytes 0-1/4"})
            with self.assertRaises(ValueError):
                update_network.receive_response(reply, part, 2, 4, 4, lambda n: None)
            self.assertEqual(part.read_bytes(), b"ab")


class TimbreEnvTests(unittest.TestCase):
    def test_direct_route_forces_no_proxy(self) -> None:
        route = NetworkRoute(route="direct", ok=True, direct_ok=True)
        env = timbre_network_env(route)
        self.assertEqual(env["NO_PROXY"], "*")
        self.assertEqual(env["no_proxy"], "*")
        # reqwest ignores NO_PROXY for the Windows registry proxy unless an
        # environment proxy is present, so the placeholder must be non-empty.
        self.assertTrue(env["HTTPS_PROXY"])
        self.assertTrue(env["HTTP_PROXY"])

    def test_proxy_route_uses_selected_proxy_and_keeps_loopback_direct(self) -> None:
        route = NetworkRoute(
            route="proxy", ok=True, proxy="http://127.0.0.1:7897", proxy_ok=True
        )
        env = timbre_network_env(route)
        self.assertEqual(env["HTTPS_PROXY"], "http://127.0.0.1:7897")
        self.assertEqual(env["HTTP_PROXY"], "http://127.0.0.1:7897")
        self.assertIn("127.0.0.1", env["NO_PROXY"])
        self.assertNotIn("*", env["NO_PROXY"])

    def test_offline_route_returns_no_overrides(self) -> None:
        self.assertEqual(timbre_network_env(NetworkRoute()), {})
        self.assertEqual(timbre_network_env(None), {})


class IndexParsingTests(unittest.TestCase):
    INDEX = (
        'format = 1\n'
        '[[release]]\nproduct = "runtime"\nversion = "26.1223.0"\n'
        '[[release]]\nproduct = "timbre"\nversion = "26.1224.0"\n'
        '[[release]]\nproduct = "timbre"\nversion = "26.1223.0"\n'
        '[[release]]\nproduct = "mcp"\nversion = "26.1224.0"\n'
    )

    def test_parse_latest_products_picks_highest_versions(self) -> None:
        latest = update_network.parse_latest_products(self.INDEX)
        self.assertEqual(latest["timbre"], "26.1224.0")
        self.assertEqual(latest["runtime"], "26.1223.0")
        self.assertEqual(latest["mcp"], "26.1224.0")
        self.assertEqual(update_network.parse_latest_products("not toml ["), {})

    def test_signature_prefixed_kept_toml_still_parses(self) -> None:
        signed = ("ab" * 64) + chr(10) + self.INDEX
        latest = update_network.parse_latest_products(signed)
        self.assertEqual(latest["timbre"], "26.1224.0")
        self.assertEqual(latest["runtime"], "26.1223.0")
        self.assertEqual(
            update_network.find_runtime_release(signed)["version"], "26.1223.0"
        )

    def test_version_compare(self) -> None:
        self.assertTrue(update_network.is_newer_version("26.1224.0", "26.1223.0"))
        self.assertFalse(update_network.is_newer_version("26.1224.0", "26.1224.0"))
        self.assertFalse(update_network.is_newer_version("26.1223.0", "26.1224.0"))
        self.assertTrue(update_network.is_newer_version("26.1224.0", ""))


class RuntimeIndexTests(unittest.TestCase):
    INDEX = """[[release]]
product = "runtime"
version = "26.1223.0"
[[release.file]]
name = "overtone-dxgi.dll"
url = "https://example/old.dll"
size = 10
sha256 = "oldhash"
[[release]]
product = "runtime"
version = "26.1224.0"
[[release.file]]
name = "overtone-dxgi.dll"
url = "https://example/new.dll"
size = 20
sha256 = "newhash"
[[release.file]]
name = "overtone-start.dll"
url = "https://example/start.dll"
size = 5
sha256 = "starthash"
"""

    def test_find_runtime_release_and_files(self) -> None:
        rel = update_network.find_runtime_release(self.INDEX)
        self.assertEqual(rel["version"], "26.1224.0")
        names = [f["name"] for f in rel["files"]]
        self.assertEqual(names, ["overtone-dxgi.dll", "overtone-start.dll"])
        old = update_network.find_runtime_release(self.INDEX, "26.1223.0")
        self.assertEqual(old["files"][0]["sha256"], "oldhash")

    def test_identify_runtime_version_by_dxgi_hash(self) -> None:
        self.assertEqual(
            update_network.identify_runtime_version(self.INDEX, "NEWHASH"),
            "26.1224.0",
        )
        self.assertEqual(
            update_network.identify_runtime_version(self.INDEX, "oldhash"),
            "26.1223.0",
        )
        self.assertEqual(
            update_network.identify_runtime_version(self.INDEX, "unknown"), ""
        )


class RuntimeFingerprintTests(unittest.TestCase):
    INDEX = """[[release]]
product = "runtime"
version = "26.1224.0"
[[release.file]]
name = "overtone-dxgi.dll"
url = "https://example/old-dxgi.dll"
size = 10
sha256 = "dxgi-old"
[[release.file]]
name = "overtone.settings.json"
url = "https://example/old.json"
size = 3
sha256 = "settings-same"
[[release.file]]
name = "overtone-d3d12-runtime.dll"
url = "https://example/old-runtime.dll"
size = 20
sha256 = "runtime-old"
[[release]]
product = "runtime"
version = "26.1231.0"
[[release.file]]
name = "overtone-dxgi.dll"
url = "https://example/new-dxgi.dll"
size = 10
sha256 = "dxgi-new"
[[release.file]]
name = "overtone.settings.json"
url = "https://example/new.json"
size = 3
sha256 = "settings-same"
[[release.file]]
name = "overtone-d3d12-runtime.dll"
url = "https://example/new-runtime.dll"
size = 20
sha256 = "runtime-new"
"""

    def test_identify_runtime_version_by_d3d12_runtime_hash(self) -> None:
        self.assertEqual(
            update_network.identify_runtime_version(
                self.INDEX,
                "runtime-new",
                filename="overtone-d3d12-runtime.dll",
            ),
            "26.1231.0",
        )
        self.assertEqual(
            update_network.identify_runtime_version(
                self.INDEX,
                "runtime-new",
                filename="overtone-dxgi.dll",
            ),
            "",
        )

    def test_identify_from_multiple_files_prefers_newest(self) -> None:
        self.assertEqual(
            update_network.identify_runtime_version_from_files(
                self.INDEX,
                {
                    "overtone-dxgi.dll": "dxgi-old",
                    "overtone-d3d12-runtime.dll": "runtime-new",
                },
            ),
            "26.1231.0",
        )
        # A shared unchanged file must not make the version look newer than
        # the changed binaries; the newest release with that hash wins.
        self.assertEqual(
            update_network.identify_runtime_version_from_files(
                self.INDEX, {"overtone.settings.json": "settings-same"}
            ),
            "26.1231.0",
        )

    def test_read_runtime_changes_version(self) -> None:
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "changes.toml"
            path.write_text(
                'format = 1\nproduct = "runtime"\nversion = "26.1231.0"\n',
                encoding="utf-8",
            )
            self.assertEqual(
                update_network.read_runtime_changes_version(path),
                "26.1231.0",
            )
            path.write_text(
                'product = "timbre"\nversion = "26.1231.0"\n',
                encoding="utf-8",
            )
            self.assertEqual(
                update_network.read_runtime_changes_version(path), ""
            )
            self.assertEqual(
                update_network.read_runtime_changes_version(Path(tmp) / "no"), ""
            )


class InstallerEntryTests(unittest.TestCase):
    INDEX = """[[release]]
product = "timbre"
version = "26.1223.0"
[[release.file]]
name = "Timbre_26.1223.0_x64-setup.exe"
url = "https://github.com/tonewright/overtone-releases/releases/download/timbre-v26.1223.0/Timbre_26.1223.0_x64-setup.exe"
size = 100
sha256 = "aaaa"
[[release]]
product = "timbre"
version = "26.1224.0"
[[release.file]]
name = "NOTICES.txt"
url = "https://github.com/x/NOTICES.txt"
[[release.file]]
name = "Timbre_26.1224.0_x64-setup.exe"
url = "https://github.com/tonewright/overtone-releases/releases/download/timbre-v26.1224.0/Timbre_26.1224.0_x64-setup.exe"
size = 45420345
sha256 = "886f6fa133c10ce3"
"""

    def test_find_timbre_installer_picks_latest_x64_setup(self) -> None:
        entry = update_network.find_timbre_installer(self.INDEX)
        self.assertIsNotNone(entry)
        self.assertEqual(entry["name"], "Timbre_26.1224.0_x64-setup.exe")
        self.assertEqual(entry["version"], "26.1224.0")
        self.assertEqual(entry["sha256"], "886f6fa133c10ce3")
        self.assertEqual(
            update_network.mirror_url_for(entry["url"]),
            "https://dl.tonewright.dev/tonewright/overtone-releases/releases/download/timbre-v26.1224.0/Timbre_26.1224.0_x64-setup.exe",
        )
        self.assertIsNone(update_network.find_timbre_installer("nope ["))


class FetchIndexTests(unittest.TestCase):
    def test_signed_install_fetch_preserves_utf8_body(self):
        route = NetworkRoute(route="direct", ok=True, direct_ok=True)
        body = 'format = 1\n# 中文\n'.encode()
        with mock.patch("requests.Session") as session:
            get = session.return_value.get
            get.side_effect = [
                mock.Mock(status_code=200, content=body),
                mock.Mock(status_code=200, content=b"ad" * 64),
            ]
            text, _ = update_network.fetch_release_index(route, signed=True)
            self.assertEqual(text.encode(), b"ad" * 64 + b"\n" + body)
            self.assertEqual(get.call_args.args[0], update_network.MIRROR_INDEX_URL + ".sig")

    def test_missing_signature_prevents_install(self):
        route = NetworkRoute(route="direct", ok=True, direct_ok=True)
        with mock.patch("requests.Session") as session:
            session.return_value.get.side_effect = [
                mock.Mock(status_code=200, content=b"format = 1\n"),
                mock.Mock(status_code=200, content=b"bad signature"),
            ]
            text, detail = update_network.fetch_release_index(route, signed=True)
            self.assertIsNone(text)
            self.assertIn("签名", detail)

    def test_fetch_release_index_uses_direct_for_direct_route(self) -> None:
        calls = []

        class FakeResponse:
            status_code = 200
            content = b"format = 1\n"
            text = "format = 1\n"

        class FakeSession:
            def __init__(self) -> None:
                self.trust_env = True
                self.proxies = {}

            def get(self, url, **kwargs):
                calls.append((url, dict(self.proxies), kwargs.get("timeout")))
                return FakeResponse()

        route = NetworkRoute(route="direct", ok=True, direct_ok=True)
        with mock.patch("requests.Session", FakeSession):
            text, detail = update_network.fetch_release_index(route)
        self.assertEqual(text, "format = 1\n")
        self.assertIn("HTTP 200", detail)
        self.assertIn("direct", detail)
        self.assertEqual(calls[0][0], update_network.MIRROR_INDEX_URL)
        self.assertEqual(calls[0][1], {})

    def test_fetch_release_index_falls_back_to_direct(self) -> None:
        calls = []

        class FakeResponse:
            def __init__(self, code: int) -> None:
                self.status_code = code
                self.content = b"ok" if code == 200 else b""
                self.text = "ok"

        class FakeSession:
            def __init__(self) -> None:
                self.trust_env = True
                self.proxies = {}

            def get(self, url, **kwargs):
                calls.append(dict(self.proxies))
                if self.proxies:
                    raise OSError("proxy handshake failed")
                return FakeResponse(200)

        route = NetworkRoute(
            route="proxy", ok=True, proxy="http://127.0.0.1:7897", proxy_ok=True
        )
        with mock.patch("requests.Session", FakeSession):
            text, detail = update_network.fetch_release_index(route)
        self.assertEqual(text, "ok")
        self.assertIn("direct", detail)
        self.assertEqual(len(calls), 2)
        self.assertTrue(calls[0])
        self.assertEqual(calls[1], {})


class ProxyDiscoveryTests(unittest.TestCase):
    def test_environment_proxy_takes_precedence(self) -> None:
        with mock.patch.dict(
            os.environ, {"HTTPS_PROXY": "127.0.0.1:7897"}, clear=False
        ):
            self.assertEqual(system_proxy_url(), "http://127.0.0.1:7897")

    def test_normalizes_scheme_and_slash(self) -> None:
        with mock.patch.dict(
            os.environ, {"HTTPS_PROXY": "http://127.0.0.1:7897/"}, clear=False
        ):
            self.assertEqual(system_proxy_url(), "http://127.0.0.1:7897")


class RouteSelectionTests(unittest.TestCase):
    def setUp(self) -> None:
        update_network.clear_cached_route()

    def tearDown(self) -> None:
        update_network.clear_cached_route()

    def test_direct_fallback_when_proxy_fails(self) -> None:
        calls = []

        def fake_probe(target, timeout=3.0):
            calls.append(target)
            if target == "http://127.0.0.1:7897":
                return False, "SSLError: handshake failed"
            time = 0.1
            return True, "api.github.com=200 (0.1s)"

        route = choose_network_route(
            timeout=0.5,
            proxy_url="http://127.0.0.1:7897",
            probe=fake_probe,
        )
        self.assertEqual(route.route, "direct")
        self.assertTrue(route.ok)
        self.assertTrue(route.direct_ok)
        self.assertFalse(route.proxy_ok)
        self.assertIn("handshake failed", route.describe())
        self.assertIn("api.github.com=200", route.describe())
        self.assertIn(None, calls)
        self.assertIn("http://127.0.0.1:7897", calls)

    def test_proxy_preferred_when_it_works(self) -> None:
        def fake_probe(target, timeout=3.0):
            if target is None:
                return True, "api.github.com=200 (0.8s)"
            return True, "api.github.com=200 (0.2s)"

        route = choose_network_route(
            timeout=0.5,
            proxy_url="http://127.0.0.1:7897",
            probe=fake_probe,
        )
        self.assertEqual(route.route, "proxy")
        self.assertTrue(route.ok)
        self.assertEqual(route.proxy, "http://127.0.0.1:7897")

    def test_offline_when_neither_route_answers(self) -> None:
        route = choose_network_route(
            timeout=0.3,
            proxy_url="http://127.0.0.1:7897",
            probe=lambda target, timeout=3.0: (False, "timeout"),
        )
        self.assertEqual(route.route, "offline")
        self.assertFalse(route.ok)
        self.assertIn("网络不可用", route.short_error())
        self.assertEqual(timbre_network_env(route), {})

    def test_route_is_cached_until_forced(self) -> None:
        calls = []

        def fake_probe(target, timeout=3.0):
            calls.append(target)
            return True, "ok"

        route1 = choose_network_route(
            timeout=0.5, proxy_url="", probe=fake_probe
        )
        self.assertEqual(len(calls), 1)
        route2 = choose_network_route(
            timeout=0.5, proxy_url="", probe=fake_probe
        )
        self.assertIs(route1, route2)
        self.assertEqual(len(calls), 1)
        with mock.patch.object(update_network, "_FORCE_FRESH_S", 0.0):
            route3 = choose_network_route(
                timeout=0.5, proxy_url="", force=True, probe=fake_probe
            )
        self.assertEqual(len(calls), 2)
        self.assertEqual(route3.route, "direct")


if __name__ == "__main__":
    unittest.main()
