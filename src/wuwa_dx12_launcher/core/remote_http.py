"""Small HTTP helper for the isolated WuWa launcher server.

Direct connections are tried first (the Tencent server is reachable directly
from mainland China); an environment/registry proxy is only attempted as a
fallback.  This avoids the system proxy breaking local/domestic endpoints while
still working for users who can only reach the network through a proxy.
"""

from __future__ import annotations

from typing import Any

from . import update_network


def normalize_base_url(base_url: str) -> str:
    text = str(base_url or "").strip()
    if not text:
        return ""
    if not text.endswith("/"):
        text += "/"
    return text


def request(
    method: str,
    url: str,
    *,
    data: bytes | None = None,
    json_body: Any = None,
    headers: dict[str, str] | None = None,
    timeout: tuple[float, float] = (3.5, 12.0),
    stream: bool = False,
    proxy_first: bool = False,
):
    """Issue one request, trying direct first and the system proxy on failure.

    The returned response is owned by the caller and must be closed.
    """
    import requests

    attempts: list[str | None] = [None]
    proxy = update_network.system_proxy_url()
    if proxy:
        attempts.append(proxy)
        if proxy_first:
            attempts.reverse()
    last_error: Exception | None = None
    for proxy_url in attempts:
        session = requests.Session()
        session.trust_env = False
        if proxy_url:
            session.proxies = {"http": proxy_url, "https": proxy_url}
        try:
            kwargs: dict[str, Any] = {
                "headers": dict(headers or {}),
                "timeout": timeout,
                "stream": stream,
                "allow_redirects": True,
            }
            if json_body is not None:
                kwargs["json"] = json_body
            elif data is not None:
                kwargs["data"] = data
            response = session.request(method, url, **kwargs)
            response._wuwa_session = session  # type: ignore[attr-defined]
            return response
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            try:
                session.close()
            except Exception:
                pass
            continue
    if last_error is None:
        last_error = RuntimeError("HTTP request failed")
    raise last_error


def close_response(response) -> None:
    try:
        response.close()
    except Exception:
        pass
    session = getattr(response, "_wuwa_session", None)
    if session is not None:
        try:
            session.close()
        except Exception:
            pass
