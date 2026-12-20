"""Space held on the Capture button, with real key presses on X11.

tests/ui/test_ui_capture.py generates the key events on the widgets. Here the
X server sends them (XTest): the real auto-repeat of a held key, and a release
that arrives before the dialog has the focus. ``gui`` (opt-in, only under
``xvfb-run``, see conftest) and ``linux_only`` (X11, XTest).
"""

from __future__ import annotations

import time
import tkinter as tk

import pytest

from pyautoclick.ui.constants import CAPTURE_RELEASE_GRACE_MS
from pyautoclick.ui.widgets.hotkey_entry import HotkeyEntry

pytestmark = [pytest.mark.gui, pytest.mark.linux_only]

REPEAT_WAIT_S = 10.0
REPEATS = 3


@pytest.fixture
def space_key():
    """``space_key(down)``: press or release the real Space key of the display."""
    display = pytest.importorskip("Xlib.display")
    xtest = pytest.importorskip("Xlib.ext.xtest")
    from Xlib import XK, X

    server = display.Display()
    keycode = server.keysym_to_keycode(XK.string_to_keysym("space"))

    def send(down: bool) -> None:
        xtest.fake_input(server, X.KeyPress if down else X.KeyRelease, keycode)
        server.sync()

    yield send
    send(False)
    server.close()


@pytest.fixture
def focused_capture_button(make_app):
    app = make_app({"language": "en", "hotkey_auto_toggle": "<f9>"})
    if app.root.tk.call("tk", "windowingsystem") != "x11":
        pytest.skip("real key presses are sent through X11")
    app.root.deiconify()
    app.root.geometry("+0+0")
    app.notebook.select(app.tabs["HotkeysTab"])
    entry = next(w for w in app.tabs["HotkeysTab"].winfo_children() if isinstance(w, HotkeyEntry))
    button = next(w for w in entry.winfo_children() if str(w.cget("text")) == app._t("btn_capture"))
    app.root.update()
    button.focus_force()
    app.root.update()
    return app, button


def _dialog(app) -> tk.Toplevel | None:
    return next((w for w in app.root.winfo_children() if isinstance(w, tk.Toplevel)), None)


def _run_until(app, condition, timeout_s: float) -> bool:
    deadline = time.monotonic() + timeout_s
    while not condition() and time.monotonic() < deadline:
        app.root.update()
    return condition()


def test_space_held_through_auto_repeat_is_not_recorded(focused_capture_button, space_key, run_tk):
    app, _button = focused_capture_button
    repeats: list[int] = []

    space_key(True)
    opened = _run_until(app, lambda: _dialog(app) is not None, REPEAT_WAIT_S)
    dialog = _dialog(app)
    # On another binding tag: a second binding on the dialog itself would
    # replace the one under test for this key.
    app.root.bind_all("<KeyPress-space>", lambda _e: repeats.append(1), add="+")
    repeated = _run_until(app, lambda: len(repeats) >= REPEATS, REPEAT_WAIT_S)
    space_key(False)
    run_tk(app, CAPTURE_RELEASE_GRACE_MS * 6)

    assert opened, "Space on the focused button opens the dialog"
    assert repeated, "the held key must repeat (auto-repeat of the X server)"
    assert dialog.winfo_exists(), "the dialog still waits for a combination"
    assert app.settings.hotkey_auto_toggle == "<f9>", "the key that opened it is not recorded"


def test_space_can_be_recorded_after_a_short_press_opened_the_dialog(
    focused_capture_button, space_key, run_tk
):
    app, _button = focused_capture_button

    space_key(True)
    space_key(False)
    opened = _run_until(app, lambda: _dialog(app) is not None, REPEAT_WAIT_S)
    dialog = _dialog(app)
    run_tk(app, CAPTURE_RELEASE_GRACE_MS * 6)
    still_open = bool(dialog.winfo_exists())
    space_key(True)
    space_key(False)
    closed = _run_until(app, lambda: not dialog.winfo_exists(), REPEAT_WAIT_S)

    assert opened and still_open, "the short press only opens the dialog"
    assert closed, "the next press of Space is recorded and closes the dialog"
    assert app.settings.hotkey_auto_toggle == "<space>", "Space is the new shortcut"
