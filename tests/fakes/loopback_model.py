"""A fake model server on a real loopback socket (CHAT-OBS-11).

It answers ``POST /v1/chat/completions`` (the OpenAI-style route) and
``POST /api/chat`` (native Ollama) with one scripted failure, so a test
drives the real HTTP client: headers then silence, a stall mid-stream, a
dropped connection, HTTP 503, HTTP 500 out of memory and malformed SSE.
It listens on 127.0.0.1 only (default test runs reach loopback only) and
every stall ends when the server stops, so no thread outlives the test.
"""

from __future__ import annotations

import json
import os
import socket
import struct
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

#: The failures it can play.
SCENARIOS = ("stall_first", "stall_mid", "drop", "busy_503", "oom_500", "malformed")

#: How long "drop" waits after its first words before the reset.
DROP_AFTER_SECONDS = 0.5

OOM = "model requires more system memory (12.4 GiB) than is available (6.1 GiB)"


def _sse(delta: dict[str, Any]) -> bytes:
    event = {"choices": [{"index": 0, "delta": delta, "finish_reason": None}]}
    return f"data: {json.dumps(event)}\n\n".encode()


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    scenario: str = "stall_first"
    stop: threading.Event
    requests: int = 0


class _Handler(BaseHTTPRequestHandler):
    server: _Server  # pyright: ignore[reportIncompatibleVariableOverride]

    def log_message(self, format: str, *args: Any) -> None:
        return None

    def _stream_head(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.flush()

    def _error(self, status: int, message: str) -> None:
        body = json.dumps({"error": message}).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(length)
        self.server.requests += 1
        scenario = self.server.scenario
        stop = self.server.stop
        try:
            if scenario == "busy_503":
                self._error(503, "server busy, please try again")
            elif scenario == "oom_500":
                self._error(500, OOM)
            elif scenario == "stall_first":
                self._stream_head()
                stop.wait(30)  # headers, then nothing
            elif scenario == "stall_mid":
                self._stream_head()
                self.wfile.write(_sse({"role": "assistant", "content": "The price"}))
                self.wfile.flush()
                stop.wait(30)
            elif scenario == "drop":
                self._stream_head()
                self.wfile.write(_sse({"role": "assistant", "content": "The price"}))
                self.wfile.flush()
                # Let the client read the first words: a reset throws away
                # bytes still unread, and the test checks the partial is kept.
                stop.wait(DROP_AFTER_SECONDS)
                # a reset, not a clean end: the server died mid-answer
                linger = struct.pack("hh" if os.name == "nt" else "ii", 1, 0)
                self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, linger)
                self.connection.close()
            elif scenario == "malformed":
                self._stream_head()
                self.wfile.write(b"data: {not json at all\n\n")
                self.wfile.flush()
        except OSError:
            return  # the client left first


@contextmanager
def loopback_model(scenario: str) -> Iterator[str]:
    """Serve ``scenario`` on a free loopback port; yields the ``/v1`` base URL."""
    if scenario not in SCENARIOS:
        raise ValueError(f"unknown scenario {scenario!r}")
    server = _Server(("127.0.0.1", 0), _Handler)
    server.scenario = scenario
    server.stop = threading.Event()
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
    thread.daemon = True
    thread.start()
    try:
        host, port = server.server_address[:2]
        yield f"http://{host!s}:{port}/v1"
    finally:
        server.stop.set()
        server.shutdown()
        server.server_close()
        thread.join(5)
