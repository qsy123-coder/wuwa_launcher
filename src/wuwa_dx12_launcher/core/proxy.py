from __future__ import annotations

import os
from typing import TYPE_CHECKING

import requests

if TYPE_CHECKING:
    from .config import ProxyConfig


def normalize_proxy_url(value: str) -> str:
    text = (value or "").strip().strip('"').strip("'")
    if not text:
        return ""
    if "://" not in text:
        text = f"http://{text}"
    return text


def parse_proxy_server(server: str) -> str:
    text = (server or "").strip()
    if not text:
        return ""
    if "=" in text:
        entries: dict[str, str] = {}
        for part in text.split(";"):
            if "=" not in part:
                continue
            key, value = part.split("=", 1)
            entries[key.strip().lower()] = value.strip()
        return normalize_proxy_url(entries.get("https") or entries.get("http") or "")
    return normalize_proxy_url(text)


def _system_proxy_url() -> str:
    if os.name != "nt":
        return ""
    try:
        import winreg
    except ImportError:
        return ""
    try:
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Internet Settings",
        )
    except OSError:
        return ""
    try:
        enabled, _ = winreg.QueryValueEx(key, "ProxyEnable")
        server, _ = winreg.QueryValueEx(key, "ProxyServer")
    except OSError:
        return ""
    finally:
        key.Close()
    if not enabled:
        return ""
    return parse_proxy_server(str(server))


def resolve_proxy(config: "ProxyConfig | None") -> dict[str, str] | None:
    mode = config.normalized_mode() if config else "auto"
    if mode == "direct":
        return None
    if mode == "manual":
        url = normalize_proxy_url(config.url if config else "")
        return {"http": url, "https": url} if url else None

    for name in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        value = os.environ.get(name)
        if value:
            url = normalize_proxy_url(value)
            if url:
                return {"http": url, "https": url}

    url = _system_proxy_url()
    return {"http": url, "https": url} if url else None


def make_session(config: "ProxyConfig | None") -> requests.Session:
    session = requests.Session()
    session.trust_env = False
    session.headers.update(
        {
            "User-Agent": "WuWaDX12Launcher/0.2 (+https://github.com/)",
            "Accept": "application/vnd.github+json",
        }
    )
    proxy = resolve_proxy(config)
    if proxy:
        session.proxies.update(proxy)
    return session


def describe_proxy(config: "ProxyConfig | None") -> str:
    proxy = resolve_proxy(config)
    if not proxy:
        return "直连"
    return proxy.get("https") or proxy.get("http") or "直连"


def test_connection(config: "ProxyConfig | None", timeout: float = 12.0) -> tuple[bool, str]:
    session = make_session(config)
    try:
        response = session.get("https://api.github.com/rate_limit", timeout=(5, timeout))
        if response.status_code == 200:
            return True, f"连接正常（HTTP {response.status_code}，代理：{describe_proxy(config)}）"
        return False, f"GitHub 返回 HTTP {response.status_code}（代理：{describe_proxy(config)}）"
    except requests.RequestException as exc:
        return False, f"连接失败：{exc}（代理：{describe_proxy(config)}）"
    finally:
        session.close()
