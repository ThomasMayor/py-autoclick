"""The entry point, ``python -m pyautoclick``, run as a real process.

``gui`` tests (opt-in, only under ``xvfb-run``, see tests/conftest.py): the
process opens the app's window and starts the real pynput listeners on the
display. Signals received while a button is held and the second launch are
covered in tests/ui/test_real_listeners_x11.py.

The process is started through a launcher that runs the package the way
``-m`` does (``runpy``) and adds one thing: a line on stderr once the Tk main
loop is entered, or a signal raised while a log line is being written. A
signal sent the moment the "UI ready" line is read would race with the
write of that very line.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
from pathlib import Path

import pytest

pytestmark = [
    pytest.mark.gui,
    pytest.mark.integration,
    pytest.mark.skipif(sys.platform == "win32", reason="Windows has no SIGTERM to handle"),
]

REPO = Path(__file__).resolve().parents[1]
START_TIMEOUT_S = 30.0
EXIT_TIMEOUT_S = 20.0
SIGNAL_EFFECT_TIMEOUT_S = 10.0
UI_READY = "UI ready"
MAIN_LOOP_ENTERED = "launcher: Tk main loop entered"

# Written with os.write: the line must not go through the buffer of sys.stderr,
# or the signal the test then sends could interrupt that write too.
_REPORTS_THE_MAIN_LOOP = f"""
import os
import runpy
import tkinter

_mainloop = tkinter.Misc.mainloop


def _reporting_mainloop(self, n=0):
    os.write(2, b"{MAIN_LOOP_ENTERED}\\n")
    _mainloop(self, n)


tkinter.Misc.mainloop = _reporting_mainloop
runpy.run_module("pyautoclick", run_name="__main__", alter_sys=True)
"""

# stderr with the layers the interpreter gives it, over a file that raises
# SIGTERM inside a write: where a signal sent during that write is handled.
_SIGTERM_DURING_A_LOG_WRITE = f"""
import io
import runpy
import signal
import sys


class _SignalledWhileWriting(io.FileIO):
    signalled = False

    def write(self, data):
        written = super().write(data)
        if not self.signalled and b"{UI_READY}" in bytes(data):
            self.signalled = True
            signal.raise_signal(signal.SIGTERM)
        return written


sys.stderr = io.TextIOWrapper(
    io.BufferedWriter(_SignalledWhileWriting(2, "w", closefd=False)),
    errors="backslashreplace",
    line_buffering=True,
)
runpy.run_module("pyautoclick", run_name="__main__", alter_sys=True)
"""


class _RunningApp:
    """The app in a child process; its log (stderr) is read as it comes."""

    def __init__(
        self,
        env: dict[str, str],
        launcher: str = _REPORTS_THE_MAIN_LOOP,
        started_when: str = MAIN_LOOP_ENTERED,
    ) -> None:
        self.log: list[str] = []
        self._started_when = started_when
        self._started = threading.Event()
        self._started_or_gone = threading.Event()
        self.process = subprocess.Popen(
            [sys.executable, "-c", launcher],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        self._reader = threading.Thread(target=self._read_log, name="app-log-reader")
        self._reader.start()

    def _read_log(self) -> None:
        assert self.process.stderr is not None, "stderr is piped"
        for line in self.process.stderr:
            self.log.append(line)
            if self._started_when in line:
                self._started.set()
                self._started_or_gone.set()
        self._started_or_gone.set()

    def wait_until_started(self) -> bool:
        """True once the start line was read; False if the app ended first or took too long."""
        self._started_or_gone.wait(START_TIMEOUT_S)
        return self._started.is_set()

    def stop_with(self, signum: signal.Signals) -> int | None:
        """Send ``signum``; return the exit code, or None if the app did not exit."""
        self.process.send_signal(signum)
        return self.wait_for_exit(EXIT_TIMEOUT_S)

    def wait_for_exit(self, timeout_s: float) -> int | None:
        try:
            return self.process.wait(timeout_s)
        except subprocess.TimeoutExpired:
            return None

    def close(self) -> str:
        if self.process.poll() is None:
            self.process.kill()
            self.process.wait()
        self._reader.join(EXIT_TIMEOUT_S)
        if self.process.stderr is not None:
            self.process.stderr.close()
        return "".join(self.log)


def _environment(tmp_path: Path, config_home: Path) -> dict[str, str]:
    """The app must find nothing of the person who runs the tests, and notify nobody."""
    home = tmp_path / "home"
    home.mkdir()
    not_inherited = ("DBUS_SESSION_BUS_ADDRESS", "PYAUTOCLICK_LOG_LEVEL")
    env = {k: v for k, v in os.environ.items() if k not in not_inherited}
    import_path = os.pathsep.join(filter(None, [str(REPO), env.get("PYTHONPATH", "")]))
    return {
        **env,
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(config_home),
        "PYTHONPATH": import_path,
    }


def _files_in(directory: Path) -> list[str]:
    return sorted(p.name for p in directory.iterdir()) if directory.is_dir() else []


def test_app_starts_and_stops_cleanly_without_a_usable_config_directory(tmp_path: Path) -> None:
    """A config directory that cannot be created (read-only home, a path owned
    by root after a sudo run): no lock, no saved settings, no log file, no
    focus socket, and still a working app."""
    blocker = tmp_path / "not-a-directory"
    blocker.write_text("a file where the configuration home should be")
    app = _RunningApp(_environment(tmp_path, blocker / "config"))
    try:
        started = app.wait_until_started()
        exit_code = app.stop_with(signal.SIGTERM)
    finally:
        log = app.close()

    assert started, f"the app must start without a config directory:\n{log}"
    assert exit_code == 0, f"SIGTERM must end the app cleanly:\n{log}"
    assert "skipping the single-instance check" in log, "the lock failure must be logged"
    assert "changes are kept in memory only" in log, "the failed save must be logged"
    assert "shutting down clicker" in log, "SIGTERM must go through the engine shutdown"
    assert "uncaught exception" not in log, "no failure may escape as an uncaught exception"


def test_first_start_writes_its_files_in_the_config_directory_only(tmp_path: Path) -> None:
    config_home = tmp_path / "config"
    app = _RunningApp(_environment(tmp_path, config_home))
    try:
        started = app.wait_until_started()
        while_running = _files_in(config_home / "autoclicker")
        exit_code = app.stop_with(signal.SIGINT)
    finally:
        log = app.close()
    after_exit = _files_in(config_home / "autoclicker")

    assert started, f"the app must start on an empty config directory:\n{log}"
    assert exit_code == 0, f"Ctrl+C must end the app cleanly:\n{log}"
    assert while_running == ["app.lock", "app.sock", "config.json", "pyautoclick.log"], (
        "lock, focus socket, settings and log, and nothing else"
    )
    assert after_exit == ["app.lock", "config.json", "pyautoclick.log"], (
        "the focus socket is removed when the app exits"
    )
    assert not (tmp_path / "home" / ".config").exists(), (
        "with XDG_CONFIG_HOME set, nothing may go to ~/.config"
    )


def test_signal_received_while_a_log_line_is_written_still_stops_the_app(tmp_path: Path) -> None:
    """Ctrl+C, kill or logout can come at any time, also while the main thread
    writes to the log; the app must then close all the same."""
    app = _RunningApp(
        _environment(tmp_path, tmp_path / "config"),
        launcher=_SIGTERM_DURING_A_LOG_WRITE,
        started_when=UI_READY,
    )
    try:
        signalled = app.wait_until_started()
        exit_code = app.wait_for_exit(SIGNAL_EFFECT_TIMEOUT_S)
    finally:
        log = app.close()

    # Not an assert: an app that did not start is not the expected failure.
    if not signalled:
        pytest.fail(f"precondition: the app wrote the line during which SIGTERM comes:\n{log}")
    assert exit_code == 0, f"SIGTERM received during a log write must end the app:\n{log}"
    assert "shutting down clicker" in log, "and go through the engine shutdown"
