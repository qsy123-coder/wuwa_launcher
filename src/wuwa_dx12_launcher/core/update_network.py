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

import hashlib
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Sequence
from urllib.parse import urlsplit

MIRROR_INDEX_URL = (
    "https://dl.tonewright.dev/tonewright/overtone-releases/"
    "releases/latest/download/index.toml"
)
PROBE_ENDPOINTS: tuple[str, ...] = (
    MIRROR_INDEX_URL,
    "https://api.github.com/repos/tonewright/overtone-releases/releases?per_page=1",
    "https://github.com/tonewright/overtone-releases",
)
PROBE_TIMEOUT = 3.0
_PROXY_GRACE_S = 0.6
_FORCE_FRESH_S = 2.0

_CACHE_LOCK = threading.Lock()
_PROBE_LOCK = threading.Lock()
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
    with _PROBE_LOCK:
        with _CACHE_LOCK:
            cached = _CACHED_ROUTE
            if cached is not None:
                if not force:
                    return cached
                if time.time() - cached.checked_at < _FORCE_FRESH_S:
                    return cached
        return _choose_network_route_locked(
            timeout=timeout, proxy_url=proxy_url, probe=probe
        )


def _choose_network_route_locked(
    *,
    timeout: float = PROBE_TIMEOUT,
    proxy_url: str | None = None,
    probe: Callable[..., tuple[bool, str]] | None = None,
) -> NetworkRoute:
    global _CACHED_ROUTE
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


def _version_tuple(value: str) -> tuple[int, ...]:
    import re

    parts = [int(x) for x in re.findall(r"\d+", str(value or ""))]
    while parts and parts[-1] == 0:
        parts.pop()
    return tuple(parts)


def is_newer_version(latest: str, current: str) -> bool:
    left = _version_tuple(latest)
    right = _version_tuple(current)
    if not left:
        return False
    if not right:
        return True
    return left > right


def _index_toml_text(index_text: str) -> str:
    """Strip the detached signature line some ``kept.toml`` copies carry.

    Timbre's ``%APPDATA%/com.timbre.app/releases/kept.toml`` starts with a
    128-hex signature line before ``format = 1``; the CDN ``index.toml`` does
    not.  ``tomllib`` rejects that prefix, which silently disabled runtime
    version detection and payload repair.  Plain fetched indexes pass through
    unchanged.
    """
    text = str(index_text or "").lstrip("﻿")
    lines = text.splitlines(keepends=True)
    while lines:
        first = lines[0].strip()
        if first and re.fullmatch(r"[0-9a-fA-F]{64,}", first):
            lines.pop(0)
            continue
        break
    return "".join(lines)


def parse_latest_products(index_text: str) -> dict[str, str]:
    """Return ``{product: newest_version}`` from the official release index."""
    try:
        import tomllib
    except Exception:  # pragma: no cover - Python 3.12+ always has tomllib
        return {}
    try:
        data = tomllib.loads(_index_toml_text(index_text))
    except Exception:
        return {}
    releases = data.get("release")
    if not isinstance(releases, list):
        return {}
    latest: dict[str, str] = {}
    for item in releases:
        if not isinstance(item, dict):
            continue
        product = str(item.get("product") or "").strip()
        version = str(item.get("version") or "").strip()
        if not product or not version:
            continue
        previous = latest.get(product)
        if previous is None or _version_tuple(version) > _version_tuple(previous):
            latest[product] = version
    return latest


def mirror_url_for(url: str) -> str:
    """Map a GitHub release download URL to the official mirror path."""
    text = str(url or "").strip()
    prefix = "https://github.com/"
    if text.startswith(prefix):
        return "https://dl.tonewright.dev/" + text[len(prefix):]
    return text


def sha256_file(path: str | os.PathLike[str]) -> str:
    import hashlib

    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _runtime_releases(index_text: str) -> list[dict[str, Any]]:
    try:
        import tomllib
    except Exception:  # pragma: no cover
        return []
    try:
        data = tomllib.loads(_index_toml_text(index_text))
    except Exception:
        return []
    releases = data.get("release")
    if not isinstance(releases, list):
        return []
    out: list[dict[str, Any]] = []
    for item in releases:
        if not isinstance(item, dict):
            continue
        if str(item.get("product") or "") != "runtime":
            continue
        out.append(item)
    return out


RUNTIME_VERSION_FILES = (
    "overtone-dxgi.dll",
    "overtone-d3d12-runtime.dll",
)


def identify_runtime_version(
    index_text: str,
    dxgi_sha256: str,
    *,
    filename: str = "overtone-dxgi.dll",
) -> str:
    """Match a local runtime file hash to its release version.

    ``filename`` selects which runtime asset's hash is being matched.  Overtone
    26.1231+ also ships ``overtone-d3d12-runtime.dll`` and deploys it as
    ``d3d12.dll``; older releases used ``overtone-dxgi.dll`` as the host.
    Release files can be duplicated across two releases (e.g. an unchanged
    compiler or wrapper), so the newest matching release wins.
    """
    target = str(dxgi_sha256 or "").lower().strip()
    if not target:
        return ""
    best = ""
    for rel in _runtime_releases(index_text):
        files = rel.get("file")
        if not isinstance(files, list):
            continue
        for entry in files:
            if not isinstance(entry, dict):
                continue
            if str(entry.get("name") or "") != filename:
                continue
            if str(entry.get("sha256") or "").lower() != target:
                continue
            version = str(rel.get("version") or "")
            if version and (not best or is_newer_version(version, best)):
                best = version
    return best


def identify_runtime_version_from_files(
    index_text: str, fingerprints: dict[str, str]
) -> str:
    """Match local ``{release file name: sha256}`` pairs to a release version."""
    best = ""
    for filename, digest in (fingerprints or {}).items():
        version = identify_runtime_version(
            index_text, digest, filename=str(filename)
        )
        if version and (not best or is_newer_version(version, best)):
            best = version
    return best


def read_runtime_changes_version(path: str | os.PathLike[str]) -> str:
    """Read ``version`` from a runtime ``changes.toml``, or return ``""``.

    Overtone 26.1231+ moves the downloaded runtime DLLs out of
    ``%APPDATA%/Overtone/payload`` after deploying them.  ``changes.toml``
    stays behind with the installed runtime's version, which gives the update
    check a reliable local version after the binaries have moved.
    """
    import re

    target = Path(path)
    try:
        text = target.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    if 'product = "runtime"' not in text and "product = 'runtime'" not in text:
        return ""
    match = re.search(
        r'(?m)^\s*version\s*=\s*["\']([0-9]+(?:\.[0-9]+)+)["\']',
        text,
    )
    return match.group(1) if match else ""


def find_runtime_release(
    index_text: str, version: str = ""
) -> dict[str, Any] | None:
    """Return the runtime release (latest or *version*) with its file list."""
    releases = _runtime_releases(index_text)
    if not releases:
        return None
    picked: dict[str, Any] | None = None
    if version:
        wanted = str(version).strip()
        for rel in releases:
            if str(rel.get("version") or "").strip() == wanted:
                picked = rel
                break
    else:
        picked = max(
            releases,
            key=lambda rel: _version_tuple(str(rel.get("version") or "")),
        )
    if picked is None:
        return None
    files: list[dict[str, Any]] = []
    for entry in picked.get("file") or []:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name") or "").strip()
        url = str(entry.get("url") or "").strip()
        if not name or not url:
            continue
        files.append(
            {
                "name": name,
                "url": url,
                "sha256": str(entry.get("sha256") or "").lower(),
                "size": int(entry.get("size") or 0),
            }
        )
    return {
        "version": str(picked.get("version") or ""),
        "files": files,
    }


def find_timbre_installer(
    index_text: str, version: str = ""
) -> dict[str, Any] | None:
    """Return the Windows setup asset for the latest (or given) Timbre release."""
    try:
        import tomllib
    except Exception:  # pragma: no cover
        return None
    try:
        data = tomllib.loads(_index_toml_text(index_text))
    except Exception:
        return None
    releases = data.get("release")
    if not isinstance(releases, list):
        return None
    candidates: list[dict[str, Any]] = []
    for item in releases:
        if not isinstance(item, dict):
            continue
        if str(item.get("product") or "") != "timbre":
            continue
        rel_version = str(item.get("version") or "").strip()
        if version and rel_version != str(version).strip():
            continue
        files = item.get("file")
        if not isinstance(files, list):
            continue
        for entry in files:
            if not isinstance(entry, dict):
                continue
            name = str(entry.get("name") or "")
            lower = name.lower()
            if not lower.endswith(".exe"):
                continue
            if "setup" not in lower and "installer" not in lower:
                continue
            url = str(entry.get("url") or "").strip()
            if not url:
                continue
            candidates.append(
                {
                    "name": name,
                    "url": url,
                    "sha256": str(entry.get("sha256") or "").lower(),
                    "size": int(entry.get("size") or 0),
                    "version": rel_version,
                }
            )
    if not candidates:
        return None
    if version:
        return candidates[0]
    # Pick the newest version, then an x64 setup if available.
    def key(entry: dict[str, Any]) -> tuple:
        return (
            _version_tuple(str(entry.get("version") or "")),
            "x64" in str(entry.get("name") or "").lower(),
            "amd64" in str(entry.get("name") or "").lower(),
        )

    return max(candidates, key=key)


def download_file(
    url: str,
    destination: str | os.PathLike[str],
    *,
    sha256: str = "",
    size: int = 0,
    route: NetworkRoute | None = None,
    timeout: float = 900.0,
    chunk_size: int = 1024 * 1024,
    progress: Callable[[int, int], None] | None = None,
) -> str:
    """Download *url* to *destination*, preferring the official mirror.

    Large files are fetched in ranged chunks so a stalled connection does not
    discard the whole download; progress is reported while bytes stream in
    (throttled), not just after a whole chunk has finished.  Verifies SHA-256
    when provided.  Returns a description of the URL/route that succeeded.
    """
    import hashlib

    try:
        import requests
    except Exception as exc:  # pragma: no cover
        raise RuntimeError(f"requests 不可用：{exc}") from exc
    dest = Path(destination)
    dest.parent.mkdir(parents=True, exist_ok=True)
    route = route or choose_network_route()
    expected = str(sha256 or "").lower()
    total_size = int(size or 0)
    urls: list[str] = []
    mirror = mirror_url_for(url)
    mirror_query = (
        mirror + ("&download=1" if "?" in mirror else "?download=1")
        if mirror
        else ""
    )
    for candidate in (mirror, mirror_query, url):
        if candidate and candidate not in urls:
            urls.append(candidate)
    routes: list[tuple[str, str | None]] = []
    if route.ok and route.route == "proxy" and route.proxy:
        routes.append(("proxy", route.proxy))
    routes.append(("direct", None))
    if route.proxy and all(proxy != route.proxy for _label, proxy in routes):
        routes.append(("proxy", route.proxy))

    def _report(done: int, total: int) -> None:
        if progress is None:
            return
        try:
            progress(int(done), int(total))
        except Exception:
            pass

    errors: list[str] = []
    for target_url in urls:
        # Mirror URLs prefer direct only when the preflight proved direct
        # works; otherwise a working user proxy is tried first and direct is
        # the fallback.  First-chunk stalls switch routes immediately below.
        target_routes = list(routes)
        if "dl.tonewright.dev" in target_url and route.direct_ok:
            target_routes.sort(key=lambda item: 0 if item[0] == "direct" else 1)
        for label, proxy_url in target_routes:
            session = requests.Session()
            session.trust_env = False
            session.proxies = (
                {"http": proxy_url, "https": proxy_url} if proxy_url else {}
            )
            digest = hashlib.sha256()
            received = 0
            temp = dest.with_name(dest.name + ".part")
            try:
                started = time.monotonic()
                last_report = 0.0

                def report_throttled(done: int) -> None:
                    nonlocal last_report
                    now = time.monotonic()
                    if done >= total_size > 0 or now - last_report >= 0.12:
                        last_report = now
                        _report(done, total_size)

                with open(temp, "wb") as handle:
                    offset = 0
                    ranged = bool(total_size > 0)
                    while True:
                        if time.monotonic() - started > float(timeout):
                            raise RuntimeError("下载超时")
                        headers = {
                            "User-Agent": "WuWaLauncher/update-download",
                        }
                        if ranged:
                            end = min(total_size - 1, offset + chunk_size - 1)
                            headers["Range"] = f"bytes={offset}-{end}"
                        last_chunk_error: Exception | None = None
                        for attempt in range(4):
                            try:
                                with session.get(
                                    target_url,
                                    timeout=(5.0, 12.0),
                                    stream=True,
                                    headers=headers,
                                ) as response:
                                    code = int(response.status_code)
                                    if offset == 0 and code == 200:
                                        ranged = False
                                    elif code not in (200, 206):
                                        raise RuntimeError(f"HTTP {code}")
                                    if ranged:
                                        expected_len = min(
                                            chunk_size, total_size - offset
                                        )
                                        buffer = bytearray()
                                        for piece in response.iter_content(
                                            64 * 1024
                                        ):
                                            if not piece:
                                                continue
                                            buffer.extend(piece)
                                            report_throttled(
                                                min(
                                                    received + len(buffer),
                                                    total_size,
                                                )
                                            )
                                            if len(buffer) >= expected_len:
                                                break
                                        data = bytes(buffer)
                                        if len(data) != expected_len:
                                            raise RuntimeError(
                                                f"区间大小不匹配 {len(data)} != {expected_len}"
                                            )
                                        handle.write(data)
                                        digest.update(data)
                                        received += len(data)
                                        offset += len(data)
                                        report_throttled(received)
                                    else:
                                        for piece in response.iter_content(
                                            64 * 1024
                                        ):
                                            if not piece:
                                                continue
                                            handle.write(piece)
                                            digest.update(piece)
                                            received += len(piece)
                                            report_throttled(received)
                                last_chunk_error = None
                                break
                            except Exception as exc:  # noqa: BLE001
                                last_chunk_error = exc
                                if not ranged:
                                    # Streamed without ranges: partial bytes
                                    # cannot be rolled back safely.
                                    raise
                                if offset == 0 and received == 0:
                                    # This route stalled before any byte:
                                    # fail over to the next route promptly.
                                    break
                                # No partial bytes were committed for this
                                # ranged chunk; retry the same offset.
                                if attempt < 3:
                                    time.sleep(0.5)
                        if last_chunk_error is not None:
                            raise last_chunk_error
                        if not ranged:
                            break
                        if offset >= total_size:
                            break
                got = digest.hexdigest().lower()
                if total_size and received != total_size:
                    raise RuntimeError(
                        f"大小不匹配（{received} != {total_size}）"
                    )
                if expected and got != expected:
                    raise RuntimeError(
                        f"SHA-256 不匹配（{got[:12]} != {expected[:12]}）"
                    )
                temp.replace(dest)
                _report(total_size or received, total_size or received)
                return (
                    f"{target_url} via {label} ({received} bytes, "
                    f"{time.monotonic() - started:.1f}s)"
                )
            except Exception as exc:  # noqa: BLE001
                errors.append(
                    f"{target_url} via {label}: "
                    f"{type(exc).__name__}: {str(exc)[:120]}"
                )
                try:
                    if temp.exists():
                        temp.unlink()
                except OSError:
                    pass
    raise RuntimeError("; ".join(errors[-4:]) or "下载失败")


# Official index.toml.sig for sequence 72. Older launchers saved the body
# alone (sometimes with Windows newlines). Restore only this exact release.
_INDEX_SIGNATURES = {
    "71922cb9c6e193afb8eb8383a2d8b864598adc2c3dbd199095e4eee2bb6063ed": (
        b"2d0bea49338e627cd1b08c3b9133b4368a94e084552df3898ce847dbe537a811"
        b"6825c53e8469de9e8c509661478e21bf700958ad2ece224596aa0d0b632a8f0b"
    ),
}


def restore_known_index(raw: bytes) -> bytes | None:
    """Reassemble the exact official bytes. Timbre verifies the signature."""
    body = raw.removeprefix(b"\xef\xbb\xbf").replace(b"\r\n", b"\n")
    first, _, rest = body.partition(b"\n")
    if re.fullmatch(rb"[a-fA-F0-9]{128}", first):
        body = rest
    sig = _INDEX_SIGNATURES.get(hashlib.sha256(body).hexdigest())
    return sig + b"\n" + body if sig else None


def fetch_release_index(
    route: NetworkRoute | None = None,
    *,
    timeout: float = 8.0,
    signed: bool = False,
) -> tuple[str | None, str]:
    """Fetch the tiny official release index from the mirror CDN.

    Tries the selected route first, then the other route if it fails, so
    users with or without a proxy can still detect updates without touching
    GitHub.  Returns ``(text, detail)``; ``text`` is ``None`` on failure.
    """
    try:
        import requests
    except Exception as exc:  # pragma: no cover
        return None, f"requests 不可用：{exc}"
    route = route or choose_network_route()
    candidates: list[tuple[str, str | None]] = []
    if route.ok and route.route == "proxy" and route.proxy:
        candidates.append(("proxy", route.proxy))
    candidates.append(("direct", None))
    if route.ok and route.route == "proxy" and route.proxy:
        pass
    elif route.proxy:
        candidates.append(("proxy", route.proxy))
    seen = set()
    last_error = ""
    for label, proxy_url in candidates:
        key = (label, proxy_url)
        if key in seen:
            continue
        seen.add(key)
        session = requests.Session()
        session.trust_env = False
        session.proxies = (
            {"http": proxy_url, "https": proxy_url} if proxy_url else {}
        )
        started = time.monotonic()
        try:
            response = session.get(
                MIRROR_INDEX_URL,
                timeout=(3.0, max(2.0, float(timeout))),
                headers={"User-Agent": "WuWaLauncher/update-index"},
            )
            if response.status_code == 200 and response.content:
                if signed:
                    # Fetch both assets through the same TLS-verified route.
                    # Keep the exact body; response.text may guess a code page.
                    body = response.content
                    package = restore_known_index(body)
                    if package is None:
                        sig = session.get(
                            MIRROR_INDEX_URL + ".sig",
                            timeout=(3.0, max(2.0, float(timeout))),
                            headers={"User-Agent": "WuWaLauncher/update-index"},
                        )
                        signature = sig.content.strip()
                        if sig.status_code != 200 or not re.fullmatch(
                            rb"[0-9a-fA-F]{128}", signature
                        ):
                            raise ValueError("官方发布索引签名缺失或格式错误")
                        package = signature + b"\n" + body
                    return package.decode("utf-8"), f"{label} HTTP 200 (index + sig)"
                detail = (
                    f"{label} HTTP 200 ({len(response.content)} bytes, "
                    f"{time.monotonic() - started:.1f}s)"
                )
                return response.text, detail
            last_error = f"{label}: HTTP {response.status_code}"
        except Exception as exc:  # noqa: BLE001
            last_error = f"{label}: {type(exc).__name__}: {str(exc)[:120]}"
    return None, last_error or "unreachable"
