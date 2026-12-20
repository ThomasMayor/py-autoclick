"""Settings, engine and widgets stay in step: at start-up and at each control.

``Settings`` is the source of truth (CLAUDE.md, architecture invariants): a
saved value must reach the engine when the app starts, and a control must
change the setting, the engine and the file together. Each test drives one
widget the way Tk does when the user acts on it (``invoke``, the virtual events
of comboboxes and spinboxes) and reads the three places.

``gui`` tests: real ``App`` in a real Tk interpreter, opt-in and only under
``xvfb-run`` (see tests/conftest.py). The window stays withdrawn, so the
pointer is never over it and auto mode starts at once.
"""

from __future__ import annotations

import json
import tkinter as tk
from tkinter import ttk

import pytest
from pynput.mouse import Button

from pyautoclick.core.platform_capabilities import PlatformCapabilities
from pyautoclick.persistence.settings import Settings

pytestmark = pytest.mark.gui

# Every value differs from its default, and from the engine's own defaults.
SAVED = {
    "language": "en",
    "hold_enabled": False,
    "trigger": "button9",
    "action": "right",
    "cps": 33,
    "hold_jitter_ms": 7,
    "auto_action": "middle",
    "auto_interval_ms": 321,
    "auto_press_ms": 45,
    "auto_jitter_ms": 9,
    "auto_click_limit": 12,
    "auto_use_positions": True,
    "auto_positions": [[1, 2], [3, 4]],
}

IN_THE_ENGINE = {
    "hold_enabled": (lambda c: c.hold_enabled.is_set(), False),
    "trigger": (lambda c: c._trigger, Button.button9),
    "action": (lambda c: c._click_btn, Button.right),
    "cps": (lambda c: c._cps, 33),
    "hold_jitter_ms": (lambda c: c._hold_jitter_ms, 7),
    "auto_action": (lambda c: c._auto_btn, Button.middle),
    "auto_interval_ms": (lambda c: c._auto_interval_ms, 321),
    "auto_press_ms": (lambda c: c._auto_press_ms, 45),
    "auto_jitter_ms": (lambda c: c._auto_jitter_ms, 9),
    "auto_click_limit": (lambda c: c.auto_click_limit, 12),
    "auto_use_positions": (lambda c: c._use_positions, True),
    "auto_positions": (lambda c: c.positions, [(1, 2), (3, 4)]),
}


def _on_disk(tmp_config_dir) -> dict:
    return json.loads((tmp_config_dir / "config.json").read_text(encoding="utf-8"))


def _descendants(widget):
    for child in widget.winfo_children():
        yield child
        yield from _descendants(child)


def _widget_of(tab, variable: tk.Variable):
    """The widget of ``tab`` that shows the Tk variable ``variable``."""
    for widget in _descendants(tab):
        for option in ("variable", "textvariable"):
            try:
                bound = str(widget.cget(option))
            except tk.TclError:
                continue
            if bound == str(variable):
                return widget
    raise AssertionError(f"no widget of {type(tab).__name__} shows {variable}")


def _button(parent, text: str):
    return next(
        w for w in _descendants(parent) if w.winfo_class() == "TButton" and w.cget("text") == text
    )


def _choose(app, combobox, label: str) -> None:
    """Pick ``label`` in a combobox list, as a click on that line does."""
    values = list(combobox.cget("values"))
    assert label in values, f"{label!r} must be offered, the list has {values}"
    combobox.current(values.index(label))
    combobox.event_generate("<<ComboboxSelected>>")
    app.root.update()


def _spin_up(app, spinbox) -> None:
    """One click on the up arrow of a spinbox."""
    spinbox.event_generate("<<Increment>>")
    app.root.update()


def _run_tk_for(app, ms: int) -> None:
    """Process Tk events for ``ms`` of Tk time, without sleeping."""
    done: list[bool] = []
    app.root.after(ms, lambda: done.append(True))
    while not done:
        app.root.update()


class TestSavedSettingsReachTheEngineAtStart:
    @pytest.mark.parametrize("setting", sorted(IN_THE_ENGINE))
    def test_engine_uses_the_saved_value(self, make_app, setting):
        read, expected = IN_THE_ENGINE[setting]

        app = make_app(SAVED)

        assert read(app.clicker) == expected, (
            f"the saved {setting}={SAVED[setting]!r} must be what the engine uses after a start"
        )

    def test_start_does_not_rewrite_the_saved_values(self, make_app, tmp_config_dir):
        make_app(SAVED)

        on_disk = _on_disk(tmp_config_dir)

        assert {k: on_disk[k] for k in SAVED} == SAVED, "starting the app must keep the saved file"

    def test_widgets_show_the_saved_values(self, make_app):
        app = make_app(SAVED)
        hold, auto = app.tabs["HoldTab"], app.tabs["AutoTab"]

        shown = {
            "hold_enabled": hold.hold_enabled_var.get(),
            "trigger": hold.trigger_var.get(),
            "action": hold.action_var.get(),
            "cps": hold.cps_var.get(),
            "hold_jitter_ms": hold.hold_jitter_var.get(),
            "auto_action": auto.auto_action_var.get(),
            "auto_interval_ms": auto.auto_interval_var.get(),
            "auto_press_ms": auto.auto_press_var.get(),
            "auto_jitter_ms": auto.auto_jitter_var.get(),
            "auto_click_limit": auto.auto_limit_var.get(),
            "auto_use_positions": auto.use_positions_var.get(),
            "auto_positions": app.tabs["PositionsTab"].pos_listbox.size(),
        }

        assert shown == {
            **{k: v for k, v in SAVED.items() if k != "language"},
            "trigger": app._t("trigger_button9"),
            "action": app._t("action_right"),
            "auto_action": app._t("action_middle"),
            "auto_positions": 2,
        }, "every control must show the saved value"


class TestFirstStart:
    def test_defaults_reach_the_engine_and_the_file(self, make_app, tmp_config_dir):
        app = make_app()
        defaults = Settings()

        on_disk = _on_disk(tmp_config_dir)

        assert app.clicker._trigger == Button.button8, "the default trigger is armed"
        assert app.clicker._cps == defaults.cps, "the default click rate is used"
        assert on_disk["language"] == app.lang, "the detected language is saved at first start"
        assert on_disk["cps"] == defaults.cps, "the first start writes the defaults"


class TestHoldTabControls:
    def test_enable_checkbox(self, make_app, tmp_config_dir):
        app = make_app({"language": "en"})
        hold = app.tabs["HoldTab"]

        _widget_of(hold, hold.hold_enabled_var).invoke()

        assert app.clicker.hold_enabled.is_set() is False, "the engine must stop arming the trigger"
        assert app.settings.hold_enabled is False, "the setting must follow the checkbox"
        assert _on_disk(tmp_config_dir)["hold_enabled"] is False, "the choice must be saved"

    def test_disabled_hold_mode_ignores_its_trigger(self, make_app):
        app = make_app({"language": "en"})
        hold = app.tabs["HoldTab"]

        _widget_of(hold, hold.hold_enabled_var).invoke()
        app.clicker._on_click(0, 0, Button.button8, True)

        assert app.clicker.holding.is_set() is False, "an unticked hold mode must not click"

    def test_trigger_list(self, make_app, tmp_config_dir):
        app = make_app({"language": "en"})
        hold = app.tabs["HoldTab"]

        _choose(app, hold._trigger_cb, app._t("trigger_button9"))

        assert app.clicker._trigger == Button.button9, "the engine must watch the new trigger"
        assert app.settings.trigger == "button9", "the setting must follow the list"
        assert _on_disk(tmp_config_dir)["trigger"] == "button9", "the choice must be saved"

    def test_action_list(self, make_app, tmp_config_dir):
        app = make_app({"language": "en"})
        hold = app.tabs["HoldTab"]

        _choose(app, hold._action_cb, app._t("action_right"))

        assert app.clicker._click_btn == Button.right, "the engine must click the new button"
        assert app.settings.action == "right", "the setting must follow the list"
        assert _on_disk(tmp_config_dir)["action"] == "right", "the choice must be saved"

    def test_click_rate_spinbox(self, make_app, tmp_config_dir):
        app = make_app({"language": "en", "cps": 20})
        hold = app.tabs["HoldTab"]

        _spin_up(app, _widget_of(hold, hold.cps_var))

        assert app.clicker._cps == 21, "the engine must click at the new rate"
        assert app.settings.cps == 21, "the setting must follow the field"
        assert _on_disk(tmp_config_dir)["cps"] == 21, "the rate must be saved"

    def test_click_rate_slider(self, make_app, tmp_config_dir):
        app = make_app({"language": "en", "cps": 20})
        hold = app.tabs["HoldTab"]

        hold._cps_scale.set(40)
        app.root.update()

        assert app.clicker._cps == 40, "the engine must click at the new rate"
        assert app.settings.cps == 40, "the setting must follow the slider"
        assert hold.cps_var.get() == 40, "the field next to the slider must follow it"
        assert _on_disk(tmp_config_dir)["cps"] == 40, "the rate must be saved"

    def test_jitter_spinbox(self, make_app, tmp_config_dir):
        app = make_app({"language": "en", "hold_jitter_ms": 10})
        hold = app.tabs["HoldTab"]

        _spin_up(app, _widget_of(hold, hold.hold_jitter_var))
        new = hold.hold_jitter_var.get()

        assert new > 10, "the arrow must raise the value"
        assert app.clicker._hold_jitter_ms == new, "the engine must use the new jitter"
        assert app.settings.hold_jitter_ms == new, "the setting must follow the field"
        assert _on_disk(tmp_config_dir)["hold_jitter_ms"] == new, "the jitter must be saved"


class TestAutoTabControls:
    def test_enable_checkbox_starts_and_stops_the_engine(self, make_app):
        app = make_app({"language": "en"})
        auto = app.tabs["AutoTab"]
        checkbox = _widget_of(auto, auto.auto_var)

        checkbox.invoke()
        after_tick = app.clicker.auto_running.is_set()
        checkbox.invoke()

        assert after_tick is True, "ticking the box must start auto mode"
        assert app.clicker.auto_running.is_set() is False, "unticking it must stop auto mode"

    def test_action_list(self, make_app, tmp_config_dir):
        app = make_app({"language": "en"})
        auto = app.tabs["AutoTab"]

        _choose(app, _widget_of(auto, auto.auto_action_var), app._t("action_middle"))

        assert app.clicker._auto_btn == Button.middle, "the engine must click the new button"
        assert app.settings.auto_action == "middle", "the setting must follow the list"
        assert _on_disk(tmp_config_dir)["auto_action"] == "middle", "the choice must be saved"

    @pytest.mark.parametrize(
        ("variable", "setting", "read"),
        [
            ("auto_interval_var", "auto_interval_ms", lambda c: c._auto_interval_ms),
            ("auto_press_var", "auto_press_ms", lambda c: c._auto_press_ms),
            ("auto_jitter_var", "auto_jitter_ms", lambda c: c._auto_jitter_ms),
            ("auto_limit_var", "auto_click_limit", lambda c: c.auto_click_limit),
        ],
        ids=["interval", "press", "jitter", "limit"],
    )
    def test_number_field(self, make_app, tmp_config_dir, variable, setting, read):
        app = make_app({"language": "en", setting: 50})
        auto = app.tabs["AutoTab"]
        var = getattr(auto, variable)

        _spin_up(app, _widget_of(auto, var))
        new = var.get()

        assert new > 50, "the arrow must raise the value"
        assert read(app.clicker) == new, f"the engine must use the new {setting}"
        assert getattr(app.settings, setting) == new, "the setting must follow the field"
        assert _on_disk(tmp_config_dir)[setting] == new, "the value must be saved"

    def test_positions_checkbox(self, make_app, tmp_config_dir):
        app = make_app({"language": "en", "auto_positions": [[5, 5]]})
        auto = app.tabs["AutoTab"]

        _widget_of(auto, auto.use_positions_var).invoke()

        assert app.clicker._use_positions is True, "the engine must go to the saved positions"
        assert app.settings.auto_use_positions is True, "the setting must follow the checkbox"
        assert _on_disk(tmp_config_dir)["auto_use_positions"] is True, "the choice must be saved"


class TestPositionsTurnedOffWhileRunning:
    """README, Safety: clicks that would now land where the pointer is, on the
    app's own window, wait until the pointer has left it."""

    @pytest.fixture
    def running_on_positions(self, make_app):
        """Auto mode clicking on a saved position, the pointer over the app's window."""
        app = make_app(
            {"language": "en", "auto_use_positions": True, "auto_positions": [[5, 5]]},
            capabilities=PlatformCapabilities("linux", "x11", True, True),
        )
        if app.root.tk.call("tk", "windowingsystem") != "x11":
            pytest.skip("pointer warping is only reliable on X11")
        app.root.deiconify()
        app.root.geometry("+0+0")
        app.root.update()
        self._warp(app, 60, 60)
        auto = app.tabs["AutoTab"]
        _widget_of(auto, auto.auto_var).invoke()
        assert app.clicker.auto_running.is_set(), "precondition: clicks on positions start at once"
        yield app
        # Tk 8.6 without a window manager: a root destroyed after the pointer was
        # warped out of it makes a later `focus -force` in the process crash.
        self._warp(app, 60, 60)

    @staticmethod
    def _warp(app, x: int, y: int) -> None:
        app.root.event_generate("<Motion>", warp=True, x=x, y=y)
        app.root.update()

    def test_unticking_the_positions_box_stops_the_clicks(self, running_on_positions):
        app = running_on_positions
        auto = app.tabs["AutoTab"]

        _widget_of(auto, auto.use_positions_var).invoke()
        app._refresh_state()

        assert app.clicker.auto_running.is_set() is False, "no click on our own window"
        assert auto.auto_var.get() is True, "auto mode is still asked for"
        assert app.status_bar.status_var.get() == app._t("status_auto_armed"), (
            "the status must say that the clicks wait for the pointer to leave"
        )

    def test_clicks_resume_once_the_pointer_has_left(self, running_on_positions):
        app = running_on_positions
        auto = app.tabs["AutoTab"]

        _widget_of(auto, auto.use_positions_var).invoke()
        self._warp(app, app.root.winfo_width() + 200, 60)
        app._refresh_state()

        assert app.clicker.auto_running.is_set() is True, "auto mode goes on outside the window"


class TestPositionsTabControls:
    def test_remove_button(self, make_app, tmp_config_dir):
        app = make_app({"language": "en", "auto_positions": [[1, 1], [2, 2], [3, 3]]})
        tab = app.tabs["PositionsTab"]
        tab.pos_listbox.selection_set(1)

        _button(tab, app._t("btn_remove")).invoke()

        assert app.clicker.positions == [(1, 1), (3, 3)], "the engine must forget that position"
        assert app.settings.auto_positions == [(1, 1), (3, 3)], "the setting must follow"
        assert _on_disk(tmp_config_dir)["auto_positions"] == [[1, 1], [3, 3]], "saved"
        assert tab.pos_listbox.size() == 2, "the list must show what is left"

    def test_clear_button(self, make_app, tmp_config_dir):
        app = make_app({"language": "en", "auto_positions": [[1, 1], [2, 2]]})
        tab = app.tabs["PositionsTab"]

        _button(tab, app._t("btn_clear")).invoke()

        assert app.clicker.positions == [], "the engine must forget every position"
        assert app.settings.auto_positions == [], "the setting must follow"
        assert _on_disk(tmp_config_dir)["auto_positions"] == [], "the empty list must be saved"
        assert tab.pos_listbox.size() == 0, "the list must be empty"

    def test_add_button_records_the_pointer_after_the_delay(
        self, make_app, tmp_config_dir, monkeypatch
    ):
        monkeypatch.setattr("pyautoclick.ui.tabs.positions.POSITION_CAPTURE_DELAY_MS", 20)
        app = make_app({"language": "en"})
        tab = app.tabs["PositionsTab"]
        app.clicker.controller.position = (123, 45)

        _button(tab, app._t("btn_add_delayed")).invoke()
        at_once = app.clicker.positions
        _run_tk_for(app, 200)

        assert at_once == [], "the button's own position must not be recorded"
        assert app.clicker.positions == [(123, 45)], "the engine gets where the pointer is then"
        assert app.settings.auto_positions == [(123, 45)], "the setting must follow"
        assert _on_disk(tmp_config_dir)["auto_positions"] == [[123, 45]], "saved"


class TestSettingsTabControls:
    def test_language_list(self, make_app, tmp_config_dir):
        from pyautoclick.i18n import LANG_LABELS

        app = make_app({"language": "en"})
        tab = app.tabs["SettingsTab"]

        _choose(app, _widget_of(tab, tab.lang_var), LANG_LABELS["fr"])

        assert app.lang == "fr", "the app must switch language"
        assert app.settings.language == "fr", "the setting must follow the list"
        assert _on_disk(tmp_config_dir)["language"] == "fr", "the language must be saved"
        assert app.notebook.tab(app.tabs["HoldTab"], "text") == "Mode maintenu", (
            "the window must be rebuilt in French"
        )

    def test_notification_checkbox(self, make_app, tmp_config_dir):
        app = make_app({"language": "en", "notify_enabled": True})
        tab = app.tabs["SettingsTab"]

        _widget_of(tab, tab.notify_var).invoke()

        assert app.settings.notify_enabled is False, "the setting must follow the checkbox"
        assert _on_disk(tmp_config_dir)["notify_enabled"] is False, "the choice must be saved"


class TestThemeButton:
    def test_theme_button(self, make_app, tmp_config_dir):
        app = make_app({"language": "en", "theme": "dark"})
        style = ttk.Style(app.root)
        at_start = style.theme_use()

        app.status_bar.theme_btn.invoke()

        assert app.settings.theme == "light", "the button must switch the theme"
        assert _on_disk(tmp_config_dir)["theme"] == "light", "the theme must be saved"
        assert at_start.endswith("dark"), "precondition: the saved dark theme is shown at start"
        assert style.theme_use().endswith("light"), "the window must be redrawn in the light theme"


class TestNotificationsFollowTheSetting:
    """Each notification the app can send, with the toggle on and off."""

    @staticmethod
    def _start_from_the_checkbox(app) -> None:
        auto = app.tabs["AutoTab"]
        _widget_of(auto, auto.auto_var).invoke()

    def test_start_is_notified_when_enabled(self, make_app, notifications):
        app = make_app({"language": "en", "notify_enabled": True})

        self._start_from_the_checkbox(app)

        assert notifications == [(app._t("app_title"), app._t("notif_auto_started"))], (
            "a start must be notified when notifications are on"
        )

    def test_nothing_is_sent_when_disabled_in_the_saved_settings(self, make_app, notifications):
        app = make_app({"language": "en", "notify_enabled": False})

        self._start_from_the_checkbox(app)
        app._panic()

        assert app.settings.notify_enabled is False, "the saved 'off' must be loaded"
        assert app.tabs["SettingsTab"].notify_var.get() is False, "the checkbox must show 'off'"
        assert notifications == [], "nothing may be sent while notifications are off"

    def test_nothing_is_sent_once_the_box_is_unticked(self, make_app, notifications):
        app = make_app({"language": "en", "notify_enabled": True})
        tab = app.tabs["SettingsTab"]

        _widget_of(tab, tab.notify_var).invoke()
        self._start_from_the_checkbox(app)

        assert notifications == [], "the toggle must act at once, without a restart"


class TestSavedTogglesSurviveARestart:
    """The file written by one run is what the next run loads."""

    @pytest.mark.parametrize(
        ("tab_name", "variable", "setting"),
        [
            ("HoldTab", "hold_enabled_var", "hold_enabled"),
            ("SettingsTab", "notify_var", "notify_enabled"),
            ("AutoTab", "use_positions_var", "auto_use_positions"),
        ],
    )
    def test_checkbox_state_is_there_at_the_next_start(self, make_app, tab_name, variable, setting):
        first = make_app({"language": "en"})
        tab = first.tabs[tab_name]
        before = getattr(first.settings, setting)
        _widget_of(tab, getattr(tab, variable)).invoke()
        first._on_close()

        second = make_app()

        assert getattr(second.settings, setting) is (not before), (
            f"{setting} changed in one run must be loaded by the next"
        )
        assert getattr(second.tabs[tab_name], variable).get() is (not before), (
            "and its checkbox must show it"
        )
