"""A standalone connector for the detached external-attach integration tests."""

import socket
import sys
from pathlib import Path

from fake_flutter_app import app_reader


def main() -> None:
    """Mark the app ready once its socket has joined the listener backlog."""
    port, ready = sys.argv[1:]
    with socket.create_connection(("127.0.0.1", int(port)), timeout=5) as connection:
        connection.settimeout(None)
        Path(ready).touch()
        app_reader(connection)


if __name__ == "__main__":
    main()
