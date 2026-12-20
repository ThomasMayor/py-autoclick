"""Fixtures shared by the tests that build the real ``App`` (``gui`` marker)."""

from __future__ import annotations

import gc
import json
import tkinter as tk
from unittest.mock import patch

import pytest


@pytest.fixture
def run_tk():
    """``run_tk(app, ms)``: process Tk events (ticks included) for ``ms`` of Tk time, without sleeping."""

    def _run(app, ms: int) -> None:
        done: list[bool] = []
        app.root.after(ms, lambda: done.append(True))
        while not done:
            app.root.update()

    return _run


@pytest.fixture
def settle():
    """``settle(app)``: let the Tk thread run what the listener and engine threads posted."""

    def _settle(app) -> None:
        app._drain_ui_queue()
        app.root.update()

    return _settle


@pytest.fixture
def orphan_timers():
    """``orphan_timers(app)``: pending ``after`` scripts whose command is gone.

    A destroyed widget deletes its callbacks but not the timers that call them;
    tkinter then drops the Tcl error silently, so the timers are inspected.
    """

    def _orphans(app) -> list[str]:
        tcl = app.root.tk
        scripts = [
            tcl.splitlist(tcl.call("after", "info", timer))[0]
            for timer in tcl.splitlist(tcl.call("after", "info"))
        ]
        return [s for s in scripts if not tcl.call("info", "commands", tcl.splitlist(s)[0])]

    return _orphans


@pytest.fixture
def saved_config(tmp_config_dir):
    """``saved_config()``: the config file as it is on disk."""
    return lambda: json.loads((tmp_config_dir / "config.json").read_text())


@pytest.fixture
def notifications():
    sent: list[tuple[str, str]] = []
    with patch("pyautoclick.ui.app.notify", lambda title, msg: sent.append((title, msg))):
        yield sent


@pytest.fixture
def make_app(tmp_config_dir, notifications):
    """Build ``App`` on a fresh Tk root from an optional config dict."""
    roots: list[tk.Tk] = []
    apps = []

    def _make(config: dict | None = None, capabilities=None):
        if config is not None:
            (tmp_config_dir / "config.json").write_text(json.dumps(config))
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            pytest.fail(f"no display for Tk: {exc}", pytrace=False)
        roots.append(root)
        root.withdraw()
        from pyautoclick.ui.app import App

        app = App(root, capabilities=capabilities)
        apps.append(app)
        root.update()
        return app

    yield _make
    for app in apps:
        app.hotkey_manager.stop()
        app.clicker.shutdown()
    apps.clear()
    # Free Tk variables on this (the Tk) thread; a later collection on a worker
    # thread would raise "main thread is not in main loop" in Variable.__del__.
    gc.collect()
    for root in roots:
        try:
            # Tk 8.6 without a window manager: a root destroyed after the pointer
            # was warped out of it makes a later `focus -force` crash the process.
            if root.winfo_ismapped() and root.tk.call("tk", "windowingsystem") == "x11":
                root.event_generate("<Motion>", warp=True, x=5, y=5)
                root.update()
            # A timer left behind would fire in a later test's event loop and
            # print "invalid command name" on stderr. The raw Tcl call: after_cancel
            # also deletes the callback, which the widget that owns it deletes again.
            for timer in root.tk.splitlist(root.tk.call("after", "info")):
                root.tk.call("after", "cancel", timer)
            root.destroy()
        except tk.TclError:
            pass
    gc.collect()
