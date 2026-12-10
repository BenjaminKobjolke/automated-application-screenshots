"""Small Flutter machine-protocol stand-in for live-session integration tests.

Like ``flutter run --machine``, it drops stdin lines not wrapped in ``[ ]``.
"""

from __future__ import annotations

import json
import os
import socket
import sys
import threading
import time
from pathlib import Path

from fake_flutter_app import app_reader

OUTPUT_LOCK = threading.Lock()


def emit(message: dict[str, object]) -> None:
    with OUTPUT_LOCK:
        sys.stdout.write(json.dumps([message]) + "\n")
        sys.stdout.flush()


def loopback(host: str) -> str:
    if host == "10.0.2.2":
        return "127.0.0.1"  # The emulator uses this alias to reach the host loopback.
    return host


def connect_app(host: str, port: int) -> None:
    host = loopback(host)
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        try:
            connection = socket.create_connection((host, port), timeout=1)
            connection.settimeout(None)
            threading.Thread(target=app_reader, args=(connection,), daemon=True).start()
            return
        except OSError:
            time.sleep(0.05)
    raise RuntimeError("fake app could not connect to the automation server")


def consume_early_exit() -> bool:
    """Count down FLUTTER_FAKE_EARLY_EXITS and report a DevFS disconnect while it is positive."""
    counter_path = os.environ.get("FLUTTER_FAKE_EARLY_EXITS")
    if not counter_path or not Path(counter_path).exists():
        return False
    remaining = int(Path(counter_path).read_text().strip() or "0")
    if remaining <= 0:
        return False
    Path(counter_path).write_text(str(remaining - 1))
    with OUTPUT_LOCK:
        sys.stdout.write("Error initializing DevFS: DevFSException(Service disconnected, fake)\n")
        sys.stdout.flush()
    return True


def run() -> None:
    prefix = "--dart-define=AUTOMATION_HOST="
    host_arg = next(item[len(prefix) :] for item in sys.argv if item.startswith(prefix))
    host, port_text = host_arg.rsplit(":", 1)
    port = int(port_text)
    control = Path(os.environ["FLUTTER_FAKE_CONTROL"])
    if os.environ.get("FLUTTER_FAKE_STALE_APP"):
        # Simulate a waiting app that connects just before Flutter reports its start.
        with socket.create_connection((loopback(host), port), timeout=1):
            pass
    if consume_early_exit():
        return
    emit({"event": "app.started", "params": {"appId": "fake-app"}})
    connect_app(host, port)
    for line in sys.stdin:
        stripped = line.strip()
        if not stripped.startswith("[") or not stripped.endswith("]"):
            continue
        for request in json.loads(stripped):
            method = request.get("method")
            params = request.get("params", {})
            if method == "app.restart":
                full = params.get("fullRestart") is True
                mode = control.read_text().strip() if control.exists() else ""
                if mode == "exit":
                    emit({"id": request["id"], "result": {"code": 1, "message": "process exited"}})
                    return
                if mode == "hang":
                    continue
                if mode == "compile" or (mode == "refuse_reload" and not full):
                    result = {"code": 1, "message": "fake compile error at sample.dart:7"}
                else:
                    result = {"code": 0}
                    if full:
                        connect_app(host, port)
                emit({"id": request["id"], "result": result})
            elif method == "app.stop":
                emit({"id": request["id"], "result": {"code": 0}})
                return


if __name__ == "__main__":
    run()
