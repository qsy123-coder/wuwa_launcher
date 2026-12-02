from __future__ import annotations

import base64
import hashlib
import json
import socket
import struct
import threading
import time
import unittest

from wuwa_dx12_launcher.core import timbre_cdp


def _accept_key(key: str) -> str:
    digest = hashlib.sha1(
        (key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode("ascii")
    ).digest()
    return base64.b64encode(digest).decode("ascii")


def _read_exact(conn: socket.socket, count: int) -> bytes:
    data = b""
    while len(data) < count:
        chunk = conn.recv(count - len(data))
        if not chunk:
            raise OSError("closed")
        data += chunk
    return data


def _read_frame(conn: socket.socket) -> str:
    first, second = _read_exact(conn, 2)
    length = second & 0x7F
    if length == 126:
        length = struct.unpack(">H", _read_exact(conn, 2))[0]
    elif length == 127:
        length = struct.unpack(">Q", _read_exact(conn, 8))[0]
    mask = _read_exact(conn, 4) if second & 0x80 else None
    payload = _read_exact(conn, length)
    if mask:
        payload = bytes(
            byte ^ mask[index & 3] for index, byte in enumerate(payload)
        )
    return payload.decode("utf-8")


def _send_frame(conn: socket.socket, text: str) -> None:
    data = text.encode("utf-8")
    header = bytearray([0x81])
    if len(data) < 126:
        header.append(len(data))
    elif len(data) < 65536:
        header.append(126)
        header += struct.pack(">H", len(data))
    else:
        header.append(127)
        header += struct.pack(">Q", len(data))
    conn.sendall(bytes(header) + data)


class _EchoServer(threading.Thread):
    def __init__(self) -> None:
        super().__init__(daemon=True)
        self.listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(1)
        self.port = int(self.listener.getsockname()[1])
        self.received: list[str] = []
        self.error: Exception | None = None

    def run(self) -> None:
        try:
            conn, _ = self.listener.accept()
            with conn:
                request = b""
                while b"\r\n\r\n" not in request:
                    chunk = conn.recv(4096)
                    if not chunk:
                        return
                    request += chunk
                key = ""
                for line in request.decode("latin-1").split("\r\n"):
                    if line.lower().startswith("sec-websocket-key:"):
                        key = line.split(":", 1)[1].strip()
                response = (
                    "HTTP/1.1 101 Switching Protocols\r\n"
                    "Upgrade: websocket\r\n"
                    "Connection: Upgrade\r\n"
                    f"Sec-WebSocket-Accept: {_accept_key(key)}\r\n\r\n"
                )
                conn.sendall(response.encode("ascii"))
                for _ in range(2):
                    self.received.append(_read_frame(conn))
                _send_frame(conn, json.dumps({"id": 1, "result": {}}))
        except Exception as exc:  # pragma: no cover - surfaced by the test
            self.error = exc
        finally:
            self.listener.close()


class WebSocketTests(unittest.TestCase):
    def test_handshake_and_text_frames(self) -> None:
        server = _EchoServer()
        server.start()
        ws = timbre_cdp._WebSocket(
            f"ws://127.0.0.1:{server.port}/devtools/page/test", timeout=5
        )
        try:
            ws.send_text("hello")
            ws.send_text('{"id":1}')
            reply = json.loads(ws.recv_text())
        finally:
            ws.close()
            server.join(2)
        self.assertEqual(server.received, ["hello", '{"id":1}'])
        self.assertEqual(reply["id"], 1)
        self.assertIsNone(server.error)


class PortTests(unittest.TestCase):
    def test_free_port_is_bindable(self) -> None:
        port = timbre_cdp.free_port()
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind(("127.0.0.1", port))

    def test_describe_library_without_a_page_returns_none(self) -> None:
        port = timbre_cdp.free_port()
        started = time.monotonic()
        self.assertIsNone(timbre_cdp.describe_library(port, timeout=0.4))
        self.assertLess(time.monotonic() - started, 5.0)
