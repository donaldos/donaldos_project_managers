"""포트를 누가 쓰는지 판별 — 실제 로컬 HTTP 서버(임시 포트)로 확인한다."""

from __future__ import annotations

import json
import socket
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from dpm.adapters.system import probe_port

HOST = "127.0.0.1"


def serve(body: bytes, status: int = 200) -> Iterator[int]:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args: object) -> None:
            pass

    server = ThreadingHTTPServer((HOST, 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture
def dpm_like() -> Iterator[int]:
    yield from serve(json.dumps({"app": "dpm", "status": "ok", "version": "x"}).encode())


@pytest.fixture
def other_json() -> Iterator[int]:
    yield from serve(b'{"status": "ok"}')  # 예: 같은 포트를 쓰는 기존 대시보드


@pytest.fixture
def other_html() -> Iterator[int]:
    yield from serve(b"<html>not found</html>", status=404)


def free_port() -> int:
    with socket.socket() as s:
        s.bind((HOST, 0))
        return int(s.getsockname()[1])


def test_비어_있는_포트(dpm_like: int) -> None:
    assert probe_port(HOST, free_port()) == "free"


def test_dpm_서버(dpm_like: int) -> None:
    assert probe_port(HOST, dpm_like) == "dpm"


@pytest.mark.parametrize("fixture", ["other_json", "other_html"])
def test_다른_프로그램(fixture: str, request: pytest.FixtureRequest) -> None:
    port = request.getfixturevalue(fixture)

    assert probe_port(HOST, port) == "other"


def test_HTTP가_아닌_서버도_다른_프로그램() -> None:
    with socket.socket() as listener:
        listener.bind((HOST, 0))
        listener.listen()
        port = listener.getsockname()[1]

        assert probe_port(HOST, port, timeout=0.2) == "other"
