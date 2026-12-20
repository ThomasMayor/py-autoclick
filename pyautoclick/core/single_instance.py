"""Single instance enforcement: cross-platform lock + IPC for focus.

Backends:
- POSIX (Linux, macOS): ``fcntl.flock`` exclusive lock + Unix-domain socket
- Windows: ``msvcrt.locking`` exclusive lock + TCP loopback socket on a
  port written next to the lock file

The public API (``acquire_single_instance_lock``, ``signal_existing_instance``,
``start_focus_server``, ``cleanup_socket``) is identical on every platform.
"""

from __future__ import annotations

import logging
import secrets
import socket
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import IO

from pyautoclick.paths import CONFIG_DIR, LOCK_FILE, SOCKET_FILE

logger = logging.getLogger(__name__)

_IPC_RECV_TIMEOUT_S = 1.0
_IPC_MESSAGE_MAX = 128
_RETRY_PAUSE_S = 0.1
_PORT_MAX = 65_535
# How long a second launch waits for an instance that holds the lock but does
# not listen yet (it is building its window).
STARTING_INSTANCE_WAIT_S = 3.0


def _port_file() -> Path:
    """Windows-only: file holding the loopback port (follows ``CONFIG_DIR``)."""
    return CONFIG_DIR / "app.port"


# ----------------------------------------------------------------------
# Lock
# ----------------------------------------------------------------------

# Note: ``sys.platform == "win32"`` is the canonical platform-narrowing
# expression. mypy on Linux treats the Windows branch as unreachable and
# skips type-checking its body — so we never need ``# type: ignore`` for
# Windows-only attributes like ``msvcrt.locking``.
if sys.platform == "win32":
    import msvcrt

    def acquire_single_instance_lock() -> IO[str] | None:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        f = open(LOCK_FILE, "w")
        try:
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            return f
        except OSError:
            f.close()
            return None
else:
    import fcntl

    def acquire_single_instance_lock() -> IO[str] | None:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        try:
            f = open(LOCK_FILE, "w")
        except PermissionError:
            # e.g. a lock file left root-owned by a run under sudo: flock works
            # on a read-only descriptor too.
            f = open(LOCK_FILE)
        try:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return f
        except BlockingIOError:
            f.close()
            return None
        except OSError:
            f.close()
            raise


# ----------------------------------------------------------------------
# IPC: focus request channel
# ----------------------------------------------------------------------


def _make_server_socket() -> tuple[socket.socket, bytes]:
    """Create the IPC server socket. Returns (sock, the message a client must send).

    The Unix socket is protected by the permissions of the config directory.
    A loopback port is open to every local process, so on Windows the message
    carries a random token written next to the port, in the user's own files.
    """
    if sys.platform == "win32":
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.bind(("127.0.0.1", 0))  # OS picks a free port
        port = srv.getsockname()[1]
        token = secrets.token_hex(16)
        _port_file().write_text(f"{port} {token}")
        return srv, _focus_message(token)

    try:
        SOCKET_FILE.unlink()
    except (FileNotFoundError, OSError):
        pass
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(str(SOCKET_FILE))
    return srv, _focus_message("")


def _focus_message(token: str) -> bytes:
    return f"focus {token}".strip().encode("ascii")


def _connect_to_existing(timeout: float = 1.0) -> tuple[socket.socket, bytes] | None:
    """Open a client socket to the running instance: (sock, message to send), or None."""
    if sys.platform == "win32":
        try:
            number, _, token = _port_file().read_text().partition(" ")
            port = int(number)
            if not 0 < port <= _PORT_MAX:
                raise ValueError(f"not a port: {port}")
            address = ("127.0.0.1", port)
            message = _focus_message(token)
        except (FileNotFoundError, OSError, ValueError):  # a damaged file included
            return None
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(timeout)
        try:
            s.connect(address)
            return s, message
        except OSError:
            s.close()
            return None

    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(str(SOCKET_FILE))
        return s, _focus_message("")
    except (FileNotFoundError, ConnectionRefusedError, OSError):
        s.close()
        return None


def signal_existing_instance(
    *, wait_s: float = 0.0, pause: Callable[[float], None] = time.sleep
) -> bool:
    """Ask the running instance to come to the foreground.

    Returns ``True`` if the request was delivered, ``False`` otherwise. With
    ``wait_s``, keeps trying for that long: an instance that is still starting
    holds the lock before its focus server listens.
    """
    deadline = time.monotonic() + wait_s
    while not _send_focus_request():
        if time.monotonic() >= deadline:
            return False
        pause(_RETRY_PAUSE_S)
    return True


def _send_focus_request() -> bool:
    connection = _connect_to_existing()
    if connection is None:
        return False
    s, message = connection
    try:
        s.send(message + b"\n")
    except OSError:
        return False
    finally:
        s.close()
    return True


def start_focus_server(on_focus_request: Callable[[], None]) -> socket.socket | None:
    """Start the IPC server. Each valid request invokes ``on_focus_request``,
    on the server thread: the callback must not wait for the UI thread."""
    try:
        srv, expected = _make_server_socket()
    except OSError:
        logger.exception("failed to bind focus IPC server")
        return None
    srv.listen(5)

    def loop() -> None:
        while True:
            try:
                conn, _ = srv.accept()
            except OSError:
                break
            # A client that connects and never writes must not stall the server.
            conn.settimeout(_IPC_RECV_TIMEOUT_S)
            try:
                received = conn.recv(_IPC_MESSAGE_MAX)
            except OSError:
                received = b""
            conn.close()
            if received.strip() != expected:
                logger.debug("ignoring a connection that sent no valid focus request")
                continue
            try:
                on_focus_request()
            except Exception:  # never let a UI callback kill the listener
                logger.exception("on_focus_request callback raised")

    threading.Thread(
        target=loop,
        name="single-instance-server",
        daemon=True,
    ).start()
    return srv


def cleanup_socket() -> None:
    """Remove the on-disk artefacts left by the IPC server."""
    if sys.platform == "win32":
        try:
            _port_file().unlink()
        except (FileNotFoundError, OSError):
            pass
        return
    try:
        SOCKET_FILE.unlink()
    except (FileNotFoundError, OSError):
        pass
