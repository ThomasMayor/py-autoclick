"""Single-instance lock tests (the exemplary test from the audit punch list).

Covers the contract:
- The first acquire returns a non-None handle.
- A second acquire while the first is still held returns None.
- Releasing (closing the file / process death) frees the lock.
- ``signal_existing_instance`` returns False when no socket exists, and
  delivers a focus request to a running server otherwise.
- A client that connects and never writes does not block later requests.
- Cleanup is idempotent.

The POSIX branch (fcntl + AF_UNIX) runs on Linux and macOS. The Windows branch
(msvcrt + loopback TCP) is not exercised here: it has never been run.
"""

from __future__ import annotations

import multiprocessing
import socket
import sys
import tempfile
import threading
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest

from pyautoclick.core.single_instance import (
    acquire_single_instance_lock,
    cleanup_socket,
    signal_existing_instance,
    start_focus_server,
)

if TYPE_CHECKING:
    from multiprocessing.synchronize import Event

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX branch (fcntl, AF_UNIX)")


def test_acquire_lock_returns_handle_when_free(tmp_config_dir: Path) -> None:
    handle = acquire_single_instance_lock()
    assert handle is not None
    assert (tmp_config_dir / "app.lock").exists()
    handle.close()


def test_acquire_lock_returns_none_when_already_held(tmp_config_dir: Path) -> None:
    first = acquire_single_instance_lock()
    assert first is not None
    try:
        second = acquire_single_instance_lock()
        assert second is None, "second acquire should fail while first holds the lock"
    finally:
        first.close()


def test_lock_released_when_handle_closed(tmp_config_dir: Path) -> None:
    first = acquire_single_instance_lock()
    assert first is not None
    first.close()
    second = acquire_single_instance_lock()
    assert second is not None, "lock should be free after handle close"
    second.close()


CHILD_TIMEOUT_S = 10.0


def _hold_lock_subprocess(lock_path_str: str, locked: Event, release: Event) -> None:
    """Child process: take the lock, signal it, hold it until told to release."""
    # Re-patch paths in the child since fixtures don't carry over.
    from unittest.mock import patch

    from pyautoclick.core import single_instance as si

    lock_path = Path(lock_path_str)
    with (
        patch.object(si, "LOCK_FILE", lock_path),
        patch.object(si, "CONFIG_DIR", lock_path.parent),
    ):
        h = si.acquire_single_instance_lock()
        if h is None:
            raise SystemExit(1)
        locked.set()
        release.wait(CHILD_TIMEOUT_S)
        h.close()


def test_lock_blocks_other_process(tmp_config_dir: Path) -> None:
    """The lock is OS-level; another process must observe it as held.

    Synchronized with events, not sleeps: child start-up time depends on the
    start method (``fork`` ~4 ms, ``forkserver`` — the Linux default since
    Python 3.14 — and ``spawn`` ~40 ms plus re-imports).
    """
    lock_path = tmp_config_dir / "app.lock"
    locked = multiprocessing.Event()
    release = multiprocessing.Event()

    p = multiprocessing.Process(
        target=_hold_lock_subprocess,
        args=(str(lock_path), locked, release),
    )
    p.start()
    try:
        assert locked.wait(CHILD_TIMEOUT_S), "child process failed to take the lock"
        handle = acquire_single_instance_lock()
        if handle is not None:
            handle.close()
        assert handle is None, "other process holds the lock"
    finally:
        release.set()
        p.join(timeout=CHILD_TIMEOUT_S)
    assert p.exitcode == 0, f"child process exited with {p.exitcode}"


def test_signal_existing_returns_false_when_no_socket(tmp_config_dir: Path) -> None:
    # Socket file does not exist; no instance to signal.
    assert signal_existing_instance() is False


def test_cleanup_socket_idempotent(tmp_config_dir: Path) -> None:
    # First call: nothing to clean, should not raise.
    cleanup_socket()
    # Create a fake socket file then clean
    sock = tmp_config_dir / "app.sock"
    sock.write_text("")
    cleanup_socket()
    assert not sock.exists()
    # Second call: gone but no raise.
    cleanup_socket()


@pytest.fixture
def short_socket(tmp_config_dir: Path):
    """AF_UNIX paths are limited to ~104 bytes on macOS; pytest's tmp_path is longer."""
    with tempfile.TemporaryDirectory(prefix="pac", dir="/tmp") as d:
        sock = Path(d) / "app.sock"
        with patch("pyautoclick.core.single_instance.SOCKET_FILE", sock):
            yield sock


def test_focus_request_reaches_the_running_instance(short_socket: Path) -> None:
    focused = threading.Event()
    srv = start_focus_server(focused.set)
    assert srv is not None, "the focus server must start"
    try:
        delivered = signal_existing_instance()
        got = focused.wait(5)
    finally:
        srv.close()

    assert delivered is True, "the second launch must report delivery"
    assert got, "the running instance must receive the focus request"


def test_silent_client_does_not_block_later_requests(short_socket: Path) -> None:
    focused = threading.Event()
    srv = start_focus_server(focused.set)
    assert srv is not None, "the focus server must start"
    idle = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        idle.connect(str(short_socket))
        assert focused.wait(5), "the idle connection is served after the receive timeout"
        focused.clear()
        assert signal_existing_instance() is True, "a real request is still accepted"
        got = focused.wait(5)
    finally:
        idle.close()
        srv.close()

    assert got, "a silent client must not stall the focus server"


def test_stale_socket_file_is_replaced(short_socket: Path) -> None:
    """A socket file left by a crashed instance must not prevent the server from binding."""
    short_socket.write_text("")
    focused = threading.Event()
    srv = start_focus_server(focused.set)
    try:
        assert srv is not None, "a stale socket file must be replaced"
        assert signal_existing_instance() is True, "the new server must answer"
        assert focused.wait(5), "focus request must arrive"
    finally:
        if srv is not None:
            srv.close()


def test_read_only_lock_file_still_locks(tmp_config_dir: Path) -> None:
    """A lock file left root-owned (sudo run) must not disable the single-instance check."""
    lock = tmp_config_dir / "app.lock"
    lock.write_text("")
    lock.chmod(0o444)
    try:
        first = acquire_single_instance_lock()
        assert first is not None, "flock works on a read-only descriptor"
        try:
            assert acquire_single_instance_lock() is None, "the lock must still be exclusive"
        finally:
            first.close()
    finally:
        lock.chmod(0o644)


def test_lock_error_other_than_contention_propagates(tmp_config_dir: Path) -> None:
    """ENOLCK & co. must not be mistaken for "another instance is running"."""
    import errno

    with patch("fcntl.flock", side_effect=OSError(errno.ENOLCK, "no locks available")):
        with pytest.raises(OSError):
            acquire_single_instance_lock()
