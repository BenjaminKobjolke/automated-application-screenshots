"""Integration tests for DemoServer over a real localhost socket."""

import base64
import os
import socket
import threading
import time

import pytest

from screenshot_tool.demo_server import DemoServer


def client_thread(port: int, lines: list[bytes]) -> threading.Thread:
    def run() -> None:
        with socket.create_connection(("127.0.0.1", port), timeout=5) as conn:
            for line in lines:
                conn.sendall(line)
                time.sleep(0.02)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread


def test_server_receives_typed_events():
    server = DemoServer()
    thread = client_thread(
        server.port,
        [
            b'{"event": "demo_started", "demo": 1, "hwnd": 4242}\n',
            b"this is garbage\n",
            b'{"event": "screenshot", "name": "shot-a"}\n',
            b'{"event": "demo_ended", "demo": 1}\n',
        ],
    )
    try:
        assert server.accept(timeout=5)

        started = server.next_event(timeout=5)
        assert started is not None and started.event == "demo_started" and started.demo == 1
        assert started.hwnd == 4242

        # Garbage line is logged and skipped, next real event comes through
        shot = server.next_event(timeout=5)
        assert shot is not None and shot.event == "screenshot" and shot.name == "shot-a"

        ended = server.next_event(timeout=5)
        assert ended is not None and ended.event == "demo_ended"
    finally:
        thread.join(timeout=5)
        server.close()


def test_server_receives_uploaded_png_still():
    png = os.urandom(8192)
    encoded_png = base64.b64encode(png).decode("ascii")
    server = DemoServer()
    thread = client_thread(
        server.port,
        [
            b'{"event":"demo_started","demo":1,"hwnd":4242}\n',
            (
                '{"event":"screenshot","name":"uploaded","png":"'
                + encoded_png
                + '"}\n'
            ).encode(),
            b'{"event":"demo_ended","demo":1}\n',
        ],
    )
    try:
        assert server.accept(timeout=5)
        started = server.next_event(timeout=5)
        assert started is not None and started.event == "demo_started"
        screenshot = server.next_event(timeout=5)
        assert screenshot is not None and screenshot.event == "screenshot"
        assert screenshot.name == "uploaded"
        assert screenshot.png == png
        ended = server.next_event(timeout=5)
        assert ended is not None and ended.event == "demo_ended"
    finally:
        thread.join(timeout=5)
        server.close()


def test_accept_times_out_without_client():
    server = DemoServer()
    try:
        assert not server.accept(timeout=0.2)
        with pytest.raises(ConnectionError, match="no app connection"):
            server.send({"command": "list_screens"})
    finally:
        server.close()


def test_next_event_times_out_on_silence():
    server = DemoServer()
    conn = socket.create_connection(("127.0.0.1", server.port), timeout=5)
    try:
        assert server.accept(timeout=5)
        assert server.next_event(timeout=0.2) is None
    finally:
        conn.close()
        server.close()


def test_accept_can_keep_a_held_connection_until_another_arrives() -> None:
    server = DemoServer()
    try:
        with socket.create_connection(("127.0.0.1", server.port), timeout=1) as app:
            assert server.accept(timeout=1)
            assert not server.accept(timeout=0.02, keep_on_timeout=True)
            app.sendall(b'{"event":"screens","screens":[]}\n')
            event = server.next_event(1)
            assert event is not None and event.event == "screens"
    finally:
        server.close()


def test_send_uses_finite_timeout_on_accepted_connection():
    server = DemoServer()
    client = socket.create_connection(("127.0.0.1", server.port), timeout=5)
    try:
        assert server.accept(timeout=5)

        server.send({"command": "list_screens"})

        assert server._conn is not None
        assert server._conn.gettimeout() is not None
        assert client.recv(1024) == b'{"command": "list_screens"}\n'
    finally:
        client.close()
        server.close()


def test_reaccept_clears_previous_connection_and_partial_buffer():
    server = DemoServer()
    first = socket.create_connection(("127.0.0.1", server.port), timeout=5)
    second = None
    try:
        assert server.accept(timeout=5)
        first.sendall(b'{"event":"demo_started",')
        assert server.next_event(timeout=0.1) is None
        first.close()

        second = socket.create_connection(("127.0.0.1", server.port), timeout=5)
        second.sendall(b'{"event":"screenshot","name":"after-restart"}\n')
        assert server.accept(timeout=5)
        event = server.next_event(timeout=5)
        assert event is not None
        assert event.event == "screenshot"
        assert event.name == "after-restart"
    finally:
        first.close()
        if second is not None:
            second.close()
        server.close()
