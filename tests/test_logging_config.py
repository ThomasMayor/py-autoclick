"""Logging configuration: handlers, level override, idempotency."""

from __future__ import annotations

import logging
import sys
import threading
from pathlib import Path
from unittest.mock import patch

import pytest

from pyautoclick import logging_config


@pytest.fixture(autouse=True)
def _reset_state(tmp_path: Path):
    """Each test starts with a clean root logger and idempotency flag, and
    leaves no handler of its own open (the log file would stay open)."""
    # Save current state
    root = logging.getLogger()
    saved_handlers = root.handlers[:]
    saved_level = root.level
    quieted = [logging.getLogger(name) for name in ("pynput", "PIL")]
    saved_quieted_levels = [logger.level for logger in quieted]
    saved_configured = logging_config._configured
    saved_hooks = (sys.excepthook, threading.excepthook)

    # Redirect log file to a temp location and reset
    with patch.object(logging_config, "CONFIG_DIR", tmp_path):
        with patch.object(logging_config, "LOG_FILE", tmp_path / "test.log"):
            logging_config._configured = False
            root.handlers.clear()
            yield

    # Restore
    for handler in root.handlers:
        if handler not in saved_handlers:
            handler.close()
    root.handlers = saved_handlers
    root.level = saved_level
    for logger, level in zip(quieted, saved_quieted_levels, strict=True):
        logger.setLevel(level)
    logging_config._configured = saved_configured
    sys.excepthook, threading.excepthook = saved_hooks


def test_configure_logging_installs_handlers(tmp_path: Path) -> None:
    logging_config.configure_logging()
    root = logging.getLogger()
    assert len(root.handlers) >= 1, "at least stderr handler expected"


def test_configure_logging_creates_log_file(tmp_path: Path) -> None:
    logging_config.configure_logging()
    logging.getLogger("test").info("hello")
    # File handler may buffer; force flush
    for h in logging.getLogger().handlers:
        h.flush()
    assert (tmp_path / "test.log").exists(), "the first record must create the log file"


def test_configure_logging_is_idempotent() -> None:
    """Calling configure_logging() twice must not duplicate handlers."""
    logging_config.configure_logging()
    n1 = len(logging.getLogger().handlers)
    logging_config.configure_logging()
    n2 = len(logging.getLogger().handlers)
    assert n1 == n2, f"second call added {n2 - n1} extra handler(s)"


def test_default_log_level_is_info() -> None:
    with patch.dict("os.environ", {}, clear=False):
        # Ensure env var is not set
        import os

        os.environ.pop("PYAUTOCLICK_LOG_LEVEL", None)
        logging_config.configure_logging()
    assert logging.getLogger().level == logging.INFO, "without the variable the level is INFO"


def test_env_var_overrides_log_level() -> None:
    import os

    with patch.dict(os.environ, {"PYAUTOCLICK_LOG_LEVEL": "DEBUG"}):
        logging_config.configure_logging()
    assert logging.getLogger().level == logging.DEBUG, "PYAUTOCLICK_LOG_LEVEL=DEBUG must apply"


def test_invalid_env_var_falls_back_to_info() -> None:
    """An unknown level name must not crash; default to INFO."""
    import os

    with patch.dict(os.environ, {"PYAUTOCLICK_LOG_LEVEL": "BANANA"}):
        logging_config.configure_logging()
    assert logging.getLogger().level == logging.INFO, "an unknown level name falls back to INFO"


def test_log_to_file_disabled_skips_file_handler(tmp_path: Path) -> None:
    """log_to_file=False must not create a file handler."""
    logging_config.configure_logging(log_to_file=False)
    file_handlers = [h for h in logging.getLogger().handlers if isinstance(h, logging.FileHandler)]
    assert file_handlers == [], "file handler should be skipped"


def test_pynput_logger_quieted() -> None:
    """Third-party loggers must not flood our output."""
    logging_config.configure_logging()
    assert logging.getLogger("pynput").level == logging.WARNING, "pynput is limited to warnings"


def test_get_log_file_returns_path(tmp_path: Path) -> None:
    p = logging_config.get_log_file()
    assert p == tmp_path / "test.log", "get_log_file returns the file the handler writes to"


def test_log_file_io_error_does_not_block_startup(tmp_path: Path) -> None:
    """If the log directory cannot be created, startup must continue (stderr only)."""
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("a file where the config directory should be")
    bad_dir = blocker / "autoclicker"
    with patch.object(logging_config, "CONFIG_DIR", bad_dir):
        with patch.object(logging_config, "LOG_FILE", bad_dir / "test.log"):
            logging_config.configure_logging()
    handlers = logging.getLogger().handlers
    assert len(handlers) == 1, "only the stderr handler may remain"
    assert not isinstance(handlers[0], logging.FileHandler), "no file handler without a dir"


def _flush() -> None:
    for h in logging.getLogger().handlers:
        h.flush()


def test_uncaught_thread_exception_reaches_the_log_file(tmp_path: Path) -> None:
    """Windowed builds have no visible stderr: a dying thread must leave a trace."""
    logging_config.configure_logging()

    def crash() -> None:
        raise RuntimeError("loop thread died")

    t = threading.Thread(target=crash, name="worker-under-test")
    t.start()
    t.join()
    _flush()

    text = (tmp_path / "test.log").read_text()
    assert "worker-under-test" in text, "the thread name must be logged"
    assert "loop thread died" in text, "the traceback must be logged"


def test_uncaught_main_exception_reaches_the_log_file(tmp_path: Path) -> None:
    logging_config.configure_logging()

    try:
        raise ValueError("startup crash")
    except ValueError:
        sys.excepthook(*sys.exc_info())
    _flush()

    assert "startup crash" in (tmp_path / "test.log").read_text(), "crash must be logged"


def test_system_exit_in_a_thread_is_not_logged(tmp_path: Path) -> None:
    logging_config.configure_logging()

    t = threading.Thread(target=lambda: (_ for _ in ()).throw(SystemExit(0)), name="exiting")
    t.start()
    t.join()
    _flush()

    assert "exiting" not in (tmp_path / "test.log").read_text(), "SystemExit is a normal exit"
