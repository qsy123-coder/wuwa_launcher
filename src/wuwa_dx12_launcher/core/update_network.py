"""Connectivity preflight and proxy route selection for native update checks.

Timbre's ``look_at_releases`` goes through its own HTTP stack, which by
default honours the Windows system proxy and can spend ~80-90 seconds failing
TLS handshakes when that proxy cannot reach GitHub.  The launcher therefore
probes a few release endpoints itself first (direct and via the configured
proxy, in parallel) and chooses a route:

* ``proxy``   - the proxy answered; pass it to the hidden Timbre process.
* ``direct``  - direct GitHub works; force Timbre to bypass proxy settings
                (``NO_PROXY=*`` with a non-empty proxy env so reqwest does
                not fall back to the Windows registry proxy).
* ``offline`` - neither answered; skip ``look_at_releases`` entirely so the
                UI never waits 90 seconds for a check that cannot succeed.

Results are cached per process; ``force=True`` re-probes (button retries).
"""

from __future__ import annotations

import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Callable, Sequence
from urllib.parse import urlsplit

PROBE_ENDPOINTS: tuple[str, ...] = (
    "https://api.github.com/repos/tonewright/overtone-releases/releases?per_page=1",
    "https://github.com/tonewright/overtone-releases",
)
PROBE_TIMEOUT = 3.0
_PROXY_GRACE_S = 0.6

_CACHE_LOCK = threading.Lock()
_CACHED_ROUTE: "NetworkRoute | None" = None


@dataclass(frozen=True)
class NetworkRoute:
    route: str = "offline"  # "direct" | "proxy" | "offline"
    ok: bool = False
    proxy: str = ""
    direct_ok: bool = False
    direct_detail: str = ""
    proxy_ok: bool = False
    proxy_detail: str = ""
    checked_at: float = 0.0

    def describe(self) -> str:
        proxy_label = self.proxy or "未配置"
        return (
            f"route={self.route} direct={'ok' if self.direct_ok else 'fail'}"
            f"({self.direct_detail or '-'}) "
            f"proxy({proxy_label})="
            f"{'ok' if self.proxy_ok else 'fail'}({self.proxy_detail or '-'})"
        )

    def short_error(self) -> str:
        return "网络不可用：" + self.describe()


def _normalize_proxy(value: str) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    if "://" not in text:
        text = "http://" + text
    if text.endswith("/"):
        text = text.rstrip("/")
    return text


def _registry_proxy() -> str:
    if os.name != "nt":
        return ""
    try:
        import winreg
    except Exception:
        return ""
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Internet Settings",
        ) as key:
            try:
                enabled, _kind = winreg.QueryValueEx(key, "ProxyEnable")
            except OSError:
                enabled = 0
            if not int(enabled or 0):
                return ""
            try:
                server, _kind = winreg.QueryValueEx(key, "ProxyServer")
            except OSError:
                server = ""
    except OSError:
        return ""
    text = str(server or "").strip()
    if not text:
        return ""
    if "=" in text:
        parts: dict[str, str] = {}
        for item in text.split(";"):
            if "=" in item:
                name, value = item.split("=", 1)
                parts[name.strip().lower()] = value.strip()
        text = (
            parts.get("https")
            or parts.get("http")
            or next(iter(parts.values()), "")
        )
    return _normalize_proxy(text)


def system_proxy_url() -> str:
    """Best-effort proxy URL from the environment, then Windows settings."""
    for name in (
        "HTTPS_PROXY",
        "https_proxy",
        "HTTP_PROXY",
        "http_proxy",
        "ALL_PROXY",
        "all_proxy",
    ):
        value = _normalize_proxy(os.environ.get(name, ""))
        if value:
            return value
    return _registry_proxy()


def probe_route(
    proxy_url: str | None,
    *,
    timeout: float = PROBE_TIMEOUT,
    endpoints: Sequence[str] = PROBE_ENDPOINTS,
) -> tuple[bool, str]:
    """Return ``(reachable, detail)`` for one network route."""
    try:
        import requests
    except Exception as exc:  # pragma: no cover - requests is a dependency
        return False, f"requests 不可用：{exc}"
    session = requests.Session()
    session.trust_env = False
    if proxy_url:
        session.proxies = {"http": proxy_url, "https": proxy_url}
    else:
        session.proxies = {}
    deadline = time.monotonic() + max(0.5, float(timeout))
    last_error = ""
    for url in endpoints:
        remaining = deadline - time.monotonic()
        if remaining <= 0.15:
            break
        started = time.monotonic()
        connect_timeout = min(1.5, remaining)
        read_timeout = min(2.5, max(0.3, remaining))
        try:
            response = session.get(
                url,
                timeout=(connect_timeout, read_timeout),
                headers={"User-Agent": "WuWaLauncher/update-probe"},
                allow_redirects=True,
                stream=True,
            )
            code = int(response.status_code)
            response.close()
            if code < 600:
                host = urlsplit(url).hostname or url
                return True, f"{host}={code} ({time.monotonic() - started:.1f}s)"
            last_error = f"{urlsplit(url).hostname}: HTTP {code}"
        except Exception as exc:  # noqa: BLE001
            last_error = f"{type(exc).__name__}: {str(exc)[:120]}"
    return False, last_error or "timeout"


def choose_network_route(
    *,
    timeout: float = PROBE_TIMEOUT,
    force: bool = False,
    proxy_url: str | None = None,
    probe: Callable[..., tuple[bool, str]] | None = None,
) -> NetworkRoute:
    """Probe direct and proxy routes in parallel and return the best one."""
    global _CACHED_ROUTE
    with _CACHE_LOCK:
        if _CACHED_ROUTE is not None and not force:
            return _CACHED_ROUTE
    probe_fn = probe or probe_route
    proxy = system_proxy_url() if proxy_url is None else _normalize_proxy(proxy_url)

    direct_result: tuple[bool, str] | None = None
    proxy_result: tuple[bool, str] | None = None

    def safe_probe(target: str | None) -> tuple[bool, str]:
        try:
            return probe_fn(target, timeout=timeout)
        except Exception as exc:  # noqa: BLE001
            return False, f"{type(exc).__name__}: {exc}"

    pool = ThreadPoolExecutor(max_workers=2 if proxy else 1)
    try:
        direct_future = pool.submit(safe_probe, None)
        proxy_future = pool.submit(safe_probe, proxy) if proxy else None
        started = time.monotonic()
        direct_done_at: float | None = None
        while True:
            if direct_result is None and direct_future.done():
                direct_result = direct_future.result()
                direct_done_at = time.monotonic()
            if proxy_future is not None and proxy_result is None and proxy_future.done():
                proxy_result = proxy_future.result()
            if proxy_future is None:
                if direct_result is not None:
                    break
            else:
                # Proxy is preferred when it works.  If direct succeeded first,
                # give the proxy a short grace period before settling on direct.
                if proxy_result is not None:
                    if proxy_result[0] or direct_result is not None:
                        break
                if direct_result is not None and direct_result[0]:
                    if time.monotonic() - (direct_done_at or started) >= _PROXY_GRACE_S:
                        break
            if time.monotonic() - started >= timeout + _PROXY_GRACE_S:
                break
            time.sleep(0.02)
        # Collect any finished result without waiting for still-running probes.
        if direct_result is None:
            try:
                direct_result = direct_future.result(timeout=0)
            except Exception:
                direct_result = None
        if proxy_future is not None and proxy_result is None:
            try:
                proxy_result = proxy_future.result(timeout=0)
            except Exception:
                proxy_result = None
    finally:
        pool.shutdown(wait=False)

    direct_ok, direct_detail = direct_result or (False, "timeout")
    proxy_ok, proxy_detail = proxy_result or (False, "未配置" if not proxy else "timeout")
    if proxy and proxy_ok:
        route = "proxy"
    elif direct_ok:
        route = "direct"
    else:
        route = "offline"
    result = NetworkRoute(
        route=route,
        ok=route != "offline",
        proxy=proxy,
        direct_ok=bool(direct_ok),
        direct_detail=str(direct_detail),
        proxy_ok=bool(proxy_ok),
        proxy_detail=str(proxy_detail),
        checked_at=time.time(),
    )
    with _CACHE_LOCK:
        _CACHED_ROUTE = result
    return result


def cached_route() -> NetworkRoute | None:
    with _CACHE_LOCK:
        return _CACHED_ROUTE


def clear_cached_route() -> None:
    global _CACHED_ROUTE
    with _CACHE_LOCK:
        _CACHED_ROUTE = None


def timbre_network_env(route: NetworkRoute | None) -> dict[str, str]:
    """Environment overrides that make hidden Timbre use ``route``."""
    if route is None or not route.ok:
        return {}
    if route.route == "proxy" and route.proxy:
        url = route.proxy
        return {
            "HTTPS_PROXY": url,
            "HTTP_PROXY": url,
            "ALL_PROXY": url,
            "https_proxy": url,
            "http_proxy": url,
            "all_proxy": url,
            "NO_PROXY": "127.0.0.1,localhost,::1",
            "no_proxy": "127.0.0.1,localhost,::1",
        }
    # Direct route: reqwest only honours NO_PROXY when an environment proxy
    # is configured; with only the Windows registry proxy it ignores
    # NO_PROXY.  A non-empty placeholder + NO_PROXY=* forces every request
    # direct without touching the user's system proxy settings.
    placeholder = "http://127.0.0.1:9"
    return {
        "HTTPS_PROXY": placeholder,
        "HTTP_PROXY": placeholder,
        "ALL_PROXY": placeholder,
        "https_proxy": placeholder,
        "http_proxy": placeholder,
        "all_proxy": placeholder,
        "NO_PROXY": "*",
        "no_proxy": "*",
    }
