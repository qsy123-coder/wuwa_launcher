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
        route3 = choose_network_route(
            timeout=0.5, proxy_url="", force=True, probe=fake_probe
        )
        self.assertEqual(len(calls), 2)
        self.assertEqual(route3.route, "direct")


if __name__ == "__main__":
    unittest.main()
