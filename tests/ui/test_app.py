"""App wiring between Settings, the engine and the Tk widgets.

These tests build the real ``App`` in a real Tk interpreter (the fake pynput
from conftest replaces only the input backend). They open windows, take the
focus and warp the pointer, so they are opt-in (``PYAUTOCLICK_GUI_TESTS=1``,
see conftest) and must run on a private virtual display (``xvfb-run``).
Notifications are captured, never sent to the desktop.
"""

from __future__ import annotations

import json
import threading
import tkinter as tk
from unittest.mock import patch

import pytest

from pyautoclick.persistence.settings import Settings
from pyautoclick.ui.constants import CAPTURE_RELEASE_TIMEOUT_MS

pytestmark = pytest.mark.gui


def _saved(tmp_config_dir) -> dict:
    return json.loads((tmp_config_dir / "config.json").read_text())


def _send_key(app, widget, key: str) -> None:
    """Tk delivers key events only to a focused widget of a mapped window."""
    app.root.deiconify()
    app.root.update()
    widget.focus_force()
    app.root.update()
    widget.event_generate(key)
    app.root.update()


def _settle(app) -> None:
    """Let the Tk thread run what the listener and engine threads posted."""
    app._drain_ui_queue()
    app.root.update()


def _press_combo(app, combo: str) -> None:
    keys = [k for k in combo.split("+") if k]
    for k in keys:
        app.hotkey_manager._on_press(k)
    for k in reversed(keys):
        app.hotkey_manager._on_release(k)
    _settle(app)


class TestSettingsSurviveUiBuilds:
    def test_cps_above_slider_range_survives_start_and_language_change(
        self, make_app, tmp_config_dir
    ):
        app = make_app({"cps": 150, "language": "en"})

        start_cps = (app.settings.cps, app.clicker._cps, _saved(tmp_config_dir)["cps"])
        app._change_language("fr")
        app.root.update()

        assert start_cps == (150, 150, 150), "building the UI must not rewrite the CPS"
        assert app.settings.cps == 150, "a language change must not rewrite the CPS"
        assert _saved(tmp_config_dir)["cps"] == 150, "the saved CPS must stay 150"

    @pytest.mark.parametrize(
        "case",
        [
            ("auto_interval_var", 900_000, "auto_interval_ms", 600_000),
            ("auto_press_var", 10**13, "auto_press_ms", 60_000),
            ("auto_limit_var", 10**9, "auto_click_limit", 10_000_000),
            ("auto_jitter_var", -4, "auto_jitter_ms", 0),
        ],
    )
    def test_typed_value_is_clamped_like_the_loader(self, make_app, case):
        var_name, typed, setting, expected = case
        app = make_app({"language": "en"})
        auto_tab = app.tabs["AutoTab"]
        var = getattr(auto_tab, var_name)
        spin = next(
            w
            for w in auto_tab.winfo_children()
            if w.winfo_class() == "TSpinbox" and str(w.cget("textvariable")) == str(var)
        )

        app.notebook.select(auto_tab)
        var.set(typed)
        _send_key(app, spin, "<Return>")

        assert var.get() == expected, "the field must show the clamped value"
        assert getattr(app.settings, setting) == expected, "the setting must be clamped"
        assert getattr(Settings.load(), setting) == expected, "the value must survive a reload"


class TestAutoStateFollowsTheEngine:
    def test_checkbox_shows_running_engine_after_language_change(self, make_app):
        app = make_app({"language": "en"})
        app.clicker.set_auto(True)

        app._change_language("de")
        app.root.update()

        assert app.tabs["AutoTab"].auto_var.get() is True, "the rebuilt checkbox must show 'on'"

    def test_toggle_hotkey_after_language_change_stops_auto(self, make_app):
        app = make_app({"language": "en", "hotkey_auto_toggle": "<ctrl>+<shift>+e"})
        app.clicker.set_auto(True)
        app._change_language("de")
        app.root.update()

        _press_combo(app, "<ctrl>+<shift>+e")

        assert app.clicker.auto_running.is_set() is False, "the first toggle press must stop"

    def test_limit_stop_unticks_the_checkbox(self, make_app):
        app = make_app({"language": "en"})
        app.clicker.set_auto(True)
        app.tabs["AutoTab"].auto_var.set(True)

        app.clicker._stop_auto(reason="limit")
        _settle(app)

        assert app.tabs["AutoTab"].auto_var.get() is False, "a limit stop must untick auto"

    def test_backend_error_is_shown_until_next_start(self, make_app, notifications):
        app = make_app({"language": "en", "notify_enabled": True})
        app.clicker.set_auto(True)

        app.clicker._stop_auto(reason="error")
        _settle(app)
        app._refresh_state()

        assert app.status_bar.status_var.get() == app._t("status_auto_error"), "error shown"
        assert notifications[-1][1] == app._t("status_auto_error"), "the user is notified"


class TestPanic:
    def test_escape_stops_auto_mode(self, make_app):
        app = make_app({"language": "en"})
        app.clicker.set_auto(True)

        _send_key(app, app.root, "<Escape>")

        assert app.clicker.auto_running.is_set() is False, "Escape must stop auto mode"

    def test_panic_hotkey_stops_engine_without_the_tk_loop(self, make_app):
        """The engine stops on the listener thread, before Tk processes anything."""
        app = make_app({"language": "en", "hotkey_panic": "<ctrl>+<shift>+x"})
        app.clicker.set_auto(True)

        for k in ("<ctrl>", "<shift>", "x"):
            app.hotkey_manager._on_press(k)

        assert app.clicker.auto_running.is_set() is False, "panic must not wait for Tk"


class TestArmedStart:
    """Starting from the checkbox must not let the first click hit the checkbox."""

    @pytest.fixture
    def shown_app(self, make_app):
        app = make_app({"language": "en"})
        if app.root.tk.call("tk", "windowingsystem") != "x11":
            pytest.skip("pointer warping is only reliable on X11")
        app.root.deiconify()
        app.root.geometry("+0+0")
        app.root.update()
        yield app
        # Tk 8.6 without a window manager: a root destroyed after the pointer was
        # warped out of it makes a later `focus -force` in the process crash.
        self._warp(app, 50, 50)

    def _warp(self, app, x: int, y: int) -> None:
        app.root.event_generate("<Motion>", warp=True, x=x, y=y)
        app.root.update()

    def test_start_waits_while_pointer_is_over_the_window(self, shown_app):
        self._warp(shown_app, 50, 50)

        shown_app.request_auto(True)
        shown_app._refresh_state()

        assert shown_app.clicker.auto_running.is_set() is False, "no click over our own window"
        assert shown_app.tabs["AutoTab"].auto_var.get() is True, "the checkbox shows the request"
        assert shown_app.status_bar.status_var.get() == shown_app._t("status_auto_armed"), (
            "the status must explain why nothing clicks yet"
        )

    def test_start_happens_once_the_pointer_leaves(self, shown_app):
        self._warp(shown_app, 50, 50)
        shown_app.request_auto(True)

        width = shown_app.root.winfo_width()
        self._warp(shown_app, width + 200, 50)
        shown_app._refresh_state()

        assert shown_app.clicker.auto_running.is_set() is True, "auto must start outside"

    def test_uncheck_while_armed_cancels(self, shown_app):
        self._warp(shown_app, 50, 50)
        shown_app.request_auto(True)

        shown_app.request_auto(False)
        self._warp(shown_app, shown_app.root.winfo_width() + 200, 50)
        shown_app._refresh_state()

        assert shown_app.clicker.auto_running.is_set() is False, "a cancelled start stays off"


class TestArmedStartRaces:
    """No pointer warping needed: the pointer position is the boundary we stub."""

    def _armed_app(self, make_app, over: list[bool]):
        app = make_app({"language": "en"})
        app._pointer_over_window = lambda: over[0]
        app.request_auto(True)
        assert app._armed is not None, "precondition: the start is armed"
        return app

    def test_panic_hotkey_cancels_an_armed_start(self, make_app):
        over = [True]
        app = self._armed_app(make_app, over)

        app._hk_panic()
        over[0] = False
        app._refresh_state()

        assert app.clicker.auto_running.is_set() is False, "panic must cancel the armed start"

    def test_panic_between_arming_and_start_wins(self, make_app):
        """The listener-thread panic lands after _tick read the armed state."""
        over = [True]
        app = self._armed_app(make_app, over)
        armed = app._armed

        app.clicker.panic_stop()
        app._start_auto(armed.generation, notify=True)

        assert app.clicker.auto_running.is_set() is False, "a stale armed start must not start"

    def test_momentary_armed_start_does_not_notify(self, make_app, notifications):
        app = make_app({"language": "en", "notify_enabled": True})
        over = [True]
        app._pointer_over_window = lambda: over[0]

        app.request_auto(True, notify=False)
        over[0] = False
        app._refresh_state()

        assert app.clicker.auto_running.is_set() is True, "the armed start must happen"
        assert notifications == [], "a momentary start sends no notification"


class TestHoldChoices:
    def test_trigger_list_excludes_the_hold_action(self, make_app):
        app = make_app({"language": "en", "action": "right", "trigger": "middle"})
        hold = app.tabs["HoldTab"]

        triggers = list(hold._trigger_cb.cget("values"))
        actions = list(hold._action_cb.cget("values"))

        assert app._t("trigger_right") not in triggers, "trigger may not equal the action"
        assert app._t("action_middle") not in actions, "action may not equal the trigger"


class TestStatusBarHotkeys:
    def test_invalid_combo_is_not_listed_as_active(self, make_app):
        app = make_app({"language": "en", "hotkey_auto_toggle": "ctrl++", "hotkey_panic": "<f9>"})

        shown = app.status_bar.hotkey_status_var.get()

        assert "ctrl++" not in shown, "a combo that cannot fire must not be listed"
        assert "<f9>" in shown, "valid combos stay listed"


class TestClose:
    def test_close_completes_even_if_a_listener_stop_fails(self, make_app):
        app = make_app({"language": "en"})
        destroyed: list[bool] = []
        real_destroy = app.root.destroy
        app.root.destroy = lambda: (destroyed.append(True), real_destroy())

        with patch.object(app.hotkey_manager, "stop", side_effect=AttributeError("pynput")):
            with pytest.raises(AttributeError):
                app._on_close()

        assert app.clicker._stop_event.is_set(), "the clicker must still release and stop"
        assert destroyed == [True], "the window must close even when a stop raises"


class TestEscapeWhenIdle:
    def test_escape_while_idle_sends_no_notification(self, make_app, notifications):
        app = make_app({"language": "en", "notify_enabled": True})

        _send_key(app, app.root, "<Escape>")

        assert notifications == [], "nothing was running: no emergency-stop notification"


class TestTriggerCollisionOnBackendsWithoutSideButtons:
    def test_auto_action_yields_to_the_substitute_trigger(self, make_app, monkeypatch):
        from pynput.mouse import Button

        from pyautoclick.core.buttons import TRIGGER_BUTTONS

        monkeypatch.setattr(
            TRIGGER_BUTTONS, "_cache", {"middle": Button.middle, "right": Button.right}
        )
        app = make_app(
            {"language": "en", "trigger": "button8", "action": "middle", "auto_action": "right"}
        )

        assert app.clicker._trigger == Button.right, "the only free substitute is right"
        assert app.settings.auto_action == "left", "the auto action must not equal the trigger"


def _armed(app, over: list[bool]) -> None:
    """Seam: the pointer position, as seen through Tk, is the boundary we stub."""
    app._pointer_over_window = lambda: over[0]


def _run_tk_for(app, ms: int) -> None:
    """Process Tk events (ticks included) for ``ms`` of Tk time, without sleeping."""
    done: list[bool] = []
    app.root.after(ms, lambda: done.append(True))
    while not done:
        app.root.update()


class TestNotifications:
    def test_panic_hotkey_notifies_when_something_was_running(self, make_app, notifications):
        app = make_app({"language": "en", "notify_enabled": True})
        app.clicker.set_auto(True)

        app._hk_panic()
        _settle(app)

        assert notifications[-1:] == [(app._t("app_title"), app._t("notif_panic"))], (
            "an emergency stop of a running mode must be notified"
        )


class TestUnwritableConfig:
    @pytest.fixture
    def failing_saves(self, monkeypatch):
        def refuse(src, dst):
            raise PermissionError("read-only config directory")

        monkeypatch.setattr("os.replace", refuse)

    def test_app_starts_and_works_when_saving_fails(self, failing_saves, make_app):
        app = make_app({"language": "en"})

        app.clicker.set_auto(True)

        assert app.clicker.auto_running.is_set(), "the engine must work without persistence"

    def test_language_and_theme_still_change(self, failing_saves, make_app):
        app = make_app({"language": "en", "theme": "dark"})

        app._change_language("fr")
        app._toggle_theme()
        app.root.update()

        assert app.notebook.tab(0, "text") == app._t("tab_hold"), "tabs rebuilt in French"
        assert app._t("tab_hold") != "Hold mode", "the language really changed"
        assert app.settings.theme == "light", "the theme toggles even if it cannot be saved"


class TestTypedGarbage:
    @pytest.mark.parametrize("typed", ["abc", "", "inf", "1e400", "nan"])
    def test_unparsable_text_reverts_to_the_setting(self, make_app, typed):
        app = make_app({"language": "en", "auto_interval_ms": 250})
        auto_tab = app.tabs["AutoTab"]
        spin = next(
            w
            for w in auto_tab.winfo_children()
            if w.winfo_class() == "TSpinbox"
            and str(w.cget("textvariable")) == str(auto_tab.auto_interval_var)
        )
        app.notebook.select(auto_tab)

        spin.delete(0, "end")
        spin.insert(0, typed)
        _send_key(app, spin, "<Return>")

        assert spin.get() == "250", f"{typed!r} must revert to the current setting"
        assert app.clicker._auto_interval_ms == 250, "the engine keeps the setting"


class TestStatusAndTitle:
    def test_capture_countdown_stays_visible(self, make_app):
        app = make_app({"language": "en"})

        app.tabs["PositionsTab"]._add_delayed()
        _run_tk_for(app, 300)

        assert app.status_bar.status_var.get() == app._t("status_capture"), (
            "the capture message must survive the ticks"
        )

    def test_title_shows_activity(self, make_app):
        app = make_app({"language": "en"})
        app.clicker.set_auto(True)

        app._refresh_state()

        assert app.root.title().startswith("●"), "the title must show that the app clicks"
        assert app._t("status_auto") in app.root.title(), "with the current activity"

    def test_repeated_tick_error_is_logged_once_and_ticks_continue(self, make_app, caplog):
        app = make_app({"language": "en"})
        calls: list[int] = []

        def broken() -> None:
            calls.append(1)
            raise RuntimeError("tick failed")

        app._refresh_state = broken
        _run_tk_for(app, 350)

        errors = [r for r in caplog.records if "Tk callback" in r.getMessage()]
        assert len(calls) >= 2, "the tick must keep running after an error"
        assert len(errors) == 1, "a repeating error is logged once"


class TestArmedStartLifecycle:
    def test_toggle_hotkey_cancels_an_armed_start(self, make_app):
        app = make_app({"language": "en"})
        over = [True]
        _armed(app, over)
        app.request_auto(True)

        app._toggle_auto_from_hotkey()
        over[0] = False
        app._refresh_state()

        assert app.clicker.auto_running.is_set() is False, "a cancelled start stays off"
        assert app.tabs["AutoTab"].auto_var.get() is False, "the checkbox shows 'off'"

    def test_removing_positions_while_running_rearms(self, make_app):
        app = make_app({"language": "en", "auto_use_positions": True, "auto_positions": [[5, 5]]})
        over = [True]
        _armed(app, over)
        app.request_auto(True)
        assert app.clicker.auto_running.is_set(), "positions mode starts at once"

        app.tabs["PositionsTab"]._clear()

        assert app.clicker.auto_running.is_set() is False, "no click on our own window"
        assert app._armed is not None, "the start waits for the pointer to leave"

    def test_wayland_falls_back_to_a_delayed_start(self, make_app, monkeypatch):
        from pyautoclick.core.platform_capabilities import PlatformCapabilities

        caps = PlatformCapabilities("linux", "wayland", False, True)
        app = make_app({"language": "en"}, capabilities=caps)
        _armed(app, [True])
        now = [1000.0]
        monkeypatch.setattr("pyautoclick.ui.app.time.monotonic", lambda: now[0])
        app.request_auto(True)

        app._refresh_state()
        waiting = app.clicker.auto_running.is_set()
        now[0] += 3.1
        app._refresh_state()

        assert waiting is False, "the fallback must not start at once"
        assert app.clicker.auto_running.is_set() is True, "XWayland may never report the exit"

    def test_x11_never_starts_while_the_pointer_is_over(self, make_app, monkeypatch):
        from pyautoclick.core.platform_capabilities import PlatformCapabilities

        caps = PlatformCapabilities("linux", "x11", True, True)
        app = make_app({"language": "en"}, capabilities=caps)
        _armed(app, [True])
        now = [1000.0]
        monkeypatch.setattr("pyautoclick.ui.app.time.monotonic", lambda: now[0])
        app.request_auto(True)

        now[0] += 60
        app._refresh_state()

        assert app.clicker.auto_running.is_set() is False, "no timer fallback on X11"


class TestAutoActionChoices:
    def test_auto_action_list_excludes_the_trigger(self, make_app):
        app = make_app({"language": "en", "trigger": "middle", "action": "left"})

        labels = app.tabs["AutoTab"]._action_labels()

        assert app._t("action_middle") not in labels, "auto action may not equal the trigger"
        assert app._t("action_right") in labels, "other buttons stay available"


class TestCloseOrder:
    def test_window_closes_even_if_the_clicker_shutdown_raises(self, make_app):
        app = make_app({"language": "en"})
        destroyed: list[bool] = []
        real_destroy = app.root.destroy
        app.root.destroy = lambda: (destroyed.append(True), real_destroy())

        with patch.object(app.clicker, "shutdown", side_effect=RuntimeError("boom")):
            with pytest.raises(RuntimeError):
                app._on_close()

        assert destroyed == [True], "the window must close"


def _descendants(widget):
    for child in widget.winfo_children():
        yield child
        yield from _descendants(child)


class TestRecordingAShortcut:
    """Pressing a shortcut to record it must not run it."""

    @pytest.fixture
    def recording(self, make_app):
        """An app with the dialog open on the toggle shortcut: (app, entry, dialog)."""
        from pyautoclick.ui.widgets.hotkey_entry import HotkeyEntry

        app = make_app({"language": "en", "hotkey_auto_toggle": "<f9>"})
        app._pointer_over_window = lambda: False
        app.root.deiconify()
        app.notebook.select(app.tabs["HotkeysTab"])
        app.root.update()
        entry = next(
            w for w in app.tabs["HotkeysTab"].winfo_children() if isinstance(w, HotkeyEntry)
        )
        entry._capture()
        dialog = next(w for w in app.root.winfo_children() if isinstance(w, tk.Toplevel))
        dialog.focus_force()
        app.root.update()
        return app, entry, dialog

    def test_active_shortcut_does_not_start_auto_mode(self, recording):
        app, _entry, _dialog = recording

        _press_combo(app, "<f9>")

        assert app.clicker.auto_running.is_set() is False, "recording must not start clicking"

    def test_emergency_stop_still_works(self, recording):
        app, _entry, _dialog = recording
        app.clicker.set_auto(True)

        _press_combo(app, "<ctrl>+<shift>+x")

        assert app.clicker.auto_running.is_set() is False, "the panic shortcut is never suspended"

    def test_combo_is_applied_once_the_key_is_released(self, recording):
        app, entry, dialog = recording

        dialog.event_generate("<KeyPress-F10>")
        _run_tk_for(app, 200)
        while_held = (bool(dialog.winfo_exists()), app.settings.hotkey_auto_toggle)
        dialog.event_generate("<KeyRelease-F10>")
        _run_tk_for(app, 200)

        assert while_held == (True, "<f9>"), "a held key would fire the new shortcut"
        assert not dialog.winfo_exists(), "the release closes the dialog"
        assert entry.var.get() == "<f10>", "the field shows the new combo"
        assert app.settings.hotkey_auto_toggle == "<f10>", "the new combo is saved"

    def test_release_generated_by_auto_repeat_does_not_close(self, recording):
        """X11 may report a held key as release + press pairs."""
        app, _entry, dialog = recording

        dialog.event_generate("<KeyPress-F10>")
        dialog.event_generate("<KeyRelease-F10>")
        _run_tk_for(app, 10)
        dialog.event_generate("<KeyPress-F10>")
        _run_tk_for(app, 200)

        assert dialog.winfo_exists(), "the key is still held"

    def test_releasing_the_modifier_first_does_not_close(self, recording):
        """F10 still held would fire a shortcut on F10 alone."""
        app, _entry, dialog = recording

        dialog.event_generate("<KeyPress-Control_L>")
        dialog.event_generate("<Control-KeyPress-F10>")
        dialog.event_generate("<KeyRelease-Control_L>")
        _run_tk_for(app, 200)
        while_held = bool(dialog.winfo_exists())
        dialog.event_generate("<KeyRelease-F10>")
        _run_tk_for(app, 200)

        assert while_held, "only the release of the recorded key closes the dialog"
        assert app.settings.hotkey_auto_toggle == "<ctrl>+<f10>", "the full combo is saved"

    def test_second_capture_is_ignored_while_one_is_open(self, recording):
        """Space pressed twice on the button; the first close would end the suspension."""
        app, entry, dialog = recording

        entry._capture()

        dialogs = [w for w in app.root.winfo_children() if isinstance(w, tk.Toplevel)]
        assert dialogs == [dialog], "one dialog at a time"

    def test_dialog_closes_even_if_the_release_is_never_seen(self, recording):
        app, _entry, dialog = recording

        dialog.event_generate("<KeyPress-F10>")
        _run_tk_for(app, CAPTURE_RELEASE_TIMEOUT_MS + 300)

        assert not dialog.winfo_exists(), "a lost release must not leave the dialog open"
        assert app.settings.hotkey_auto_toggle == "<f10>", "the combo is kept"

    @pytest.mark.parametrize("how", ["escape", "close", "destroyed"])
    def test_shortcuts_work_again_after_a_cancel(self, recording, how):
        app, _entry, dialog = recording

        if how == "escape":
            dialog.event_generate("<KeyPress-Escape>")
        elif how == "close":
            app.root.tk.call(*app.root.tk.splitlist(dialog.protocol("WM_DELETE_WINDOW")))
        else:
            dialog.destroy()
        app.root.update()
        _press_combo(app, "<f9>")

        assert app.settings.hotkey_auto_toggle == "<f9>", "a cancel changes nothing"
        assert app.clicker.auto_running.is_set() is True, "the shortcut must work again"

    def test_label_follows_the_modifiers_held(self, recording):
        app, _entry, dialog = recording
        label = next(w for w in dialog.winfo_children() if w.winfo_class() == "TLabel")
        prompt = label.cget("text")

        dialog.event_generate("<KeyPress-Control_L>")
        pressed = label.cget("text")
        dialog.event_generate("<KeyRelease-Control_L>")

        assert pressed == app._t("capture_inprogress", x="<ctrl>"), "Ctrl shows at once"
        assert label.cget("text") == prompt, "the prompt comes back once nothing is held"


class TestAboutLinks:
    def test_links_take_the_theme_color_after_each_toggle(self, make_app):
        from tkinter import ttk

        from pyautoclick.ui.widgets.link_label import LinkLabel

        app = make_app({"language": "en", "theme": "light"})
        links = [w for w in _descendants(app.tabs["AboutTab"]) if isinstance(w, LinkLabel)]
        forced = []
        for _ in range(3):
            # An explicit widget color (sv-ttk's palette) would win over the link style.
            forced += [str(w.cget(o)) for w in links for o in ("foreground", "background")]
            app._toggle_theme()
            app.root.update()
        app._change_language("fr")
        app.root.update()
        links = [w for w in _descendants(app.tabs["AboutTab"]) if isinstance(w, LinkLabel)]
        forced += [str(w.cget("foreground")) for w in links]

        assert links, "the About tab has links"
        assert set(forced) == {""}, "links must be colored by their style"
        assert ttk.Style().lookup("Link.TLabel", "foreground"), "the style has a color"

    def test_no_email_address_is_shown(self, make_app):
        app = make_app({"language": "en"})

        texts = [
            str(w.cget("text"))
            for w in _descendants(app.tabs["AboutTab"])
            if w.winfo_class() == "TLabel"
        ]

        assert not [t for t in texts if "@" in t], "the author's e-mail must not be published"


class TestLayout:
    @pytest.mark.parametrize("lang", ["fr", "de", "he"])
    def test_labels_do_not_touch_their_field(self, make_app, lang):
        app = make_app({"language": lang})
        app.root.deiconify()
        touching = []
        for name in ("HoldTab", "AutoTab", "HotkeysTab", "SettingsTab"):
            tab = app.tabs[name]
            app.notebook.select(tab)
            app.root.update()
            rows: dict[int, list] = {}
            for w in tab.grid_slaves():
                info = w.grid_info()
                if int(info["columnspan"]) == 1:
                    rows.setdefault(int(info["row"]), []).append(w)
            for pair in rows.values():
                left, right = sorted(pair, key=lambda w: w.winfo_x())
                if right.winfo_x() - (left.winfo_x() + left.winfo_width()) < 4:
                    touching.append((name, left, right))

        assert touching == [], "a gap must separate each label from its field"

    def test_language_list_shows_every_language(self, make_app):
        from pyautoclick.i18n import LANGUAGES

        app = make_app({"language": "en"})
        combo = next(
            w for w in app.tabs["SettingsTab"].winfo_children() if w.winfo_class() == "TCombobox"
        )

        assert int(combo.cget("height")) >= len(LANGUAGES), "no language may need scrolling"


class TestRightToLeft:
    def test_first_tab_is_selected_and_rightmost(self, make_app):
        app = make_app({"language": "he"})

        shown = [app.notebook.tab(i, "text") for i in app.notebook.tabs()]

        assert shown[-1] == app._t("tab_hold"), "tabs read from right to left"
        assert app.notebook.select() == str(app.tabs["HoldTab"]), "start on the first tab"

    def test_language_change_keeps_the_open_tab(self, make_app):
        app = make_app({"language": "en"})
        app.notebook.select(app.tabs["SettingsTab"])

        opened = []
        for lang in ("he", "fr"):
            app._change_language(lang)
            app.root.update()
            opened.append(app.notebook.select() == str(app.tabs["SettingsTab"]))

        assert opened == [True, True], "the Settings tab must stay open in both directions"

    def test_status_bar_shortcuts_keep_a_gap_from_the_theme_button(self, make_app):
        app = make_app({"language": "he"})
        app.root.deiconify()
        app.root.update()
        bar = app.status_bar
        button = bar.theme_btn
        right_of_button = [
            w.winfo_x()
            for w in bar.winfo_children()
            if w is not button and w.winfo_x() >= button.winfo_x() + button.winfo_width()
        ]

        gap = min(right_of_button) - (button.winfo_x() + button.winfo_width())

        assert gap >= 4, "the shortcuts must not touch the button"


def _record_engine_starts(app) -> list[bool]:
    """Every engine start that took effect, seen at the engine's own entry point."""
    starts: list[bool] = []
    real_set_auto = app.clicker.set_auto

    def set_auto(on: bool, **kwargs) -> None:
        real_set_auto(on, **kwargs)
        if on and app.clicker.auto_running.is_set():
            starts.append(True)

    app.clicker.set_auto = set_auto
    return starts


def _on_a_listener_thread(call) -> None:
    """Run ``call`` on another thread while the Tk thread is busy (it runs this test)."""
    errors: list[BaseException] = []

    def run() -> None:
        try:
            call()
        except Exception as exc:  # reported by the assertion below
            errors.append(exc)

    worker = threading.Thread(target=run)
    worker.start()
    worker.join(5)
    assert not worker.is_alive(), "the listener thread must not wait for the Tk thread"
    assert errors == [], "the listener thread must not call Tk"


class TestListenerThreadsNeverWaitForTk:
    """A listener waiting for a busy window handles no further input: neither the
    trigger release nor the emergency stop."""

    @pytest.mark.parametrize(
        "callback",
        [
            lambda app: app._hk_toggle_auto(),
            lambda app: app._hk_momentary_press(),
            lambda app: app._hk_momentary_release(),
            lambda app: app._hk_panic(),
            lambda app: app._on_button_seen(1, 2, "button", True),
            lambda app: app._on_auto_stopped(reason="limit"),
        ],
        ids=["toggle", "momentary-press", "momentary-release", "panic", "button", "auto-stopped"],
    )
    def test_callback_returns_while_the_window_is_busy(self, make_app, callback):
        app = make_app({"language": "en"})
        app._pointer_over_window = lambda: False

        _on_a_listener_thread(lambda: callback(app))

    def test_toggle_shortcut_stops_auto_mode_while_the_window_is_busy(self, make_app):
        app = make_app({"language": "en"})
        app.clicker.set_auto(True)

        _on_a_listener_thread(app._hk_toggle_auto)

        assert app.clicker.auto_running.is_set() is False, "the stop must not wait for Tk"

    def test_releasing_the_hold_shortcut_stops_while_the_window_is_busy(self, make_app):
        app = make_app({"language": "en"})
        app.clicker.set_auto(True)

        _on_a_listener_thread(app._hk_momentary_release)

        assert app.clicker.auto_running.is_set() is False, "the stop must not wait for Tk"

    def test_toggle_shortcut_starts_once_the_window_is_free(self, make_app, notifications):
        app = make_app({"language": "en", "notify_enabled": True})
        app._pointer_over_window = lambda: False

        _on_a_listener_thread(app._hk_toggle_auto)
        before = app.clicker.auto_running.is_set()
        _settle(app)

        assert before is False, "a start needs the pointer position, read by the Tk thread"
        assert app.clicker.auto_running.is_set() is True, "the start happens once Tk is free"
        assert notifications[-1][1] == app._t("notif_auto_started"), "and is notified"

    @pytest.mark.parametrize("starter", ["_hk_toggle_auto", "_hk_momentary_press"])
    @pytest.mark.parametrize("stopper", ["_hk_panic", "_hk_momentary_release"])
    def test_start_requested_before_a_stop_never_happens(
        self, make_app, notifications, starter, stopper
    ):
        """Shortcut pressed while the window is busy, nothing happens, then a stop."""
        app = make_app({"language": "en", "notify_enabled": True})
        app._pointer_over_window = lambda: False
        starts = _record_engine_starts(app)

        getattr(app, starter)()
        getattr(app, stopper)()
        _settle(app)

        started = [n for n in notifications if n[1] == app._t("notif_auto_started")]
        assert starts == [], "auto mode must not start, even for an instant"
        assert app._armed is None, "and no armed start is left"
        assert started == [], "a start that did not happen is not announced"

    @pytest.mark.parametrize("cycles", [1, 2, 3])
    def test_hold_shortcut_released_and_pressed_again_while_busy_keeps_clicking(
        self, make_app, cycles
    ):
        """Each stop bumps the engine generation: the follow-up of an earlier
        release must not take a later release for a start to cancel."""
        app = make_app({"language": "en"})
        app._pointer_over_window = lambda: False
        app.clicker.set_auto(True)

        for _ in range(cycles):
            app._hk_momentary_release()
            app._hk_momentary_press()
        _settle(app)

        assert app.clicker.auto_running.is_set() is True, "the key is down: auto mode clicks"

    @pytest.mark.parametrize("stopper", ["_hk_momentary_release", "_hk_panic", "_panic"])
    def test_stop_leaves_no_armed_start_shown(self, make_app, stopper):
        app = make_app({"language": "en"})
        app._pointer_over_window = lambda: True
        app.request_auto(True)
        armed = app._armed is not None

        getattr(app, stopper)()
        _settle(app)

        assert armed, "precondition: over the window, the start waits"
        assert app._armed is None, "the stop cancels the waiting start"
        assert app.tabs["AutoTab"].auto_var.get() is False, "and the checkbox shows 'off'"

    @pytest.mark.parametrize("stopper", ["_hk_panic", "_hk_momentary_release", "_hk_toggle_auto"])
    @pytest.mark.parametrize("starter", ["_hk_toggle_auto", "_hk_momentary_press"])
    def test_start_requested_after_a_stop_happens(self, make_app, stopper, starter):
        """A hold-to-click key released and pressed again within one poll must click again."""
        app = make_app({"language": "en"})
        app._pointer_over_window = lambda: False
        app.clicker.set_auto(True)

        getattr(app, stopper)()
        stopped = not app.clicker.auto_running.is_set()
        getattr(app, starter)()
        _settle(app)

        assert stopped, "precondition: the stop acted at once"
        assert app.clicker.auto_running.is_set() is True, "the later request must be honoured"

    def test_stop_by_shortcut_also_stops_what_the_window_started_meanwhile(self, make_app):
        """The checkbox's armed start fires between the key and the follow-up."""
        app = make_app({"language": "en"})
        over = [True]
        app._pointer_over_window = lambda: over[0]
        app.request_auto(True)

        app._hk_momentary_release()
        over[0] = False
        app.request_auto(True)
        _settle(app)

        assert app.clicker.auto_running.is_set() is False, "the stop covers that start too"
        assert app.tabs["AutoTab"].auto_var.get() is False, "the checkbox shows 'off'"

    def test_toggle_shortcut_stop_is_shown_and_notified(self, make_app, notifications):
        app = make_app({"language": "en", "notify_enabled": True})
        app.clicker.set_auto(True)
        app.tabs["AutoTab"].auto_var.set(True)

        app._hk_toggle_auto()
        _settle(app)

        assert app.tabs["AutoTab"].auto_var.get() is False, "the checkbox follows the engine"
        assert notifications[-1][1] == app._t("notif_auto_stopped"), "the stop is notified"

    def test_panic_shortcut_notifies_only_when_something_ran(self, make_app, notifications):
        app = make_app({"language": "en", "notify_enabled": True})

        app._hk_panic()
        _settle(app)

        assert notifications == [], "nothing was running: no emergency-stop notification"

    def test_hold_shortcut_pressed_and_released_while_busy_never_starts(self, make_app):
        app = make_app({"language": "en"})
        over = [True]
        app._pointer_over_window = lambda: over[0]

        app._hk_momentary_press()
        app._hk_momentary_release()
        _settle(app)
        over[0] = False
        app._refresh_state()

        assert app.clicker.auto_running.is_set() is False, "the key is up: nothing to start"
        assert app.tabs["AutoTab"].auto_var.get() is False, "the checkbox shows 'off'"

    def test_only_the_latest_mouse_event_is_shown(self, make_app):
        app = make_app({"language": "en"})
        test_tab = app.tabs["TestTab"]

        for n in range(500):
            app._on_button_seen(n, n, "Button.left", n % 2 == 0)
        app._on_button_seen(7, 9, "Button.button9", False)
        _settle(app)

        assert test_tab.button_var.get() == "Button.button9", "the last event is displayed"
        assert test_tab.pos_var.get() == "(7, 9)", "with its position"
        assert test_tab.state_var.get() == app._t("state_released"), "and its state"

    def test_failing_task_does_not_drop_the_following_ones(self, make_app):
        app = make_app({"language": "en"})
        ran: list[str] = []

        def fail() -> None:
            raise RuntimeError("task failed")

        app.post(fail)
        app.post(lambda: ran.append("next"))
        with pytest.raises(RuntimeError):
            app._drain_ui_queue()
        app._drain_ui_queue()

        assert ran == ["next"], "the task after a failing one runs at the next poll"

    def test_polling_goes_on_after_a_failing_task(self, make_app):
        app = make_app({"language": "en"})
        ran: list[str] = []

        def fail() -> None:
            raise RuntimeError("task failed")

        app.post(fail)
        _run_tk_for(app, 300)
        app.post(lambda: ran.append("later"))
        _run_tk_for(app, 300)

        assert ran == ["later"], "one failing task must not end the polling"

    def test_idle_app_polls_slowly_and_an_active_one_fast(self, make_app):
        from pyautoclick.ui.constants import UI_QUEUE_IDLE_POLL_MS, UI_QUEUE_POLL_MS

        app = make_app({"language": "en"})
        delays: list[int] = []
        real_after = app.root.after
        app.root.after = lambda ms, *args: (delays.append(ms), real_after(ms, *args))[1]

        app._poll_ui_queue()
        app.clicker.set_auto(True)
        app._poll_ui_queue()
        app.clicker.set_auto(False)
        app.post(lambda: None)
        app._poll_ui_queue()

        assert delays == [UI_QUEUE_IDLE_POLL_MS, UI_QUEUE_POLL_MS, UI_QUEUE_POLL_MS], (
            "slow when idle; fast while auto mode runs and right after a posted task"
        )

    def test_posted_tasks_run_without_an_explicit_drain(self, make_app):
        app = make_app({"language": "en"})
        ran: list[str] = []

        app.post(lambda: ran.append("done"))
        _run_tk_for(app, 200)

        assert ran == ["done"], "the Tk thread polls the queue by itself"


class TestLanguageChangeKeepsTheKeyboardListener:
    def test_listener_is_not_restarted(self, make_app):
        app = make_app({"language": "en"})
        listener = app.hotkey_manager.listener

        app._change_language("fr")
        app.root.update()

        assert app.hotkey_manager.listener is listener, "keys held must not be forgotten"

    def test_shortcut_labels_are_refilled(self, make_app):
        app = make_app({"language": "en", "hotkey_auto_toggle": "ctrl++", "hotkey_panic": "<f9>"})

        app._change_language("fr")
        app.root.update()

        assert "<f9>" in app.status_bar.hotkey_status_var.get(), "valid shortcuts stay listed"
        assert "ctrl++" not in app.status_bar.hotkey_status_var.get(), "invalid ones stay out"
        assert "ctrl++" in app.tabs["HotkeysTab"].error_var.get(), "the error is shown again"

    def test_held_hold_shortcut_still_stops_on_release(self, make_app):
        app = make_app({"language": "en", "hotkey_auto_momentary": "<ctrl>+<f7>"})
        app._pointer_over_window = lambda: False
        app.hotkey_manager._on_press("<ctrl_l>")
        app.hotkey_manager._on_press("<f7>")
        _settle(app)
        started = app.clicker.auto_running.is_set()

        app._change_language("fr")
        app.root.update()
        app.hotkey_manager._on_release("<f7>")

        assert started is True, "precondition: holding the shortcut clicks"
        assert app.clicker.auto_running.is_set() is False, "releasing it must stop"


class TestClosingTwice:
    def test_two_shutdown_requests_in_one_poll_close_once(self, make_app, caplog):
        """Two signals at once (a logout, a closed terminal) each post a shutdown."""
        app = make_app({"language": "en"})
        closes: list[bool] = []
        real_shutdown = app.clicker.shutdown
        app.clicker.shutdown = lambda: (closes.append(True), real_shutdown())[1]

        app.post(app._on_close)
        app.post(app._on_close)
        app._poll_ui_queue()

        assert closes == [True], "the second request must do nothing"
        assert not [r for r in caplog.records if r.levelname == "ERROR"], "and log no error"

    def test_tasks_posted_after_the_close_are_dropped(self, make_app):
        app = make_app({"language": "en"})
        ran: list[str] = []

        app._on_close()
        app.post(lambda: ran.append("late"))
        app._poll_ui_queue()

        assert ran == [], "nothing runs on a destroyed window"

    def test_second_direct_close_does_nothing(self, make_app):
        app = make_app({"language": "en"})
        closes: list[bool] = []
        real_shutdown = app.clicker.shutdown
        app.clicker.shutdown = lambda: (closes.append(True), real_shutdown())[1]

        app._on_close()
        app._on_close()

        assert closes == [True], "the widgets are gone: a second close must not touch them"

    def test_queue_is_no_longer_polled_once_closed(self, make_app):
        app = make_app({"language": "en"})

        app._on_close()
        timers_at_close = app.root.tk.call("after", "info")
        app._poll_ui_queue()

        assert app.root.tk.call("after", "info") == timers_at_close, (
            "a closed window must not schedule a new poll"
        )


class TestDuplicateShortcutInTheSettingsFile:
    """The dialog refuses a combination used twice; a file saved by 0.5.2 or
    edited by hand may still hold one."""

    @pytest.fixture
    def app(self, make_app):
        return make_app(
            {
                "language": "en",
                "hotkey_auto_toggle": "<ctrl>+<shift>+x",
                "hotkey_auto_momentary": "",
                "hotkey_panic": "<shift>+<ctrl>+x",
            }
        )

    def test_it_is_reported_in_the_shortcuts_tab(self, app):
        shown = app.tabs["HotkeysTab"].error_var.get()

        assert shown == app._t("combo_in_use", x="<shift>+<ctrl>+x"), "the user is told why"

    def test_it_is_listed_once_in_the_status_bar(self, app):
        listed = app.status_bar.hotkey_status_var.get()

        assert listed.count("x") == 1, "one combination, one entry"

    def test_message_survives_a_language_change(self, app):
        app._change_language("fr")
        app.root.update()

        shown = app.tabs["HotkeysTab"].error_var.get()
        assert shown == app._t("combo_in_use", x="<shift>+<ctrl>+x"), "shown again, translated"


class TestRightToLeftTabRow:
    def test_tabs_are_aligned_on_the_right(self, make_app):
        from tkinter import ttk

        from pyautoclick.ui.constants import RTL_NOTEBOOK_STYLE

        app = make_app({"language": "he"})

        assert str(app.notebook.cget("style")) == RTL_NOTEBOOK_STYLE, "RTL uses its own style"
        assert str(ttk.Style().lookup(RTL_NOTEBOOK_STYLE, "tabposition")) == "ne", (
            "whose tabs start at the right edge"
        )
