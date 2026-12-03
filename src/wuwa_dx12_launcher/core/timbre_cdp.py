"""Describe new Mods through Timbre's own WebView2 DevTools port.

Timbre's automatic intake stands still once the game's renderer is live: the
backend logs ``found its install`` and then waits, and the Mod never gets an
``overtone.mod.toml``.  The same backend answers its own IPC command
``describe_library`` in well under a second, and that command is not gated on
the game being closed.  This module starts nothing itself; it talks to a
Timbre that :mod:`timbre_guard` already started with
``WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS=--remote-debugging-port=<port>``.

Only loopback ``ws://`` is used, and only text frames are needed, so the small
RFC 6455 client below keeps the launcher free of a new dependency.
"""

from __future__ import annotations

import base64
import json
import os
import socket
import struct
import time
import urllib.request
from urllib.parse import urlparse

from . import startup_log

# Timbre's frontend names its game in this header; without it every command
# fails with ``GameClosed: the request names no game``.
GAME_HEADER = "timbre-game"
GAME_ID = "wuwa"

_OP_TEXT = 0x1
_OP_CLOSE = 0x8
_OP_PING = 0x9
_OP_PONG = 0xA


class CdpError(RuntimeError):
    pass


class _WebSocket:
    """Just enough RFC 6455 for the DevTools protocol on loopback."""

    def __init__(self, url: str, timeout: float = 20.0) -> None:
        parsed = urlparse(url)
        if parsed.scheme != "ws" or not parsed.hostname:
            raise CdpError(f"不支持的 DevTools 地址：{url}")
        self._sock = socket.create_connection(
            (parsed.hostname, parsed.port or 80), timeout=timeout
        )
        self._sock.settimeout(timeout)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        path = parsed.path or "/"
        if parsed.query:
            path += "?" + parsed.query
        host = parsed.hostname
        request = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{parsed.port or 80}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self._sock.sendall(request.encode("ascii"))
        buffer = b""
        while b"\r\n\r\n" not in buffer:
            chunk = self._sock.recv(4096)
            if not chunk:
                raise CdpError("DevTools 握手时连接被关闭")
            buffer += chunk
            if len(buffer) > 65536:
                raise CdpError("DevTools 握手响应过长")
        head, self._rest = buffer.split(b"\r\n\r\n", 1)
        status = head.split(b"\r\n", 1)[0]
        if b" 101 " not in status + b" ":
            raise CdpError(f"DevTools 握手失败：{status[:120]!r}")

    def close(self) -> None:
        try:
            self._sock.close()
        except OSError:
            pass

    def send_text(self, text: str) -> None:
        self._send_frame(_OP_TEXT, text.encode("utf-8"))

    def recv_text(self) -> str:
        while True:
            opcode, payload = self._read_frame()
            if opcode == _OP_CLOSE:
                raise CdpError("DevTools 关闭了连接")
            if opcode == _OP_PING:
                self._send_frame(_OP_PONG, payload)
                continue
            if opcode in (_OP_TEXT, 0x0):
                return payload.decode("utf-8", "replace")
            # Binary/pong frames carry nothing the DevTools protocol needs.
            continue

    def settimeout(self, timeout: float) -> None:
        self._sock.settimeout(timeout)

    # ------------------------------------------------------------------ frames
    def _send_frame(self, opcode: int, payload: bytes) -> None:
        header = bytearray([0x80 | opcode])
        length = len(payload)
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header += struct.pack(">H", length)
        else:
            header.append(0x80 | 127)
            header += struct.pack(">Q", length)
        mask = os.urandom(4)
        header += mask
        masked = bytes(byte ^ mask[index & 3] for index, byte in enumerate(payload))
        self._sock.sendall(bytes(header) + masked)

    def _read_exact(self, count: int) -> bytes:
        data = self._rest[:count]
        self._rest = self._rest[count:]
        while len(data) < count:
            chunk = self._sock.recv(count - len(data))
            if not chunk:
                raise CdpError("DevTools 连接提前结束")
            data += chunk
        return data

    def _read_frame(self) -> tuple[int, bytes]:
        first, second = self._read_exact(2)
        opcode = first & 0x0F
        length = second & 0x7F
        if length == 126:
            length = struct.unpack(">H", self._read_exact(2))[0]
        elif length == 127:
            length = struct.unpack(">Q", self._read_exact(8))[0]
        if length > 64 * 1024 * 1024:
            raise CdpError("DevTools 帧过大")
        masked = bool(second & 0x80)
        mask = self._read_exact(4) if masked else None
        payload = self._read_exact(length)
        if mask:
            payload = bytes(
                byte ^ mask[index & 3] for index, byte in enumerate(payload)
            )
        return opcode, payload


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _targets(port: int, timeout: float) -> list[dict]:
    url = f"http://127.0.0.1:{port}/json"
    # Never route the loopback DevTools endpoint through a system proxy.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(url, timeout=timeout) as response:
        return json.load(response)


def wait_for_page(port: int, deadline: float) -> dict | None:
    """Poll the DevTools endpoint until the app page shows up."""
    while time.time() < deadline:
        try:
            for target in _targets(port, min(2.0, max(0.2, deadline - time.time()))):
                if target.get("type") == "page" and target.get(
                    "webSocketDebuggerUrl"
                ):
                    return target
        except Exception:  # connection refused while WebView2 starts
            pass
        time.sleep(0.2)
    return None


def _expression(game: str) -> str:
    # The DevTools page exists well before the Tauri IPC is wired up.  Wait
    # for ``invoke``, and retry the JS-level ``{}`` failure (the internal
    # object was still undefined) a few times before giving up.
    return (
        "(async()=>{const sleep=(ms)=>new Promise(r=>setTimeout(r,ms));"
        "for(let i=0;i<100;i++){if(window.__TAURI_INTERNALS__&&"
        "typeof window.__TAURI_INTERNALS__.invoke==='function')break;"
        "await sleep(200);}"
        "let last='';"
        "for(let i=0;i<6;i++){try{"
        "const v=await window.__TAURI_INTERNALS__.invoke("
        + json.dumps("describe_library")
        + ",undefined,{headers:{"
        + json.dumps(GAME_HEADER)
        + ":"
        + json.dumps(game)
        + "}});return {ok:true,v:v};}"
        "catch(e){try{last=JSON.stringify(e)}catch(_){last=String(e)}"
        "if(last&&last!=='{}')return {ok:false,j:last};"
        "await sleep(400);}}"
        "return {ok:false,j:last};})()"
    )


def _evaluate(ws: _WebSocket, expression: str, deadline: float) -> dict | None:
    ws.send_text(json.dumps({"id": 1, "method": "Runtime.enable"}))
    for attempt in range(8):
        if time.time() >= deadline:
            break
        mid = 10 + attempt
        ws.send_text(
            json.dumps(
                {
                    "id": mid,
                    "method": "Runtime.evaluate",
                    "params": {
                        "expression": expression,
                        "returnByValue": True,
                        "awaitPromise": True,
                    },
                }
            )
        )
        value = None
        result: dict = {}
        while time.time() < deadline:
            ws.settimeout(max(0.2, deadline - time.time()))
            try:
                message = json.loads(ws.recv_text())
            except socket.timeout:
                return None
            if message.get("id") != mid:
                continue
            result = message.get("result") or {}
            value = (result.get("result") or {}).get("value")
            break
        if value is not None and not result.get("exceptionDetails"):
            if isinstance(value, dict):
                return value
            return {"ok": False, "j": json.dumps(result)[:400]}
        # Null value or a destroyed execution context: the page is still
        # getting ready, so ask again.
        if time.time() + 0.5 >= deadline:
            break
        time.sleep(0.5)
    return None


def describe_library(
    port: int, timeout: float = 180.0, game: str = GAME_ID
) -> dict | None:
    """Ask the running Timbre to describe the library it was given.

    Returns the command's value, e.g.
    ``{"written": 1, "already": 0, "refused": [], ...}``, or ``None`` when the
    DevTools endpoint or the command is unavailable.
    """
    deadline = time.time() + timeout
    page_started = time.monotonic()
    target = wait_for_page(port, min(deadline, time.time() + 90.0))
    if target is None:
        startup_log.log(
            "timbre-cdp: "
            f"{time.monotonic() - page_started:.1f}s 内没有 DevTools 页面 "
            f"port={port}",
            "WARNING",
        )
        return None
    startup_log.log(
        "timbre-cdp: DevTools 页面已就绪 "
        f"port={port} 用时={time.monotonic() - page_started:.2f}s"
    )
    expression = _expression(game)
    for _connection in range(4):
        if time.time() >= deadline:
            break
        try:
            ws = _WebSocket(
                target["webSocketDebuggerUrl"], timeout=min(30.0, timeout)
            )
        except (OSError, CdpError):
            time.sleep(0.5)
            continue
        try:
            # The target exists before the document's execution context is
            # ready; evaluating too early yields a null result.  A startup
            # navigation can also close the socket once, hence the retries.
            time.sleep(1.5)
            value = _evaluate(ws, expression, deadline)
            if value is not None:
                return value
        except (OSError, CdpError):
            pass
        finally:
            ws.close()
        target = wait_for_page(
            port, min(deadline, time.time() + 10.0)
        ) or target
        time.sleep(0.5)
    return None
