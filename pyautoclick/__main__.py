"""Entry point: ``python -m pyautoclick`` or via the ``pyautoclick`` script."""

from __future__ import annotations

import logging
import signal
import sys
import tkinter as tk
from tkinter import messagebox
from types import FrameType

from pyautoclick.core.platform_capabilities import detect as detect_platform
from pyautoclick.core.platform_capabilities import log_summary as log_platform
from pyautoclick.core.single_instance import (
    STARTING_INSTANCE_WAIT_S,
    acquire_single_instance_lock,
    signal_existing_instance,
    start_focus_server,
)
from pyautoclick.i18n import LANGUAGES, detect_system_language, t
from pyautoclick.logging_config import configure_logging
from pyautoclick.paths import ICON_PATH
from pyautoclick.persistence.settings import Settings
from pyautoclick.ui.app import App
from pyautoclick.ui.theme import bring_to_front

logger = logging.getLogger(__name__)


def _show_already_running_dialog() -> None:
    """Best-effort localized warning before exiting (used as a fallback)."""
    lang = Settings.load().language or detect_system_language()
    if lang not in LANGUAGES:
        lang = "en"
    root = tk.Tk()
    root.withdraw()
    messagebox.showwarning(t("app_title", lang), t("instance_already_running", lang))
    root.destroy()


def main() -> None:
    configure_logging()
    logger.info("py-autoclick starting up")
    capabilities = detect_platform()
    log_platform(capabilities)

    # Single-instance enforcement. An unusable config dir (read-only, owned by
    # root after a sudo run) must not prevent the app from starting. The lock
    # handle stays referenced by this frame for the whole session.
    try:
        lock = acquire_single_instance_lock()
    except OSError:
        logger.exception("cannot create the instance lock; skipping the single-instance check")
    else:
        if lock is None:
            logger.info("another instance already running")
            if signal_existing_instance(wait_s=STARTING_INSTANCE_WAIT_S):
                logger.info("focus request delivered to existing instance, exiting")
                sys.exit(0)
            logger.warning("existing instance is unreachable (zombie?); showing dialog")
            _show_already_running_dialog()
            sys.exit(0)

    root = tk.Tk(className="PyAutoClick")

    try:
        icon = tk.PhotoImage(file=str(ICON_PATH))
        root.iconphoto(True, icon)
        root._icon_ref = icon  # keep ref to avoid GC
    except tk.TclError:
        logger.warning("could not load window icon from %s", ICON_PATH, exc_info=True)

    app = App(root, capabilities=capabilities)
    start_focus_server(lambda: app.post(lambda: bring_to_front(root)))

    # Ctrl+C, kill / logout and a closed terminal all shut down through the
    # WM_DELETE_WINDOW handler, which releases a held mouse button.
    def _shut_down(signum: int) -> None:
        logger.info("received %s, shutting down", signal.Signals(signum).name)
        app._on_close()

    def _signal_handler(signum: int, _frame: FrameType | None) -> None:
        # Nothing but a hand-off: the signal may interrupt the write of a log
        # line, and logging from here would then raise and lose the signal.
        app.post(lambda: _shut_down(signum))

    for name in ("SIGINT", "SIGTERM", "SIGHUP"):  # no SIGHUP on Windows
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), _signal_handler)

    logger.info("UI ready, entering mainloop")
    try:
        root.mainloop()
    finally:
        logger.info("mainloop exited cleanly")


if __name__ == "__main__":
    main()
