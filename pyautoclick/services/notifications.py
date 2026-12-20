"""Cross-platform desktop notifications.

Backends:
- Linux: ``notify-send`` (libnotify)
- macOS: ``osascript`` (display notification)
- Windows: PowerShell with the optional BurntToast module

If no backend is available the call is silently a no-op — notifications
are never load-bearing.

Title and message are never written into a script: they reach the backend as
plain arguments (Linux, macOS) or as environment values (Windows), so no
character in a translation can end a string or be read as an option.

On Windows, whether BurntToast is installed is learned once per run from the
first PowerShell started; without the module no further PowerShell is started.

In the frozen Linux build, ``notify-send`` gets the original
``LD_LIBRARY_PATH`` back (see :mod:`pyautoclick.services.frozen_env`).
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
import threading

from pyautoclick.services.frozen_env import child_environ

logger = logging.getLogger(__name__)

_OSASCRIPT_STATEMENTS = (
    "on run argv",
    "display notification (item 2 of argv) with title (item 1 of argv)",
    "end run",
)

_TITLE_ENV = "PYAUTOCLICK_NOTIFY_TITLE"
_MESSAGE_ENV = "PYAUTOCLICK_NOTIFY_MESSAGE"
_NO_BURNT_TOAST_EXIT = 3
_POWERSHELL_COMMAND = (
    "if (Get-Module -ListAvailable -Name BurntToast) "
    f"{{ New-BurntToastNotification -Text $env:{_TITLE_ENV}, $env:{_MESSAGE_ENV} }} "
    f"else {{ exit {_NO_BURNT_TOAST_EXIT} }}"
)


class _BurntToastAvailability:
    """What this run has learned about the BurntToast PowerShell module.

    ``notify`` is called from the Tk thread and a PowerShell start takes about
    a second, so nobody waits for the answer: the first PowerShell started is
    kept, and its exit code is read, without blocking, when a later
    notification comes. Until then notifications are still sent.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._installed: bool | None = None
        self._probe: subprocess.Popen[bytes] | None = None

    def known_missing(self) -> bool:
        """Whether the module is known to be absent, after looking at the kept PowerShell.

        The lock guards the two fields only: the process is polled and the log
        is written with no lock held. When two threads read the same exit code,
        only the one that still finds the process kept records and logs it.
        """
        with self._lock:
            probe = self._probe
        exit_code = None if probe is None else probe.poll()
        just_learned_missing = False
        with self._lock:
            if exit_code is not None and self._probe is probe:
                self._probe = None
                if exit_code == _NO_BURNT_TOAST_EXIT:
                    self._installed = False
                    just_learned_missing = True
                elif exit_code == 0:
                    self._installed = True
            missing = self._installed is False
        if just_learned_missing:
            logger.info("BurntToast is not installed: no Windows notifications")
        return missing

    def learn_from(self, process: subprocess.Popen[bytes]) -> None:
        with self._lock:
            if self._installed is None and self._probe is None:
                self._probe = process


_burnt_toast = _BurntToastAvailability()


def reset_cache() -> None:
    """For tests: forget whether BurntToast is installed."""
    global _burnt_toast
    _burnt_toast = _BurntToastAvailability()


def _notify_linux(title: str, message: str) -> bool:
    if not shutil.which("notify-send"):
        return False
    try:
        subprocess.Popen(
            ["notify-send", "-a", "PyAutoClick", "--", title, message],
            env=child_environ(),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return True
    except (OSError, ValueError):
        logger.debug("notify-send launch failed", exc_info=True)
        return False


def _notify_macos(title: str, message: str) -> bool:
    if not shutil.which("osascript"):
        return False
    script = [arg for statement in _OSASCRIPT_STATEMENTS for arg in ("-e", statement)]
    try:
        subprocess.Popen(
            ["osascript", *script, "--", title, message],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return True
    except (OSError, ValueError):
        logger.debug("osascript launch failed", exc_info=True)
        return False


def _notify_windows(title: str, message: str) -> bool:
    if _burnt_toast.known_missing() or not shutil.which("powershell"):
        return False
    try:
        process = subprocess.Popen(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", _POWERSHELL_COMMAND],
            env={**os.environ, _TITLE_ENV: title, _MESSAGE_ENV: message},
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, ValueError):
        logger.debug("powershell launch failed", exc_info=True)
        return False
    _burnt_toast.learn_from(process)
    return True


def notify(title: str, message: str) -> None:
    """Send a desktop notification. Never raises; silent on unsupported platforms."""
    if sys.platform.startswith("linux"):
        ok = _notify_linux(title, message)
    elif sys.platform == "darwin":
        ok = _notify_macos(title, message)
    elif sys.platform == "win32":
        ok = _notify_windows(title, message)
    else:
        ok = False

    if not ok:
        # Never fail loudly — we just record it for the log.
        logger.debug("notification not delivered: %s — %s", title, message)
