"""Numbers typed in the Hold and Auto tabs reach the engine and the config file.

A typed value used to be applied only on Enter or when the field lost the
focus: started by a shortcut (which moves no focus), auto mode ran at the old
rate while the field showed the new one. ``gui`` tests (opt-in, only under
``xvfb-run``, see conftest).
"""

from __future__ import annotations

import pytest

from pyautoclick.core.limits import SETTING_BOUNDS
from pyautoclick.ui.constants import CPS_SLIDER_MAX, TYPED_VALUE_APPLY_MS

pytestmark = pytest.mark.gui

AFTER_THE_PAUSE_MS = TYPED_VALUE_APPLY_MS + 300


def _spinbox(tab, var):
    return next(
        w
        for w in _descendants(tab)
        if w.winfo_class() == "TSpinbox" and str(w.cget("textvariable")) == str(var)
    )


def _descendants(widget):
    for child in widget.winfo_children():
        yield child
        yield from _descendants(child)


def _type(app, tab, var, text: str):
    """Replace the content of the field bound to ``var``, as typing does: no
    Enter, no focus change."""
    app.root.deiconify()
    app.notebook.select(tab)
    spin = _spinbox(tab, var)
    spin.focus_force()
    app.root.update()
    spin.delete(0, "end")
    spin.insert(0, text)
    app.root.update()
    return spin


@pytest.fixture
def config_writes(monkeypatch):
    """Every replacement of the config file on disk (``os.replace``)."""
    import os

    writes: list[str] = []
    real_replace = os.replace

    def replace(src, dst):
        writes.append(str(dst))
        return real_replace(src, dst)

    monkeypatch.setattr("os.replace", replace)
    return writes


class TestTypedValueIsAppliedAfterAPause:
    def test_interval_reaches_engine_and_file_without_enter(self, make_app, run_tk, saved_config):
        app = make_app({"language": "en", "auto_interval_ms": 5})
        auto = app.tabs["AutoTab"]

        spin = _type(app, auto, auto.auto_interval_var, "2000")
        at_once = app.clicker._auto_interval_ms
        run_tk(app, AFTER_THE_PAUSE_MS)

        assert at_once == 5, "nothing is applied while the user may still be typing"
        assert app.clicker._auto_interval_ms == 2000, "the engine uses the value on screen"
        assert app.settings.auto_interval_ms == 2000, "the setting follows"
        assert saved_config()["auto_interval_ms"] == 2000, "and it is saved"
        assert spin.get() == "2000", "the field is left as typed"

    @pytest.mark.parametrize(
        ("var_name", "setting", "engine_attr"),
        [
            ("auto_press_var", "auto_press_ms", "_auto_press_ms"),
            ("auto_jitter_var", "auto_jitter_ms", "_auto_jitter_ms"),
            ("auto_limit_var", "auto_click_limit", "_auto_click_limit"),
        ],
    )
    def test_every_auto_field_is_applied(self, make_app, run_tk, var_name, setting, engine_attr):
        app = make_app({"language": "en"})
        auto = app.tabs["AutoTab"]

        _type(app, auto, getattr(auto, var_name), "42")
        run_tk(app, AFTER_THE_PAUSE_MS)

        assert getattr(app.clicker, engine_attr) == 42, f"{setting}: the engine uses the value"
        assert getattr(app.settings, setting) == 42, f"{setting}: the setting follows"

    def test_hold_fields_are_applied_and_the_slider_follows(self, make_app, run_tk):
        app = make_app({"language": "en", "cps": 15})
        hold = app.tabs["HoldTab"]

        _type(app, hold, hold.cps_var, "120")
        _type(app, hold, hold.hold_jitter_var, "7")
        run_tk(app, AFTER_THE_PAUSE_MS)

        assert (app.clicker._cps, app.settings.cps) == (120, 120), "the typed rate is used"
        assert int(float(hold._cps_scale.get())) == CPS_SLIDER_MAX, "the slider shows its maximum"
        assert app.clicker._hold_jitter_ms == 7, "the typed variation is used"

    def test_value_out_of_range_is_clamped_in_the_field_too(self, make_app, run_tk):
        app = make_app({"language": "en"})
        auto = app.tabs["AutoTab"]

        spin = _type(app, auto, auto.auto_interval_var, "900000")
        run_tk(app, AFTER_THE_PAUSE_MS)

        assert app.clicker._auto_interval_ms == 600_000, "the engine gets the nearest bound"
        assert spin.get() == "600000", "the field shows the value in use"

    @pytest.mark.parametrize("typed", ["", "abc", "-"])
    def test_unparsable_text_is_left_alone_until_enter_or_focus_out(self, make_app, run_tk, typed):
        app = make_app({"language": "en", "auto_interval_ms": 250})
        auto = app.tabs["AutoTab"]

        spin = _type(app, auto, auto.auto_interval_var, typed)
        run_tk(app, AFTER_THE_PAUSE_MS)
        after_pause = spin.get()
        spin.event_generate("<Return>")
        app.root.update()

        assert after_pause == typed, "the user may still be typing: no revert on a pause"
        assert spin.get() == "250", "Enter reverts unparsable text to the setting"
        assert app.clicker._auto_interval_ms == 250, "the engine keeps the setting"

    def test_each_key_restarts_the_pause(self, make_app, run_tk):
        """Keys typed for longer than the pause, each well within it of the last."""
        app = make_app({"language": "en", "auto_interval_ms": 5})
        auto = app.tabs["AutoTab"]
        spin = _type(app, auto, auto.auto_interval_var, "2")
        between_keys = TYPED_VALUE_APPLY_MS // 4
        while_typing = []

        for digit in "00000":
            run_tk(app, between_keys)
            while_typing.append(app.clicker._auto_interval_ms)
            spin.insert("end", digit)
        run_tk(app, AFTER_THE_PAUSE_MS)

        assert between_keys * 5 > TYPED_VALUE_APPLY_MS, "the typing outlasts one pause"
        assert while_typing == [5] * 5, "a half-typed number is not applied while keys keep coming"
        assert app.clicker._auto_interval_ms == 200_000, "the pause after the last key applies it"

    def test_pending_value_does_not_outlive_the_tab(self, make_app, orphan_timers):
        """A language change rebuilds the tabs while a typed value waits."""
        app = make_app({"language": "en", "auto_interval_ms": 5})
        auto = app.tabs["AutoTab"]
        _type(app, auto, auto.auto_interval_var, "2000")

        app._change_language("fr")

        assert orphan_timers(app) == [], "no timer of the destroyed tab is left"


class TestTypedValueIsAppliedBeforeAutoStarts:
    def test_shortcut_start_right_after_typing_uses_the_typed_interval(self, make_app, settle):
        app = make_app({"language": "en", "auto_interval_ms": 5, "hotkey_auto_toggle": "<f9>"})
        app._pointer_over_window = lambda: False
        auto = app.tabs["AutoTab"]
        intervals_at_start: list[int] = []
        real_set_auto = app.clicker.set_auto

        def set_auto(on: bool, **kwargs) -> None:
            if on:
                intervals_at_start.append(app.clicker._auto_interval_ms)
            real_set_auto(on, **kwargs)

        app.clicker.set_auto = set_auto
        _type(app, auto, auto.auto_interval_var, "2000")

        app.hotkey_manager._on_press("<f9>")
        app.hotkey_manager._on_release("<f9>")
        settle(app)

        assert app.clicker.auto_running.is_set(), "precondition: the shortcut started auto mode"
        assert intervals_at_start == [2000], "auto mode must start at the rate on screen"
        assert app.settings.auto_interval_ms == 2000, "the setting follows"

    def test_start_leaves_unparsable_text_alone(self, make_app):
        app = make_app({"language": "en", "auto_interval_ms": 250})
        app._pointer_over_window = lambda: False
        auto = app.tabs["AutoTab"]
        spin = _type(app, auto, auto.auto_interval_var, "abc")

        app.request_auto(True)

        assert app.clicker.auto_running.is_set(), "auto mode starts with the current setting"
        assert app.clicker._auto_interval_ms == 250, "which is unchanged"
        assert spin.get() == "abc", "the text is not reverted behind the user's back"


class TestNoSaveWithoutAChange:
    def test_enter_on_an_unchanged_value_does_not_write_the_file(self, make_app, config_writes):
        app = make_app({"language": "en", "auto_interval_ms": 250})
        auto = app.tabs["AutoTab"]
        spin = _type(app, auto, auto.auto_interval_var, "250")
        config_writes.clear()

        spin.event_generate("<Return>")
        app.root.update()

        assert config_writes == [], "nothing changed: nothing to save"

    def test_pause_after_typing_the_same_value_does_not_write_the_file(
        self, make_app, run_tk, config_writes
    ):
        app = make_app({"language": "en", "auto_interval_ms": 250})
        auto = app.tabs["AutoTab"]
        _type(app, auto, auto.auto_interval_var, "250")
        config_writes.clear()

        run_tk(app, AFTER_THE_PAUSE_MS)

        assert config_writes == [], "nothing changed: nothing to save"

    def test_a_changed_value_is_written_once(self, make_app, run_tk, config_writes):
        app = make_app({"language": "en", "auto_interval_ms": 250})
        auto = app.tabs["AutoTab"]
        spin = _type(app, auto, auto.auto_interval_var, "300")
        config_writes.clear()

        run_tk(app, AFTER_THE_PAUSE_MS)
        spin.event_generate("<Return>")
        app.root.update()

        assert len(config_writes) == 1, "one change, one save: Enter after the pause adds none"


def _intervals_at_each_start(app) -> list[int]:
    """Fills with the engine interval at each start of auto mode."""
    intervals: list[int] = []
    real_set_auto = app.clicker.set_auto

    def set_auto(on: bool, **kwargs) -> None:
        if on:
            intervals.append(app.clicker._auto_interval_ms)
        real_set_auto(on, **kwargs)

    app.clicker.set_auto = set_auto
    return intervals


class TestRunningAutoModeNeverGetsAHalfTypedNumber:
    """A "2" typed on the way to "2000" must not make a running auto mode click
    every 2 ms because the typing paused."""

    def test_pause_in_typing_while_auto_mode_runs_changes_nothing(
        self, make_app, run_tk, config_writes
    ):
        app = make_app({"language": "en", "auto_interval_ms": 1000})
        app._pointer_over_window = lambda: False
        auto = app.tabs["AutoTab"]
        app.request_auto(True)
        config_writes.clear()

        spin = _type(app, auto, auto.auto_interval_var, "2")
        run_tk(app, AFTER_THE_PAUSE_MS)

        assert app.clicker.auto_running.is_set(), "precondition: auto mode is running"
        assert app.clicker._auto_interval_ms == 1000, "the clicks in progress keep their rate"
        assert app.settings.auto_interval_ms == 1000, "the setting is unchanged"
        assert config_writes == [], "and nothing is saved"
        assert spin.get() == "2", "the field is left as typed"

    def test_enter_applies_the_number_while_auto_mode_runs(self, make_app):
        app = make_app({"language": "en", "auto_interval_ms": 1000})
        app._pointer_over_window = lambda: False
        auto = app.tabs["AutoTab"]
        app.request_auto(True)
        spin = _type(app, auto, auto.auto_interval_var, "2000")

        spin.event_generate("<Return>")
        app.root.update()

        assert app.clicker.auto_running.is_set(), "precondition: auto mode is running"
        assert app.clicker._auto_interval_ms == 2000, "a confirmed number is used at once"

    def test_number_is_applied_once_auto_mode_has_stopped(self, make_app, run_tk, saved_config):
        app = make_app({"language": "en", "auto_interval_ms": 1000})
        app._pointer_over_window = lambda: False
        auto = app.tabs["AutoTab"]
        app.request_auto(True)
        _type(app, auto, auto.auto_interval_var, "2000")
        run_tk(app, AFTER_THE_PAUSE_MS)
        while_running = app.clicker._auto_interval_ms

        app.request_auto(False)
        run_tk(app, AFTER_THE_PAUSE_MS)

        assert while_running == 1000, "precondition: nothing was applied while it ran"
        assert app.clicker._auto_interval_ms == 2000, "the number on screen is the one in use"
        assert saved_config()["auto_interval_ms"] == 2000, "and it is saved"

    def test_hold_mode_gets_the_number_after_the_pause_as_usual(self, make_app, run_tk):
        """Hold mode starts on the mouse listener, which cannot read the fields:
        only the pause brings it a number typed just before the button went down."""
        app = make_app({"language": "en", "cps": 15})
        hold = app.tabs["HoldTab"]
        _type(app, hold, hold.cps_var, "120")
        app.clicker._on_click(0, 0, app.clicker._trigger, True)

        run_tk(app, AFTER_THE_PAUSE_MS)

        assert app.clicker.holding.is_set(), "precondition: hold mode is clicking"
        assert app.clicker._cps == 120, "the rate on screen is the one in use"

    def test_armed_start_uses_the_number_typed_while_it_waited(self, make_app):
        """Requested with the pointer over the window, auto mode starts when
        the pointer leaves: possibly within the pause of a number just typed."""
        app = make_app({"language": "en", "auto_interval_ms": 1000})
        over_window = [True]
        app._pointer_over_window = lambda: over_window[0]
        auto = app.tabs["AutoTab"]
        intervals = _intervals_at_each_start(app)
        app.request_auto(True)
        _type(app, auto, auto.auto_interval_var, "2000")
        armed = app._armed is not None

        over_window[0] = False
        app._refresh_state()

        assert armed, "precondition: the start was waiting for the pointer to leave"
        assert app.clicker.auto_running.is_set(), "precondition: auto mode has started"
        assert intervals == [2000], "auto mode starts at the rate on screen"


class TestNumberBelowTheMinimum:
    """A "0" may be the first key of "05": a pause must not turn it into "1"."""

    def test_pause_leaves_it_alone(self, make_app, run_tk):
        app = make_app({"language": "en", "auto_interval_ms": 250})
        auto = app.tabs["AutoTab"]

        spin = _type(app, auto, auto.auto_interval_var, "0")
        run_tk(app, AFTER_THE_PAUSE_MS)
        after_zero = (spin.get(), app.clicker._auto_interval_ms)
        spin.insert("end", "5")
        run_tk(app, AFTER_THE_PAUSE_MS)

        assert after_zero == ("0", 250), "nothing is applied or rewritten while 0 may grow"
        assert app.clicker._auto_interval_ms == 5, "the next digit completes the number: 5, not 15"

    def test_enter_clamps_it(self, make_app):
        app = make_app({"language": "en", "auto_interval_ms": 250})
        auto = app.tabs["AutoTab"]
        spin = _type(app, auto, auto.auto_interval_var, "0")

        spin.event_generate("<Return>")
        app.root.update()

        assert spin.get() == "1", "the field shows the nearest allowed value"
        assert app.clicker._auto_interval_ms == 1, "which the engine uses"

    def test_start_clamps_it_and_shows_the_value_in_use(self, make_app):
        app = make_app({"language": "en", "auto_interval_ms": 250})
        app._pointer_over_window = lambda: False
        auto = app.tabs["AutoTab"]
        intervals = _intervals_at_each_start(app)
        spin = _type(app, auto, auto.auto_interval_var, "0")

        app.request_auto(True)

        assert intervals == [1], "auto mode starts at the nearest allowed value"
        assert spin.get() == "1", "and the field shows it"


class TestLeavingTheField:
    def test_number_is_applied_at_once(self, make_app):
        app = make_app({"language": "en", "auto_interval_ms": 250})
        auto = app.tabs["AutoTab"]
        _type(app, auto, auto.auto_interval_var, "300")
        before = app.clicker._auto_interval_ms

        _spinbox(auto, auto.auto_press_var).focus_force()
        app.root.update()

        assert before == 250, "precondition: not applied while the field has the focus"
        assert app.clicker._auto_interval_ms == 300, "leaving the field applies the number"

    def test_unparsable_text_is_reverted(self, make_app):
        app = make_app({"language": "en", "auto_interval_ms": 250})
        auto = app.tabs["AutoTab"]
        spin = _type(app, auto, auto.auto_interval_var, "abc")

        _spinbox(auto, auto.auto_press_var).focus_force()
        app.root.update()

        assert spin.get() == "250", "leaving the field puts the setting back"
        assert app.clicker._auto_interval_ms == 250, "the engine keeps the setting"


class TestTextIsLeftAsTyped:
    def test_pause_does_not_rewrite_a_number_in_range(self, make_app, run_tk):
        """Only a clamped value is rewritten while the user may still be typing."""
        app = make_app({"language": "en", "auto_interval_ms": 250})
        auto = app.tabs["AutoTab"]

        spin = _type(app, auto, auto.auto_interval_var, "007")
        run_tk(app, AFTER_THE_PAUSE_MS)

        assert app.clicker._auto_interval_ms == 7, "the number is applied"
        assert spin.get() == "007", "and the text is left as typed"


class TestNumberIsReadInBaseTen:
    """Read through the Tk variable, Tk 8.6 takes a leading zero for octal."""

    @pytest.mark.parametrize(
        ("typed", "expected"), [("0500", 500), ("010", 10), ("08", 8), (" 250 ", 250)]
    )
    def test_leading_zero_is_not_octal(self, make_app, typed, expected):
        app = make_app({"language": "en", "auto_interval_ms": 100})
        auto = app.tabs["AutoTab"]

        spin = _type(app, auto, auto.auto_interval_var, typed)
        spin.event_generate("<Return>")
        app.root.update()

        assert app.settings.auto_interval_ms == expected, f"{typed!r} is {expected} in base ten"
        assert spin.get() == str(expected), "the field shows the value in use"

    def test_negative_number_is_read_then_raised_to_the_minimum(self, make_app):
        app = make_app({"language": "en", "auto_interval_ms": 100})
        auto = app.tabs["AutoTab"]
        minimum = SETTING_BOUNDS["auto_interval_ms"].lo

        spin = _type(app, auto, auto.auto_interval_var, "-5")
        spin.event_generate("<Return>")
        app.root.update()

        assert app.settings.auto_interval_ms == minimum, "-5 is a number, below the minimum"
        assert spin.get() == str(minimum), "the field shows the value in use"

    @pytest.mark.parametrize(
        "typed",
        ["0x10", "1e3", "0o17", "12.5", "1_000", "+50", "\u0661\u0662\u0660", "\uff11\uff12"],
    )
    def test_other_notations_are_not_numbers(self, make_app, typed):
        app = make_app({"language": "en", "auto_interval_ms": 100})
        auto = app.tabs["AutoTab"]

        spin = _type(app, auto, auto.auto_interval_var, typed)
        spin.event_generate("<Return>")
        app.root.update()

        assert app.settings.auto_interval_ms == 100, f"{typed!r} must not be read as a number"
        assert spin.get() == "100", "the field goes back to the current value"


class TestClosingTheWindow:
    def test_number_typed_just_before_closing_is_saved(self, make_app, saved_config):
        app = make_app({"language": "en", "auto_interval_ms": 100})
        auto = app.tabs["AutoTab"]

        _type(app, auto, auto.auto_interval_var, "350")
        app._on_close()

        assert saved_config()["auto_interval_ms"] == 350, "closing confirms the typed number"

    def test_text_that_is_not_a_number_does_not_stop_the_shutdown(self, make_app, saved_config):
        app = make_app({"language": "en", "auto_interval_ms": 100})
        auto = app.tabs["AutoTab"]

        _type(app, auto, auto.auto_interval_var, "abc")
        app._on_close()

        assert saved_config()["auto_interval_ms"] == 100, "the setting is unchanged"
        assert app.clicker._stop_event.is_set(), "the engine was shut down"
