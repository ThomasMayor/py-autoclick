"""The window's own wiring: shortcuts around a recording, the hold-to-click
shortcut, the close button, and the mirrored layout of right-to-left languages.

Keys reach the app as the keyboard listener delivers them
(``hotkey_manager._on_press`` / ``_on_release``: the fake pynput has no
thread), and the capture dialog gets the key events Tk would give it.

``gui`` tests: real ``App`` in a real Tk interpreter, opt-in and only under
``xvfb-run`` (see tests/conftest.py).
"""

from __future__ import annotations

import json
import threading
import tkinter as tk
from unittest.mock import call

import pytest
from pynput.mouse import Button

from pyautoclick.ui.constants import (
    CAPTURE_GRAB_ATTEMPTS,
    CAPTURE_GRAB_RETRY_MS,
    HOTKEY_CLEAR_GLYPH,
)
from pyautoclick.ui.widgets.hotkey_entry import HotkeyEntry

pytestmark = pytest.mark.gui

WAIT_TIMEOUT_S = 5.0
GRAB_GIVEN_UP_MS = CAPTURE_GRAB_ATTEMPTS * CAPTURE_GRAB_RETRY_MS + 200
# Tk's two refusals of a grab while a mouse button is down: the pointer is held
# by another application's window, or the dialog is not on screen yet.
GRAB_HELD_ELSEWHERE = "grab failed: another application has grab"
GRAB_NOT_VIEWABLE = "grab failed: window not viewable"


def _on_disk(tmp_config_dir) -> dict:
    return json.loads((tmp_config_dir / "config.json").read_text(encoding="utf-8"))


def _settle(app) -> None:
    """Let the Tk thread run what the listener and engine threads posted."""
    app._drain_ui_queue()
    app.root.update()


def _run_tk_for(app, ms: int) -> None:
    """Process Tk events for ``ms`` of Tk time, without sleeping."""
    done: list[bool] = []
    app.root.after(ms, lambda: done.append(True))
    while not done:
        app.root.update()


def _tap(app, key: str) -> None:
    """Press and release one key, as the keyboard listener reports it."""
    app.hotkey_manager._on_press(key)
    app.hotkey_manager._on_release(key)
    _settle(app)


def _descendants(widget):
    for child in widget.winfo_children():
        yield child
        yield from _descendants(child)


def _shortcut_rows(app) -> list[HotkeyEntry]:
    """The shortcut fields from top to bottom: toggle, hold-to-click, emergency stop."""
    rows = [w for w in app.tabs["HotkeysTab"].winfo_children() if isinstance(w, HotkeyEntry)]
    return sorted(rows, key=lambda w: int(w.grid_info()["row"]))


def _buttons(parent) -> dict[str, tk.Widget]:
    return {str(w.cget("text")): w for w in _descendants(parent) if w.winfo_class() == "TButton"}


def _show(app, tab_name: str) -> None:
    app.root.deiconify()
    app.notebook.select(app.tabs[tab_name])
    app.root.update()


def _hide(app) -> None:
    """Withdrawn, the window is never under the pointer: a start is not delayed."""
    app.root.withdraw()
    app.root.update()


class TestShortcutsAfterARecording:
    """Shortcuts are silenced while one is recorded; whatever ends the
    recording must bring them back, or only a restart would."""

    @pytest.fixture
    def app(self, make_app):
        app = make_app({"language": "en", "hotkey_auto_toggle": "<f9>"})
        _show(app, "HotkeysTab")
        return app

    @staticmethod
    def _open_dialog(app) -> tk.Toplevel:
        toggle_row = _shortcut_rows(app)[0]
        _buttons(toggle_row)[app._t("btn_capture")].invoke()
        dialog = next(w for w in app.root.winfo_children() if isinstance(w, tk.Toplevel))
        dialog.focus_force()
        app.root.update()
        return dialog

    @staticmethod
    def _record_f10(app, dialog: tk.Toplevel) -> None:
        dialog.event_generate("<KeyPress-F10>")
        _run_tk_for(app, 200)
        dialog.event_generate("<KeyRelease-F10>")
        _run_tk_for(app, 200)

    def test_new_shortcut_works_once_recorded(self, app):
        dialog = self._open_dialog(app)

        self._record_f10(app, dialog)
        _hide(app)
        _tap(app, "<f10>")

        assert app.settings.hotkey_auto_toggle == "<f10>", "precondition: F10 was recorded"
        assert app.clicker.auto_running.is_set() is True, (
            "the shortcut just recorded must start auto mode"
        )

    def test_new_shortcut_also_stops_what_it_started(self, app):
        dialog = self._open_dialog(app)

        self._record_f10(app, dialog)
        _hide(app)
        _tap(app, "<f10>")
        _tap(app, "<f10>")

        assert app.clicker.auto_running.is_set() is False, "a second press must stop auto mode"

    def test_replaced_shortcut_no_longer_fires(self, app):
        dialog = self._open_dialog(app)

        self._record_f10(app, dialog)
        _hide(app)
        _tap(app, "<f9>")

        assert app.clicker.auto_running.is_set() is False, "F9 was replaced by F10"

    def test_shortcuts_are_silent_while_the_dialog_is_open(self, app):
        """The window is shown: with the pointer over it a shortcut that is
        not silenced starts nothing yet, it leaves a start waiting."""
        self._open_dialog(app)

        _tap(app, "<f9>")

        assert app.clicker.auto_running.is_set() is False, "recording a shortcut must not run it"
        assert app.tabs["AutoTab"].auto_var.get() is False, (
            "nor leave a start waiting for the pointer to leave the window"
        )

    def test_shortcuts_work_again_when_the_new_one_cannot_be_applied(self, app, monkeypatch):
        """The keyboard listener fails to start (the pynput boundary) while the
        recorded combo is applied."""
        dialog = self._open_dialog(app)

        def cannot_start(_listener) -> None:
            raise RuntimeError("can't start new thread")

        with monkeypatch.context() as patched:
            patched.setattr("pynput.keyboard.Listener.start", cannot_start)
            self._record_f10(app, dialog)
        _hide(app)
        _tap(app, "<f10>")

        assert not dialog.winfo_exists(), "precondition: the recording ended"
        assert app.clicker.auto_running.is_set() is True, (
            "a failure while applying the combo must not leave the shortcuts silenced"
        )

    @pytest.mark.parametrize("refusal", [GRAB_HELD_ELSEWHERE, GRAB_NOT_VIEWABLE])
    def test_shortcuts_work_again_when_the_dialog_cannot_open(
        self, app, monkeypatch, run_tk, refusal
    ):
        def grab_refused(_window) -> None:
            raise tk.TclError(refusal)

        with monkeypatch.context() as patched:
            patched.setattr(tk.Toplevel, "grab_set", grab_refused)
            _buttons(_shortcut_rows(app)[0])[app._t("btn_capture")].invoke()
            run_tk(app, GRAB_GIVEN_UP_MS)
        _hide(app)
        _tap(app, "<f9>")

        assert app.clicker.auto_running.is_set() is True, (
            "a dialog that failed to open must not leave the shortcuts silenced"
        )

    @pytest.mark.parametrize("refusal", [GRAB_HELD_ELSEWHERE, GRAB_NOT_VIEWABLE])
    def test_no_window_is_left_when_the_dialog_cannot_open(self, app, monkeypatch, run_tk, refusal):
        def grab_refused(_window) -> None:
            raise tk.TclError(refusal)

        with monkeypatch.context() as patched:
            patched.setattr(tk.Toplevel, "grab_set", grab_refused)
            _buttons(_shortcut_rows(app)[0])[app._t("btn_capture")].invoke()
            run_tk(app, GRAB_GIVEN_UP_MS)

        left_open = [w for w in app.root.winfo_children() if isinstance(w, tk.Toplevel)]
        assert left_open == [], "a dialog that could not open must not leave a window behind"

    @pytest.mark.parametrize("refusal", [GRAB_HELD_ELSEWHERE, GRAB_NOT_VIEWABLE])
    def test_user_is_told_when_the_dialog_cannot_open(self, app, monkeypatch, run_tk, refusal):
        def grab_refused(_window) -> None:
            raise tk.TclError(refusal)

        with monkeypatch.context() as patched:
            patched.setattr(tk.Toplevel, "grab_set", grab_refused)
            _buttons(_shortcut_rows(app)[0])[app._t("btn_capture")].invoke()
            run_tk(app, GRAB_GIVEN_UP_MS)

        shown = app.tabs["HotkeysTab"].error_var.get()
        assert shown == app._t("capture_unavailable"), "a dialog that vanishes needs a reason"

    def test_pointer_held_by_another_application_is_not_asked_for_twice(self, app, monkeypatch):
        """Tk itself waits a second, blocking, before it reports that refusal."""
        attempts: list[tk.Toplevel] = []

        def grab_refused(window) -> None:
            attempts.append(window)
            raise tk.TclError(GRAB_HELD_ELSEWHERE)

        monkeypatch.setattr(tk.Toplevel, "grab_set", grab_refused)

        _buttons(_shortcut_rows(app)[0])[app._t("btn_capture")].invoke()

        left_open = [w for w in app.root.winfo_children() if isinstance(w, tk.Toplevel)]
        assert len(attempts) == 1, "each further try would block the window for a second"
        assert left_open == [], "the dialog is closed at once"

    def test_key_repeat_queued_while_tk_waited_for_the_grab_is_dropped(self, app, monkeypatch):
        """Tk waits a second, blocking, for a pointer held elsewhere: a held Space
        repeats meanwhile, and each queued press would wait a second more."""
        clock = [1000.0]
        attempts: list[tk.Toplevel] = []

        def grab_refused_after_a_second(window) -> None:
            attempts.append(window)
            clock[0] += 1.1
            raise tk.TclError(GRAB_HELD_ELSEWHERE)

        monkeypatch.setattr(tk.Toplevel, "grab_set", grab_refused_after_a_second)
        monkeypatch.setattr("time.monotonic", lambda: clock[0])
        capture = _buttons(_shortcut_rows(app)[0])[app._t("btn_capture")]
        capture.focus_force()
        app.root.update()

        for pressed_at_ms in (5000, 5500, 6000):  # the press, then its repeats during the wait
            capture.event_generate("<KeyPress-space>", time=pressed_at_ms)
        after_the_backlog = len(attempts)
        capture.event_generate("<KeyPress-space>", time=6200)

        assert after_the_backlog == 1, "presses made before the give-up are not new requests"
        assert len(attempts) == 2, "a press made after it is one"

    def test_presses_without_a_time_are_never_taken_for_old_ones(self, app, monkeypatch):
        """A program that sends keys may leave their time at 0."""
        attempts: list[tk.Toplevel] = []

        def grab_refused(window) -> None:
            attempts.append(window)
            raise tk.TclError(GRAB_HELD_ELSEWHERE)

        monkeypatch.setattr(tk.Toplevel, "grab_set", grab_refused)
        capture = _buttons(_shortcut_rows(app)[0])[app._t("btn_capture")]
        capture.focus_force()
        app.root.update()

        for _ in range(3):
            capture.event_generate("<KeyPress-space>", time=0)
            capture.event_generate("<KeyRelease-space>", time=0)

        assert len(attempts) == 3, "each press is a request: none can be dated"

    def test_mouse_click_is_not_dated_by_a_key_held_on_the_button(self, app, monkeypatch):
        clock = [1000.0]
        attempts: list[tk.Toplevel] = []

        def grab_refused_after_a_second(window) -> None:
            attempts.append(window)
            clock[0] += 1.1
            raise tk.TclError(GRAB_HELD_ELSEWHERE)

        monkeypatch.setattr(tk.Toplevel, "grab_set", grab_refused_after_a_second)
        monkeypatch.setattr("time.monotonic", lambda: clock[0])
        capture = _buttons(_shortcut_rows(app)[0])[app._t("btn_capture")]
        capture.focus_force()
        app.root.update()
        capture.event_generate("<KeyPress-space>", time=5000)
        capture.event_generate("<KeyRelease-space>", time=5100)
        capture.event_generate("<KeyPress-Shift_L>", time=5500)  # during the wait, and held

        capture.invoke()

        assert len(attempts) == 2, "the click is a new request, whatever key is down"

    def test_message_of_a_failed_capture_goes_when_a_new_one_starts(self, app, monkeypatch):
        def grab_refused(_window) -> None:
            raise tk.TclError(GRAB_HELD_ELSEWHERE)

        capture = _buttons(_shortcut_rows(app)[0])[app._t("btn_capture")]
        with monkeypatch.context() as patched:
            patched.setattr(tk.Toplevel, "grab_set", grab_refused)
            capture.invoke()
        after_the_failure = app.tabs["HotkeysTab"].error_var.get()

        capture.invoke()

        assert after_the_failure == app._t("capture_unavailable"), "precondition: the reason shows"
        assert app.tabs["HotkeysTab"].error_var.get() == "", "the dialog is open: nothing to report"

    def test_dialog_closed_while_it_waits_for_the_grab_leaves_no_timer(
        self, app, monkeypatch, orphan_timers
    ):
        def grab_refused(_window) -> None:
            raise tk.TclError(GRAB_NOT_VIEWABLE)

        monkeypatch.setattr(tk.Toplevel, "grab_set", grab_refused)
        _buttons(_shortcut_rows(app)[0])[app._t("btn_capture")].invoke()
        dialog = next(w for w in app.root.winfo_children() if isinstance(w, tk.Toplevel))

        dialog.destroy()
        app.root.update()
        _hide(app)
        _tap(app, "<f9>")

        assert orphan_timers(app) == [], "the pending retry is cancelled with the dialog"
        assert app.clicker.auto_running.is_set() is True, "the shortcuts work again"

    def test_shortcuts_work_again_when_the_dialog_fails_while_it_is_built(self, app, monkeypatch):
        def no_focus(_window) -> None:
            raise tk.TclError("can't focus")

        with monkeypatch.context() as patched:
            patched.setattr(tk.Toplevel, "focus_force", no_focus)
            patched.setattr(app.root, "report_callback_exception", lambda *_exc: None)
            _buttons(_shortcut_rows(app)[0])[app._t("btn_capture")].invoke()
        _hide(app)
        _tap(app, "<f9>")

        assert app.clicker.auto_running.is_set() is True, (
            "an error while the dialog is built must not leave the shortcuts silenced"
        )

    def test_grab_refused_while_a_mouse_button_is_down_is_taken_a_moment_later(
        self, app, monkeypatch, run_tk
    ):
        """X refuses a grab while a button is down: auto mode holds one during each click."""
        refusals = [tk.TclError(GRAB_NOT_VIEWABLE)] * 3
        real_grab_set = tk.Toplevel.grab_set

        def grab_when_the_button_is_up(window) -> None:
            if refusals:
                raise refusals.pop()
            real_grab_set(window)

        monkeypatch.setattr(tk.Toplevel, "grab_set", grab_when_the_button_is_up)
        _buttons(_shortcut_rows(app)[0])[app._t("btn_capture")].invoke()
        opened_at_once = [w for w in app.root.winfo_children() if isinstance(w, tk.Toplevel)]
        run_tk(app, 4 * CAPTURE_GRAB_RETRY_MS)

        dialog = next(w for w in app.root.winfo_children() if isinstance(w, tk.Toplevel))
        assert opened_at_once == [dialog], "the dialog is shown while it waits for the grab"
        assert str(app.root.grab_current()) == str(dialog), "the grab is taken once it can be"

    def test_second_dialog_is_not_opened_while_the_first_waits_for_the_grab(self, app, monkeypatch):
        def grab_refused(_window) -> None:
            raise tk.TclError(GRAB_NOT_VIEWABLE)

        monkeypatch.setattr(tk.Toplevel, "grab_set", grab_refused)
        capture = _buttons(_shortcut_rows(app)[0])[app._t("btn_capture")]

        capture.invoke()
        capture.invoke()

        dialogs = [w for w in app.root.winfo_children() if isinstance(w, tk.Toplevel)]
        assert len(dialogs) == 1, "one capture dialog at a time, grab or not"

    def test_clear_button_disables_the_shortcut(self, app, tmp_config_dir):
        toggle_row = _shortcut_rows(app)[0]

        _buttons(toggle_row)[HOTKEY_CLEAR_GLYPH].invoke()
        _hide(app)
        _tap(app, "<f9>")

        assert app.settings.hotkey_auto_toggle == "", "the cleared shortcut is stored as empty"
        assert _on_disk(tmp_config_dir)["hotkey_auto_toggle"] == "", "and saved"
        assert app.clicker.auto_running.is_set() is False, "a cleared shortcut no longer fires"


class TestHoldToClickShortcut:
    """Auto mode runs while the hold-to-click shortcut is down, and only then."""

    @pytest.fixture
    def app(self, make_app):
        return make_app({"language": "en", "hotkey_auto_momentary": "<f8>", "notify_enabled": True})

    def test_holding_the_key_clicks(self, app):
        app.hotkey_manager._on_press("<f8>")
        _settle(app)

        assert app.clicker.auto_running.is_set() is True, "holding the key must click"
        assert app.tabs["AutoTab"].auto_var.get() is True, "the Auto checkbox must show it"

    def test_releasing_the_key_stops_at_once(self, app):
        app.hotkey_manager._on_press("<f8>")
        _settle(app)

        app.hotkey_manager._on_release("<f8>")
        stopped_before_tk_ran = not app.clicker.auto_running.is_set()
        _settle(app)

        assert stopped_before_tk_ran, "releasing the key must stop without waiting for the window"
        assert app.clicker.auto_running.is_set() is False, "and auto mode must stay stopped"
        assert app.tabs["AutoTab"].auto_var.get() is False, "the Auto checkbox must show it"

    def test_key_repeat_does_not_restart_or_stop(self, app):
        starts: list[int] = []
        app.hotkey_manager._on_press("<f8>")
        _settle(app)
        first_session = app.clicker.auto_generation

        for _ in range(3):
            app.hotkey_manager._on_press("<f8>")
            _settle(app)
            starts.append(app.clicker.auto_generation)

        assert starts == [first_session] * 3, "a held key repeats: the same session must go on"
        assert app.clicker.auto_running.is_set() is True, "and keep clicking"

    def test_pressing_again_clicks_again(self, app):
        self._hold_then_release(app)

        app.hotkey_manager._on_press("<f8>")
        _settle(app)

        assert app.clicker.auto_running.is_set() is True, "each new press must click again"

    def test_no_notification_for_a_held_key(self, app, notifications):
        clicked = self._hold_then_release(app)

        assert clicked, "precondition: auto mode ran while the key was down"
        assert notifications == [], "hold-to-click starts and stops too often to notify"

    @staticmethod
    def _hold_then_release(app) -> bool:
        """Hold the key long enough for auto mode to start; return whether it did."""
        app.hotkey_manager._on_press("<f8>")
        _settle(app)
        clicked = app.clicker.auto_running.is_set()
        app.hotkey_manager._on_release("<f8>")
        _settle(app)
        return clicked


class TestClosingTheWindow:
    @staticmethod
    def _close_button(app) -> None:
        """What the window manager runs when the user closes the window."""
        handler = app.root.protocol("WM_DELETE_WINDOW")
        assert handler, "closing the window must go through the app's shutdown"
        app.root.tk.call(handler)

    @staticmethod
    def _gone(root: tk.Tk) -> bool:
        try:
            return not root.winfo_exists()
        except tk.TclError:
            return True

    def test_close_releases_the_button_auto_mode_holds(self, make_app):
        app = make_app({"language": "en", "auto_press_ms": 60_000})
        controller = app.clicker.controller
        pressed = threading.Event()
        controller.press.side_effect = lambda _button: pressed.set()
        app.clicker.set_auto(True)
        assert pressed.wait(WAIT_TIMEOUT_S), "precondition: auto mode holds the button down"

        self._close_button(app)

        assert controller.release.call_args_list == [call(Button.left)], (
            "the held button must be released before the app is gone"
        )
        assert not app.clicker._auto_thread.is_alive(), "the click loop must have ended"
        assert self._gone(app.root), "the window must be closed"

    def test_close_stops_the_listeners_and_removes_the_socket(self, make_app, tmp_config_dir):
        app = make_app({"language": "en"})
        keyboard_listener = app.hotkey_manager.listener
        mouse_listener = app.clicker._mouse_listener
        socket_file = tmp_config_dir / "app.sock"
        socket_file.write_text("")

        self._close_button(app)

        assert keyboard_listener._stopped is True, "the keyboard listener must be stopped"
        assert mouse_listener._stopped is True, "the mouse listener must be stopped"
        assert not socket_file.exists(), "the single-instance socket file must be removed"
        assert self._gone(app.root), "the window must be closed"


LEFT_TO_RIGHT = ["en", "fr"]
RIGHT_TO_LEFT = ["he", "ar"]


class TestRightToLeftMirroring:
    """Arabic and Hebrew read from the right: rows of buttons and the text
    inside fields are mirrored (0.5.2)."""

    @staticmethod
    def _left_to_right(widgets: dict[str, tk.Widget]) -> list[str]:
        return sorted(widgets, key=lambda name: widgets[name].winfo_x())

    @pytest.mark.parametrize("lang", LEFT_TO_RIGHT + RIGHT_TO_LEFT)
    def test_shortcut_rows(self, make_app, lang):
        app = make_app({"language": lang})
        _show(app, "HotkeysTab")
        expected = ["field", "capture", "clear"]
        if lang in RIGHT_TO_LEFT:
            expected.reverse()

        for row in _shortcut_rows(app):
            buttons = _buttons(row)
            order = self._left_to_right(
                {
                    "field": row.entry,
                    "capture": buttons[app._t("btn_capture")],
                    "clear": buttons[HOTKEY_CLEAR_GLYPH],
                }
            )
            assert order == expected, f"{lang}: field, Capture and clear must read {expected}"

    @pytest.mark.parametrize("lang", LEFT_TO_RIGHT + RIGHT_TO_LEFT)
    def test_position_buttons(self, make_app, lang):
        app = make_app({"language": lang})
        _show(app, "PositionsTab")
        buttons = _buttons(app.tabs["PositionsTab"])
        expected = ["add", "remove", "clear"]
        if lang in RIGHT_TO_LEFT:
            expected.reverse()

        order = self._left_to_right(
            {
                "add": buttons[app._t("btn_add_delayed")],
                "remove": buttons[app._t("btn_remove")],
                "clear": buttons[app._t("btn_clear")],
            }
        )

        assert order == expected, f"{lang}: Add, Remove and Clear must read {expected}"

    @pytest.mark.parametrize("lang", LEFT_TO_RIGHT + RIGHT_TO_LEFT)
    def test_text_inside_fields(self, make_app, lang):
        app = make_app({"language": lang})
        side = "right" if lang in RIGHT_TO_LEFT else "left"
        fields = [
            w
            for name in ("HoldTab", "AutoTab", "PositionsTab", "HotkeysTab", "SettingsTab")
            for w in _descendants(app.tabs[name])
            if w.winfo_class() in ("TCombobox", "TSpinbox", "TEntry", "Listbox")
        ]

        wrong = [str(w) for w in fields if str(w.cget("justify")) != side]

        assert len(fields) >= 12, "the scan must see the lists, number fields and shortcut fields"
        assert wrong == [], f"{lang}: the text of every field must start on the {side}"

    @pytest.mark.parametrize("lang", LEFT_TO_RIGHT + RIGHT_TO_LEFT)
    def test_labels_are_on_the_reading_side_of_their_field(self, make_app, lang):
        app = make_app({"language": lang})
        _show(app, "AutoTab")
        tab = app.tabs["AutoTab"]
        rows: dict[int, list[tk.Widget]] = {}
        for widget in tab.grid_slaves():
            info = widget.grid_info()
            if int(info["columnspan"]) == 1:
                rows.setdefault(int(info["row"]), []).append(widget)

        label_first = [
            min(pair, key=lambda w: w.winfo_x()).winfo_class() == "TLabel" for pair in rows.values()
        ]

        assert len(label_first) >= 5, "the scan must see the label and field rows"
        assert label_first == [lang in LEFT_TO_RIGHT] * len(label_first), (
            f"{lang}: each label must come before its field in reading order"
        )
