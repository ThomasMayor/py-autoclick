"""App wiring between Settings, the engine and the Tk widgets.

These tests build the real ``App`` in a real Tk interpreter (the fake pynput
from conftest replaces only the input backend). They open windows, take the
focus and warp the pointer, so they are opt-in (``PYAUTOCLICK_GUI_TESTS=1``,
see conftest) and must run on a private virtual display (``xvfb-run``).
Notifications are captured, never sent to the desktop.
"""

from __future__ import annotations

import gc
import json
import tkinter as tk
from unittest.mock import patch

import pytest

from pyautoclick.persistence.settings import Settings

pytestmark = pytest.mark.gui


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
            pytest.skip(f"no display for Tk: {exc}")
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
            root.destroy()
        except tk.TclError:
            pass
    gc.collect()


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


def _press_combo(app, combo: str) -> None:
    keys = [k for k in combo.split("+") if k]
    for k in keys:
        app.hotkey_manager._on_press(k)
    for k in reversed(keys):
        app.hotkey_manager._on_release(k)
    app.root.update()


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
        app.root.update()

        assert app.tabs["AutoTab"].auto_var.get() is False, "a limit stop must untick auto"

    def test_backend_error_is_shown_until_next_start(self, make_app, notifications):
        app = make_app({"language": "en", "notify_enabled": True})
        app.clicker.set_auto(True)

        app.clicker._stop_auto(reason="error")
        app.root.update()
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
        return app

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
        app.root.update()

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
