"""Notifications: per-OS backend, texts never interpreted as code, silent when unavailable.

Everything is observed at the process boundary (``shutil.which``,
``subprocess.Popen``, ``sys.platform``, ``os.environ``): no notification is
ever sent, and no backend function of ours is replaced.
"""

from __future__ import annotations

import logging
import subprocess
import sys
import threading
from unittest.mock import MagicMock, patch

import pytest

from pyautoclick.services import notifications
from pyautoclick.services.notifications import (
    _notify_linux,
    _notify_macos,
    _notify_windows,
    notify,
)

HOSTILE_TEXTS = [
    'x\\" & (do shell script "id") --',
    'Title with "quote"',
    "a’); calc; (‘b",
    "Bob's `n $(calc) ${env:USERPROFILE}",
    "--help",
    "-u critical",
    "\\",
    "العربية 🙂 עברית e\u0301",
]


@pytest.fixture(autouse=True)
def _forget_what_was_learned():
    """Each test starts without knowing whether BurntToast is installed."""
    notifications.reset_cache()
    yield
    notifications.reset_cache()


def _process(exit_code: int | None) -> MagicMock:
    """A started program: ``exit_code`` is None while it is still running."""
    process = MagicMock(spec=subprocess.Popen)
    process.poll.return_value = exit_code
    return process


# ----------------------------------------------------------------------
# Linux: notify-send
# ----------------------------------------------------------------------


class TestLinuxBackend:
    def test_returns_false_when_notify_send_missing(self):
        with patch("shutil.which", return_value=None), patch("subprocess.Popen") as popen:
            ok = _notify_linux("title", "msg")

        assert ok is False, "no notify-send: the notification is reported as not sent"
        assert popen.call_count == 0, "nothing may be started without notify-send"

    def test_calls_notify_send_when_available(self):
        with patch("shutil.which", return_value="/usr/bin/notify-send"):
            with patch("subprocess.Popen") as popen:
                ok = _notify_linux("My Title", "My Message")

        assert ok is True, "a started notify-send is reported as sent"
        assert popen.call_count == 1, "one process per notification"
        assert popen.call_args.args[0] == [
            "notify-send",
            "-a",
            "PyAutoClick",
            "--",
            "My Title",
            "My Message",
        ], "title and message are the two positional arguments, after the end of options"
        assert popen.call_args.kwargs.get("shell", False) is False, "no shell is involved"

    @pytest.mark.parametrize("text", HOSTILE_TEXTS)
    def test_text_starting_with_a_dash_is_never_an_option(self, text):
        """Without ``--``, a title such as ``--help`` is read by notify-send as an option."""
        with patch("shutil.which", return_value="/usr/bin/notify-send"):
            with patch("subprocess.Popen") as popen:
                _notify_linux(text, text)

        argv = popen.call_args.args[0]
        assert argv[-3:] == ["--", text, text], "texts must follow the end-of-options marker"
        assert text not in argv[:-3], "the text must not appear among the options"

    @pytest.mark.parametrize("error", [OSError("boom"), ValueError("embedded null byte")])
    def test_launch_failure_is_silent(self, error):
        """A text holding a NUL byte makes ``Popen`` raise ValueError, not OSError."""
        with patch("shutil.which", return_value="/usr/bin/notify-send"):
            with patch("subprocess.Popen", side_effect=error):
                ok = _notify_linux("t", "m")

        assert ok is False, f"{type(error).__name__} must be reported as not sent, not raised"

    def test_frozen_build_restores_library_path(self):
        """notify-send must not load the libraries bundled with the frozen app."""
        bundled = {"LD_LIBRARY_PATH": "/tmp/_MEI1", "LD_LIBRARY_PATH_ORIG": "/usr/lib"}
        with (
            patch("sys.platform", "linux"),
            patch.object(sys, "frozen", True, create=True),
            patch.dict("os.environ", bundled, clear=True),
            patch("shutil.which", return_value="/usr/bin/notify-send"),
            patch("subprocess.Popen") as popen,
        ):
            ok = _notify_linux("t", "m")

        assert ok is True, "launch must report success"
        env = popen.call_args.kwargs["env"]
        assert env["LD_LIBRARY_PATH"] == "/usr/lib", "notify-send must get the original path"

    def test_unfrozen_run_inherits_environment(self):
        with (
            patch.object(sys, "frozen", False, create=True),
            patch("shutil.which", return_value="/usr/bin/notify-send"),
            patch("subprocess.Popen") as popen,
        ):
            _notify_linux("t", "m")

        assert popen.call_args.kwargs["env"] is None, "a pip install must inherit the environment"


# ----------------------------------------------------------------------
# macOS: osascript
# ----------------------------------------------------------------------


class TestMacosBackend:
    def test_returns_false_when_osascript_missing(self):
        with patch("shutil.which", return_value=None), patch("subprocess.Popen") as popen:
            ok = _notify_macos("t", "m")

        assert ok is False, "no osascript: the notification is reported as not sent"
        assert popen.call_count == 0, "nothing may be started without osascript"

    def test_texts_are_arguments_of_a_fixed_script(self):
        with patch("shutil.which", return_value="/usr/bin/osascript"):
            with patch("subprocess.Popen") as popen:
                ok = _notify_macos("My Title", "My Message")

        argv = popen.call_args.args[0]
        assert ok is True, "a started osascript is reported as sent"
        assert argv[0] == "osascript", "the macOS backend is osascript"
        assert argv[-3:] == ["--", "My Title", "My Message"], (
            "title then message, passed as run-handler arguments after the end of options"
        )
        statements = [argv[i + 1] for i in range(1, len(argv) - 3, 2)]
        assert [argv[i] for i in range(1, len(argv) - 3, 2)] == ["-e"] * len(statements), (
            "everything before the texts is a list of -e statements"
        )
        assert statements[0] == "on run argv", "the script receives the texts as argv"
        assert statements[-1] == "end run", "the run handler is closed"
        script = "\n".join(statements)
        assert "item 1 of argv" in script and "item 2 of argv" in script, (
            "the script reads the title and the message from its arguments"
        )
        assert popen.call_args.kwargs.get("shell", False) is False, "no shell is involved"

    @pytest.mark.parametrize("text", HOSTILE_TEXTS)
    def test_text_never_becomes_part_of_the_script(self, text):
        """A backslash before a quote used to close the AppleScript string early."""
        with patch("shutil.which", return_value="/usr/bin/osascript"):
            with patch("subprocess.Popen") as popen:
                _notify_macos(text, text)

        argv = popen.call_args.args[0]
        script_part = argv[:-3]
        assert argv[-3:] == ["--", text, text], "the texts are passed unchanged, as data"
        assert all(text not in part for part in script_part), (
            f"{text!r} must not appear in the script statements"
        )

    def test_script_is_the_same_whatever_the_text(self):
        with patch("shutil.which", return_value="/usr/bin/osascript"):
            with patch("subprocess.Popen") as popen:
                _notify_macos("a", "b")
                _notify_macos('"; do shell script "id', "\\")

        first, second = (call.args[0][:-2] for call in popen.call_args_list)
        assert first == second, "the script must not depend on the texts"

    @pytest.mark.parametrize("error", [OSError("boom"), ValueError("embedded null byte")])
    def test_launch_failure_is_silent(self, error):
        with patch("shutil.which", return_value="/usr/bin/osascript"):
            with patch("subprocess.Popen", side_effect=error):
                ok = _notify_macos("t", "m")

        assert ok is False, f"{type(error).__name__} must be reported as not sent, not raised"


# ----------------------------------------------------------------------
# Windows: PowerShell + BurntToast
# ----------------------------------------------------------------------

POWERSHELL = "C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe"
NO_MODULE = notifications._NO_BURNT_TOAST_EXIT


class TestWindowsBackend:
    def test_returns_false_when_powershell_missing(self):
        with patch("shutil.which", return_value=None), patch("subprocess.Popen") as popen:
            ok = _notify_windows("t", "m")

        assert ok is False, "no PowerShell: the notification is reported as not sent"
        assert popen.call_count == 0, "nothing may be started without PowerShell"

    def test_texts_travel_in_the_environment_of_a_fixed_command(self):
        with (
            patch.dict("os.environ", {"PATH": "C:\\Windows", "USERPROFILE": "C:\\Users\\u"}),
            patch("shutil.which", return_value=POWERSHELL),
            patch("subprocess.Popen", return_value=_process(None)) as popen,
        ):
            ok = _notify_windows("My Title", "My Message")

        argv = popen.call_args.args[0]
        env = popen.call_args.kwargs["env"]
        assert ok is True, "a started PowerShell is reported as sent"
        assert argv[0] == "powershell", "the Windows backend is PowerShell"
        assert env["PYAUTOCLICK_NOTIFY_TITLE"] == "My Title", "the title is an environment value"
        assert env["PYAUTOCLICK_NOTIFY_MESSAGE"] == "My Message", (
            "the message is an environment value"
        )
        assert env["USERPROFILE"] == "C:\\Users\\u", "the rest of the environment is inherited"
        command = argv[-1]
        assert "$env:PYAUTOCLICK_NOTIFY_TITLE" in command, "the command reads the title"
        assert "$env:PYAUTOCLICK_NOTIFY_MESSAGE" in command, "the command reads the message"
        assert "My Title" not in command and "My Message" not in command, (
            "the texts are not written into the command"
        )
        assert popen.call_args.kwargs.get("shell", False) is False, "no shell is involved"

    def test_powershell_opens_no_console_window(self):
        no_window = 0x08000000
        with (
            patch("subprocess.CREATE_NO_WINDOW", no_window, create=True),
            patch("shutil.which", return_value=POWERSHELL),
            patch("subprocess.Popen", return_value=_process(None)) as popen,
        ):
            _notify_windows("t", "m")

        assert popen.call_args.kwargs["creationflags"] == no_window, (
            "each notification would otherwise flash a console window"
        )

    @pytest.mark.parametrize("text", HOSTILE_TEXTS)
    def test_text_never_becomes_part_of_the_command(self, text):
        """PowerShell also closes a string on typographic quotes (U+2018, U+2019)."""
        with (
            patch("shutil.which", return_value=POWERSHELL),
            patch("subprocess.Popen", return_value=_process(None)) as popen,
        ):
            _notify_windows(text, text)

        argv = popen.call_args.args[0]
        env = popen.call_args.kwargs["env"]
        assert all(text not in part for part in argv), f"{text!r} must not reach the command line"
        assert env["PYAUTOCLICK_NOTIFY_TITLE"] == text, "the title is passed unchanged, as data"
        assert env["PYAUTOCLICK_NOTIFY_MESSAGE"] == text, "the message is passed unchanged"

    def test_command_is_the_same_whatever_the_text(self):
        with (
            patch("shutil.which", return_value=POWERSHELL),
            patch("subprocess.Popen", return_value=_process(None)) as popen,
        ):
            _notify_windows("a", "b")
            _notify_windows("'); calc; ('", "’")

        first, second = (call.args[0] for call in popen.call_args_list)
        assert first == second, "the command line must not depend on the texts"

    def test_caller_environment_is_not_modified(self):
        with (
            patch.dict("os.environ", {"PATH": "C:\\Windows"}, clear=True) as environ,
            patch("shutil.which", return_value=POWERSHELL),
            patch("subprocess.Popen", return_value=_process(None)),
        ):
            _notify_windows("t", "m")
            leaked = [name for name in environ if name.startswith("PYAUTOCLICK_NOTIFY")]

        assert leaked == [], "the texts go to the child only, never into our own environment"

    @pytest.mark.parametrize("error", [OSError("boom"), ValueError("embedded null character")])
    def test_launch_failure_is_silent(self, error):
        with patch("shutil.which", return_value=POWERSHELL):
            with patch("subprocess.Popen", side_effect=error):
                ok = _notify_windows("t", "m")

        assert ok is False, f"{type(error).__name__} must be reported as not sent, not raised"


def _second_thread_can_notify() -> bool:
    """Whether a notification from another thread returns while the calling thread is busy."""
    returned = threading.Event()

    def send() -> None:
        _notify_windows("t", "from another thread")
        returned.set()

    threading.Thread(target=send, daemon=True).start()
    return returned.wait(timeout=2)


class _NotifyingLogHandler(logging.Handler):
    """A log handler that, like a slow or re-entrant one, needs the notifier while it writes."""

    def __init__(self) -> None:
        super().__init__(level=logging.INFO)
        self.outcomes: list[bool] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.outcomes.append(_second_thread_can_notify())


class TestBurntToastAvailability:
    """Without the module, PowerShell is started once per run, not once per event."""

    def test_missing_module_is_remembered(self):
        with (
            patch("shutil.which", return_value=POWERSHELL),
            patch("subprocess.Popen", return_value=_process(NO_MODULE)) as popen,
        ):
            first = _notify_windows("t", "start")
            second = _notify_windows("t", "stop")
            third = _notify_windows("t", "start")

        assert first is True, "the first notification starts PowerShell to find out"
        assert popen.call_count == 1, "PowerShell must not be started again without BurntToast"
        assert (second, third) == (False, False), "later notifications are reported as not sent"

    def test_installed_module_keeps_notifying(self):
        with (
            patch("shutil.which", return_value=POWERSHELL),
            patch("subprocess.Popen", return_value=_process(0)) as popen,
        ):
            results = [_notify_windows("t", f"event {i}") for i in range(4)]

        assert results == [True] * 4, "every notification is sent when BurntToast is installed"
        assert popen.call_count == 4, "one PowerShell per notification"

    def test_notification_is_sent_while_the_answer_is_still_unknown(self):
        """The first PowerShell may still be starting: a notification is not dropped on a guess."""
        with (
            patch("shutil.which", return_value=POWERSHELL),
            patch("subprocess.Popen", return_value=_process(None)) as popen,
        ):
            results = [_notify_windows("t", "start"), _notify_windows("t", "stop")]

        assert results == [True, True], "unknown availability must not drop a notification"
        assert popen.call_count == 2, "PowerShell is started while the answer is unknown"

    def test_answer_arriving_later_stops_the_launches(self):
        probe = _process(None)
        with (
            patch("shutil.which", return_value=POWERSHELL),
            patch("subprocess.Popen", return_value=probe) as popen,
        ):
            _notify_windows("t", "start")
            probe.poll.return_value = NO_MODULE
            later = _notify_windows("t", "stop")

        assert later is False, "once the first PowerShell has answered, its answer is used"
        assert popen.call_count == 1, "no second PowerShell after a negative answer"

    def test_other_failure_is_not_taken_for_a_missing_module(self):
        """Exit code 1 (a PowerShell error) says nothing about the module: ask again."""
        failed, answer = _process(1), _process(NO_MODULE)
        with (
            patch("shutil.which", return_value=POWERSHELL),
            patch("subprocess.Popen", side_effect=[failed, answer]) as popen,
        ):
            results = [_notify_windows("t", f"event {i}") for i in range(4)]

        assert popen.call_count == 2, "the second PowerShell gives the answer the first could not"
        assert results == [True, True, False, False], (
            "launches stop once the module is known missing"
        )

    def test_caller_never_waits_for_powershell(self):
        """``notify`` runs on the Tk thread: a PowerShell start takes about a second."""
        probe = _process(None)
        with (
            patch("shutil.which", return_value=POWERSHELL),
            patch("subprocess.Popen", return_value=probe),
        ):
            _notify_windows("t", "start")
            _notify_windows("t", "stop")

        assert probe.wait.call_count == 0, "wait() would block the caller"
        assert probe.communicate.call_count == 0, "communicate() would block the caller"

    def test_exit_code_is_read_without_holding_the_lock(self, caplog):
        """Under a lock only state is touched: a call into a process object is made outside."""
        probe = _process(None)
        outcomes: list[bool] = []

        def poll() -> int:
            if not outcomes:
                outcomes.append(False)
                outcomes[0] = _second_thread_can_notify()
            return NO_MODULE

        with (
            caplog.at_level(logging.INFO, logger="pyautoclick.services.notifications"),
            patch("shutil.which", return_value=POWERSHELL),
            patch("subprocess.Popen", return_value=probe) as popen,
        ):
            _notify_windows("t", "start")
            probe.poll.side_effect = poll
            later = _notify_windows("t", "stop")

        assert outcomes == [True], "another thread must not wait for the exit code to be read"
        assert later is False, "the answer read meanwhile by the other thread is used"
        assert popen.call_count == 1, "no PowerShell after the negative answer, on either thread"
        assert len(caplog.records) == 1, "two threads reading the same exit code log it once"

    def test_missing_module_is_logged_once_without_holding_the_lock(self, caplog):
        """Writing the log is I/O: it is done after the lock is released."""
        handler = _NotifyingLogHandler()
        module_logger = logging.getLogger("pyautoclick.services.notifications")
        module_logger.addHandler(handler)
        try:
            with (
                caplog.at_level(logging.INFO, logger=module_logger.name),
                patch("shutil.which", return_value=POWERSHELL),
                patch("subprocess.Popen", return_value=_process(NO_MODULE)),
            ):
                for event in ("start", "stop", "start"):
                    _notify_windows("t", event)
        finally:
            module_logger.removeHandler(handler)

        assert handler.outcomes == [True], (
            "one log line for the missing module, written while other threads can still notify"
        )

    def test_failed_launch_teaches_nothing(self):
        with patch("shutil.which", return_value=POWERSHELL):
            with patch("subprocess.Popen", side_effect=OSError("boom")):
                _notify_windows("t", "start")
            with patch("subprocess.Popen", return_value=_process(0)) as popen:
                ok = _notify_windows("t", "stop")

        assert ok is True, "a launch that failed must not be remembered as 'module missing'"
        assert popen.call_count == 1, "the next notification tries again"

    def test_reset_cache_forgets_the_answer(self):
        with (
            patch("shutil.which", return_value=POWERSHELL),
            patch("subprocess.Popen", return_value=_process(NO_MODULE)) as popen,
        ):
            _notify_windows("t", "start")
            _notify_windows("t", "stop")
            notifications.reset_cache()
            _notify_windows("t", "start")

        assert popen.call_count == 2, "after a reset the availability is looked up again"


# ----------------------------------------------------------------------
# Dispatcher
# ----------------------------------------------------------------------


class TestDispatcher:
    @pytest.mark.parametrize(
        ("platform", "program"),
        [("linux", "notify-send"), ("darwin", "osascript"), ("win32", "powershell")],
    )
    def test_each_platform_starts_its_own_program(self, platform, program):
        with (
            patch("sys.platform", platform),
            patch("shutil.which", return_value=f"/somewhere/{program}"),
            patch("subprocess.Popen", return_value=_process(None)) as popen,
        ):
            notify("t", "m")

        assert popen.call_count == 1, f"{platform} must start one program"
        assert popen.call_args.args[0][0] == program, f"{platform} must use {program}"

    def test_unknown_platform_is_silent(self, caplog):
        """An unsupported OS must not raise; the miss is only recorded for the log."""
        with (
            patch("sys.platform", "freebsd"),
            patch("subprocess.Popen") as popen,
            caplog.at_level(logging.DEBUG, logger="pyautoclick.services.notifications"),
        ):
            notify("t", "m")

        assert popen.call_count == 0, "no backend exists for this platform"
        assert any("not delivered" in r.getMessage() for r in caplog.records), (
            "the undelivered notification is recorded at debug level"
        )

    @pytest.mark.parametrize("platform", ["linux", "darwin", "win32"])
    def test_missing_backend_is_silent(self, platform, caplog):
        with (
            patch("sys.platform", platform),
            patch("shutil.which", return_value=None),
            patch("subprocess.Popen") as popen,
            caplog.at_level(logging.DEBUG, logger="pyautoclick.services.notifications"),
        ):
            notify("t", "m")

        assert popen.call_count == 0, "nothing is started when the backend program is absent"
        assert any("not delivered" in r.getMessage() for r in caplog.records), (
            "the undelivered notification is recorded at debug level"
        )
