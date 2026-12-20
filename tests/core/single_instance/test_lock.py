"""Single-instance lock tests (the exemplary test from the audit punch list).

Covers the contract:
- The first acquire returns a non-None handle.
- A second acquire while the first is still held returns None.
- Releasing (closing the file / process death) frees the lock.
- ``signal_existing_instance`` returns False when no socket exists, and
  delivers a focus request to a running server otherwise.
- A client that connects and never writes, or sends anything but the focus
  message, does not block later requests and does not raise the window.
- A second launch waits for an instance that is still starting.
- Cleanup is idempotent.

Every focus server a test starts is stopped and its thread joined before the
test ends (``_RunningServer``).

The POSIX branch (fcntl + AF_UNIX) runs on Linux and macOS. Of the Windows
branch, the loopback channel and its token run here with the platform patched;
the msvcrt lock has never been run by these tests.
"""

from __future__ import annotations

import errno
import gc
import multiprocessing
import socket
import sys
import tempfile
import threading
import warnings
from collections.abc import Callable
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
    assert handle is not None, "a free lock must be granted"
    assert (tmp_config_dir / "app.lock").exists(), (
        "the lock file is created in the config directory"
    )
    handle.close()


def test_acquire_lock_returns_none_when_already_held(tmp_config_dir: Path) -> None:
    first = acquire_single_instance_lock()
    assert first is not None, "precondition: the first acquire succeeds"
    try:
        second = acquire_single_instance_lock()
        assert second is None, "second acquire should fail while first holds the lock"
    finally:
        first.close()


def test_lock_released_when_handle_closed(tmp_config_dir: Path) -> None:
    first = acquire_single_instance_lock()
    assert first is not None, "precondition: the first acquire succeeds"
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


@pytest.mark.integration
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
    assert signal_existing_instance() is False, (
        "without a socket file there is no instance to signal"
    )


def test_cleanup_socket_idempotent(tmp_config_dir: Path) -> None:
    # First call: nothing to clean, should not raise.
    cleanup_socket()
    # Create a fake socket file then clean
    sock = tmp_config_dir / "app.sock"
    sock.write_text("")
    cleanup_socket()
    assert not sock.exists(), "cleanup must remove the socket file"
    # Second call: gone but no raise.
    cleanup_socket()


@pytest.fixture
def short_socket(tmp_config_dir: Path):
    """AF_UNIX paths are limited to ~104 bytes on macOS; pytest's tmp_path is longer."""
    with tempfile.TemporaryDirectory(prefix="pac", dir="/tmp") as d:
        sock = Path(d) / "app.sock"
        with patch("pyautoclick.core.single_instance.SOCKET_FILE", sock):
            yield sock


SERVER_THREAD_NAME = "single-instance-server"
SERVER_STOP_TIMEOUT_S = 5.0


class _RunningServer:
    """A focus server and its thread, which ``start_focus_server`` does not return.

    Closing a listening socket does not wake a thread blocked in ``accept()``:
    ``close()`` first makes one last connection, so that the server thread
    comes back from ``accept()`` and finds its socket closed.
    """

    def __init__(self, on_request: Callable[[], None]) -> None:
        before = set(threading.enumerate())
        srv = start_focus_server(on_request)
        assert srv is not None, "the focus server must start"
        self.srv = srv
        self.thread = next(
            t for t in threading.enumerate() if t not in before and t.name == SERVER_THREAD_NAME
        )

    def close(self) -> None:
        with socket.socket(self.srv.family, socket.SOCK_STREAM) as waker:
            waker.connect(self.srv.getsockname())
            self.srv.close()
        self.thread.join(SERVER_STOP_TIMEOUT_S)
        assert not self.thread.is_alive(), "the focus server thread must end with its test"


def test_focus_request_reaches_the_running_instance(short_socket: Path) -> None:
    focused = threading.Event()
    server = _RunningServer(focused.set)
    try:
        delivered = signal_existing_instance()
        got = focused.wait(5)
    finally:
        server.close()

    assert delivered is True, "the second launch must report delivery"
    assert got, "the running instance must receive the focus request"


def test_stopped_server_leaves_no_thread_behind(short_socket: Path) -> None:
    server = _RunningServer(lambda: None)

    server.close()

    assert SERVER_THREAD_NAME not in [t.name for t in threading.enumerate()], (
        "no server thread may outlive the test that started it"
    )
    assert signal_existing_instance() is False, "a stopped server answers nobody"


class _FocusServer:
    """A running focus server that counts the requests it accepted."""

    def __init__(self) -> None:
        self.requests = 0
        self._accepted = threading.Semaphore(0)
        self._server = _RunningServer(self._on_request)

    def _on_request(self) -> None:
        self.requests += 1
        self._accepted.release()

    def wait_for(self, count: int) -> bool:
        return all(self._accepted.acquire(timeout=5) for _ in range(count))

    def close(self) -> None:
        self._server.close()


@pytest.mark.parametrize("payload", [b"", b"GET / HTTP/1.1\r\n\r\n", b"\x00" * 200, b"focus now\n"])
def test_only_a_focus_message_brings_the_window_forward(short_socket: Path, payload: bytes) -> None:
    """The server handles one client at a time, in order: once the two real
    requests are counted, the stranger before them has been handled too."""
    server = _FocusServer()
    stranger = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        stranger.connect(str(short_socket))
        if payload:
            stranger.sendall(payload)
        delivered = [signal_existing_instance(), signal_existing_instance()]
        served = server.wait_for(2)
    finally:
        stranger.close()
        server.close()

    assert delivered == [True, True], "a silent or foreign client must not stall the server"
    assert served, "the real requests are still served"
    assert server.requests == 2, "only the real requests may raise the window"


def test_loopback_channel_requires_the_token_of_the_port_file(tmp_config_dir: Path) -> None:
    """Windows branch (TCP on 127.0.0.1), run here with the platform patched:
    any local process can connect to the port."""
    with patch("pyautoclick.core.single_instance.sys.platform", "win32"):
        server = _FocusServer()
        try:
            port = int((tmp_config_dir / "app.port").read_text().split()[0])
            with socket.create_connection(("127.0.0.1", port), timeout=5) as stranger:
                stranger.sendall(b"focus\n")
            delivered = [signal_existing_instance(), signal_existing_instance()]
            served = server.wait_for(2)
        finally:
            server.close()
            cleanup_socket()

    assert delivered == [True, True], "the second launch reads the token from the port file"
    assert served, "requests carrying the token are accepted"
    assert server.requests == 2, "a client without the token must be ignored"
    assert not (tmp_config_dir / "app.port").exists(), "the port file is removed on exit"


def test_second_launch_waits_for_an_instance_that_is_still_starting(short_socket: Path) -> None:
    """The lock is taken before the window exists; the server starts a moment later."""
    servers: list[_FocusServer] = []

    def start_server_instead_of_waiting(_seconds: float) -> None:
        servers.append(_FocusServer())

    try:
        delivered = signal_existing_instance(wait_s=30, pause=start_server_instead_of_waiting)
        got = servers[0].wait_for(1) if servers else False
    finally:
        for server in servers:
            server.close()

    assert len(servers) == 1, "one retry is enough once the server is up"
    assert delivered is True, "the request is delivered at the retry"
    assert got, "the starting instance receives it"


def test_second_launch_gives_up_after_the_wait(tmp_config_dir: Path) -> None:
    pauses: list[float] = []
    now = [0.0]

    def pause(seconds: float) -> None:
        pauses.append(seconds)
        now[0] += seconds

    with patch("pyautoclick.core.single_instance.time.monotonic", lambda: now[0]):
        delivered = signal_existing_instance(wait_s=1.0, pause=pause)

    assert delivered is False, "no instance answers: report it"
    assert pauses, "it retried before giving up"
    assert sum(pauses) <= 1.0 + pauses[0], "it stops once the wait is over"


def test_stale_socket_file_is_replaced(short_socket: Path) -> None:
    """A socket file left by a crashed instance must not prevent the server from binding."""
    short_socket.write_text("")
    focused = threading.Event()
    server = _RunningServer(focused.set)
    try:
        delivered = signal_existing_instance()
        got = focused.wait(5)
    finally:
        server.close()

    assert delivered is True, "the new server must answer on the replaced socket file"
    assert got, "focus request must arrive"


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
    with warnings.catch_warnings():
        # The handle left open here is the subject of the next test.
        warnings.simplefilter("ignore", ResourceWarning)
        with patch("fcntl.flock", side_effect=OSError(errno.ENOLCK, "no locks available")):
            with pytest.raises(OSError) as raised:
                acquire_single_instance_lock()
        errno_seen = raised.value.errno
        del raised
        gc.collect()

    assert errno_seen == errno.ENOLCK, "the caller must see the real error"


def test_lock_file_is_closed_when_locking_fails(tmp_config_dir: Path) -> None:
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", ResourceWarning)
        with patch("fcntl.flock", side_effect=OSError(errno.ENOLCK, "no locks available")):
            with pytest.raises(OSError):
                acquire_single_instance_lock()
        gc.collect()

    unclosed = [str(w.message) for w in caught if issubclass(w.category, ResourceWarning)]
    assert unclosed == [], "the lock file must be closed before the error propagates"


def test_damaged_port_file_is_an_unreachable_instance(tmp_config_dir: Path) -> None:
    """Windows branch: a token that is not ASCII used to raise in the second launch."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        (tmp_config_dir / "app.port").write_text(f"{listener.getsockname()[1]} é", encoding="utf-8")
        with patch("pyautoclick.core.single_instance.sys.platform", "win32"):
            delivered = signal_existing_instance()

    assert delivered is False, "an unusable port file means no instance can be reached"


@pytest.mark.parametrize("content", ["70000 abcd", "-1 abcd", "0 abcd", "9" * 20 + " abcd"])
def test_port_out_of_range_is_an_unreachable_instance(tmp_config_dir: Path, content: str) -> None:
    """Windows branch: ``connect`` raises OverflowError, not OSError, for such a port."""
    (tmp_config_dir / "app.port").write_text(content, encoding="utf-8")

    with patch("pyautoclick.core.single_instance.sys.platform", "win32"):
        delivered = signal_existing_instance()

    assert delivered is False, "a port file that names no port means no instance can be reached"


def test_failing_focus_callback_does_not_end_the_server(short_socket: Path) -> None:
    served = threading.Semaphore(0)
    calls: list[int] = []

    def raise_then_serve() -> None:
        calls.append(len(calls))
        served.release()
        if len(calls) == 1:
            raise RuntimeError("window gone")

    server = _RunningServer(raise_then_serve)
    try:
        delivered = [signal_existing_instance(), signal_existing_instance()]
        both = served.acquire(timeout=5) and served.acquire(timeout=5)
    finally:
        server.close()

    assert delivered == [True, True], "both launches reached the server"
    assert both, "the server still serves after its callback raised"


def test_request_that_cannot_be_sent_is_not_reported_as_delivered(short_socket: Path) -> None:
    server = _RunningServer(lambda: None)
    try:
        with patch("socket.socket.send", side_effect=OSError("broken pipe")):
            delivered = signal_existing_instance()
    finally:
        server.close()

    assert delivered is False, "a failed send is not a delivery"
