"""HotkeyManager: configure, callback dispatch, listener lifecycle.

These tests use the fake pynput that tests/conftest.py always injects. Its
``HotKey.parse`` is a simple ``+``-split that raises ``ValueError`` for
malformed combos, and its ``canonical`` folds case and left/right modifiers
like the real one — enough to exercise the invalid-list path and dispatch.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest
from pynput import keyboard

from pyautoclick.core.hotkeys import HotkeyManager


@pytest.fixture
def hm():
    """Fresh HotkeyManager, stopped after the test."""
    h = HotkeyManager()
    yield h
    h.stop()


# ----------------------------------------------------------------------
# configure(): parsing + invalid combo collection
# ----------------------------------------------------------------------


class TestConfigure:
    def test_empty_specs_does_not_start_listener(self, hm):
        invalid = hm.configure([])
        assert invalid == [], "nothing to parse, nothing invalid"
        assert hm.listener is None, "no listener should be started for zero bindings"

    def test_specs_with_blank_combo_are_ignored(self, hm):
        invalid = hm.configure(
            [
                {"combo": "", "mode": "toggle"},
                {"combo": "   ", "mode": "toggle"},
            ]
        )
        assert invalid == [], "a blank combo is a disabled shortcut, not an invalid one"
        assert hm.listener is None, "no listener should be started when every combo is blank"

    def test_invalid_combo_returned_in_invalid_list(self, hm):
        """Combos that fail to parse are listed; valid ones still register."""
        # "++" is unparseable in our fake (and real) HotKey.parse
        invalid = hm.configure(
            [
                {"combo": "++", "mode": "toggle"},
                {"combo": "<ctrl>+a", "mode": "toggle"},
            ]
        )
        assert "++" in invalid, "the unparsable combo must be reported"
        # The valid one is registered
        assert len(hm.bindings) == 1, "only the valid combo is bound"
        assert hm.bindings[0]["combo"] == "<ctrl>+a", "the valid combo is bound under its own text"

    def test_valid_combos_register_with_correct_mode(self, hm):
        hm.configure(
            [
                {"combo": "<ctrl>+a", "mode": "toggle", "on_press": lambda: None},
                {
                    "combo": "<ctrl>+b",
                    "mode": "momentary",
                    "on_press": lambda: None,
                    "on_release": lambda: None,
                },
            ]
        )
        modes = [b["mode"] for b in hm.bindings]
        assert modes == ["toggle", "momentary"], "each binding keeps the mode it was given"

    def test_configure_starts_listener_when_specs_present(self, hm):
        hm.configure([{"combo": "<ctrl>+a", "mode": "toggle"}])
        assert hm.listener is not None, "a valid binding needs a running listener"

    def test_reconfigure_replaces_previous_bindings(self, hm):
        hm.configure([{"combo": "<ctrl>+a", "mode": "toggle"}])
        hm.configure([{"combo": "<ctrl>+b", "mode": "toggle"}])
        combos = [b["combo"] for b in hm.bindings]
        assert combos == ["<ctrl>+b"], "previous binding must be discarded"

    def test_reconfigure_stops_the_previous_listener(self, hm):
        hm.configure([{"combo": "<ctrl>+a", "mode": "toggle"}])
        old = hm.listener
        hm.configure([{"combo": "<ctrl>+b", "mode": "toggle"}])
        assert old._stopped is True, "a replaced listener must be stopped, not leaked"

    def test_reconfigure_resets_pressed_set(self, hm):
        hm.configure([{"combo": "<ctrl>+a", "mode": "toggle"}])
        hm.pressed.add("phantom")
        hm.configure([{"combo": "<ctrl>+b", "mode": "toggle"}])
        assert hm.pressed == set(), "pressed set must be reset on reconfigure"


class TestComboInputFamilies:
    """What ``configure()`` does with each family of bad input (CLAUDE.md 4.7).

    The combos are chosen so that the fake and the real ``HotKey.parse`` agree
    on them.
    """

    @staticmethod
    def _valid(fired: list[str]) -> dict:
        return {"combo": "<f9>", "mode": "toggle", "on_press": lambda: fired.append("x")}

    @pytest.mark.parametrize("combo", [None, "", "   ", "\t\n"], ids=repr)
    def test_missing_or_blank_combo_is_a_disabled_shortcut(self, hm, combo):
        invalid = hm.configure([{"combo": combo, "mode": "toggle"}, {"mode": "toggle"}])

        assert invalid == [], "a shortcut left empty is not an error"
        assert hm.bindings == [], "nothing is bound for an empty shortcut"
        assert hm.listener is None, "no listener is needed without a binding"

    @pytest.mark.parametrize(
        "combo",
        [
            "ctrl+e",
            "a++b",
            "<ctrl>+",
            "<>",
            "<ctrl>+<ctrl>",
            "a" * 10_000,
            "e\u0301",
            "../../etc/passwd",
            "$(rm -rf ~)",
            "__import__('os').system('id')",
        ],
        ids=[
            "unbracketed-name",
            "empty-part",
            "trailing-plus",
            "empty-name",
            "duplicate-key",
            "oversized",
            "combining-sequence",
            "path-traversal",
            "shell-injection",
            "code-injection",
        ],
    )
    def test_malformed_combo_is_reported_and_the_others_still_work(self, hm, combo):
        fired: list[str] = []

        invalid = hm.configure([{"combo": combo, "mode": "toggle"}, self._valid(fired)])
        hm._on_press("<f9>")

        assert invalid == [combo], "the malformed combo is reported as written"
        assert [b["combo"] for b in hm.bindings] == ["<f9>"], "only the valid combo is bound"
        assert fired == ["x"], "the valid shortcut still fires"

    @pytest.mark.parametrize(
        ("combo", "typed"),
        [
            ("<ctrl>+\u00e9", "\u00c9"),
            ("<ctrl>+\u05e9", "\u05e9"),
            ("<ctrl>+\U0001f600", "\U0001f600"),
        ],
        ids=["accented", "hebrew", "emoji"],
    )
    def test_one_character_of_any_script_is_a_key(self, hm, combo, typed):
        fired: list[str] = []
        invalid = hm.configure(
            [{"combo": combo, "mode": "toggle", "on_press": lambda: fired.append("x")}]
        )

        hm._on_press("<ctrl_l>")
        hm._on_press(typed)

        assert invalid == [], f"{combo!r} is one modifier and one character"
        assert fired == ["x"], "the combo fires when that character is typed with Ctrl"

    @pytest.mark.parametrize(
        "combo", [5, ["<ctrl>", "a"], {"key": "a"}], ids=["int", "list", "dict"]
    )
    def test_combo_that_is_not_text_does_not_break_the_other_shortcuts(self, hm, combo):
        fired: list[str] = []

        hm.configure([{"combo": combo, "mode": "toggle"}, self._valid(fired)])
        hm._on_press("<f9>")

        assert [b["combo"] for b in hm.bindings] == ["<f9>"], "only the valid combo is bound"
        assert fired == ["x"], "the valid shortcut still fires"


# ----------------------------------------------------------------------
# stop()
# ----------------------------------------------------------------------


class TestStop:
    def test_stop_clears_listener(self, hm):
        hm.configure([{"combo": "<ctrl>+a", "mode": "toggle"}])
        assert hm.listener is not None, "precondition: configure() started a listener"
        hm.stop()
        assert hm.listener is None, "listener reference cleared after stop"

    def test_stop_when_no_listener_does_not_raise(self, hm):
        hm.stop()

        assert hm.listener is None, "a manager never configured has nothing to stop"

    def test_stop_idempotent(self, hm):
        hm.configure([{"combo": "<ctrl>+a", "mode": "toggle"}])
        listener = hm.listener
        hm.stop()

        with patch.object(listener, "stop") as second_stop:
            hm.stop()

        assert second_stop.call_count == 0, "a stopped listener must not be stopped again"
        assert hm.listener is None, "the manager stays without a listener"


class TestStopWhenTheListenerStopFails:
    """pynput's ``Listener.stop()`` can raise: on Python 3.14 its xorg backend
    raises AttributeError when stopped right after ``start()``, which is what
    two ``configure()`` calls in a row do. The fake listener never fails, so
    its ``stop`` is made to raise here."""

    STOP_ERRORS = (
        AttributeError("'Listener' object has no attribute '_display_record'"),
        RuntimeError("listener thread not started"),
        OSError("X connection broken"),
    )

    @pytest.mark.parametrize("error", STOP_ERRORS, ids=lambda e: type(e).__name__)
    def test_stop_forgets_the_listener_and_logs(self, hm, error, caplog):
        hm.configure([{"combo": "<f9>", "mode": "toggle"}])

        with patch.object(hm.listener, "stop", side_effect=error) as stop:
            hm.stop()

        assert stop.call_count == 1, "precondition: the failing stop() was called"
        assert hm.listener is None, "a listener that failed to stop must not be kept"
        assert any("keyboard listener" in r.getMessage() for r in caplog.records), (
            "the failed stop must leave a trace in the log"
        )

    @pytest.mark.parametrize("error", STOP_ERRORS, ids=lambda e: type(e).__name__)
    def test_reconfigure_binds_the_new_shortcut(self, hm, error):
        fired: list[str] = []
        hm.configure([{"combo": "<f9>", "mode": "toggle", "on_press": lambda: fired.append("old")}])
        old = hm.listener

        with patch.object(old, "stop", side_effect=error):
            invalid = hm.configure(
                [{"combo": "<f10>", "mode": "toggle", "on_press": lambda: fired.append("new")}]
            )
        hm._on_press("<f9>")
        hm._on_press("<f10>")

        assert invalid == [], "the new combo is valid"
        assert hm.listener is not None and hm.listener is not old, "a new listener must run"
        assert fired == ["new"], "only the new shortcut is bound"


# ----------------------------------------------------------------------
# Callback dispatch (toggle vs momentary)
# ----------------------------------------------------------------------


class TestDispatch:
    def test_toggle_fires_on_full_press(self, hm):
        calls: list[str] = []
        hm.configure(
            [
                {"combo": "a+b", "mode": "toggle", "on_press": lambda: calls.append("fired")},
            ]
        )
        # Simulate keys pressed in order
        hm._on_press("a")
        assert calls == [], "single key not enough for combo"
        hm._on_press("b")
        assert calls == ["fired"], "full combo must fire callback"

    def test_toggle_does_not_fire_twice_on_repeated_press(self, hm):
        """Once active, toggle must not refire while keys are still held."""
        calls: list[str] = []
        hm.configure(
            [
                {"combo": "a", "mode": "toggle", "on_press": lambda: calls.append("fired")},
            ]
        )
        hm._on_press("a")
        hm._on_press("a")  # repeat (keyboard auto-repeat)
        assert calls == ["fired"], "toggle must fire exactly once per combo cycle"

    def test_toggle_can_refire_after_release(self, hm):
        calls: list[str] = []
        hm.configure(
            [
                {"combo": "a", "mode": "toggle", "on_press": lambda: calls.append("fired")},
            ]
        )
        hm._on_press("a")
        hm._on_release("a")
        hm._on_press("a")
        assert len(calls) == 2, "toggle must fire again after a full release cycle"

    def test_momentary_fires_press_and_release(self, hm):
        events: list[str] = []
        hm.configure(
            [
                {
                    "combo": "a",
                    "mode": "momentary",
                    "on_press": lambda: events.append("press"),
                    "on_release": lambda: events.append("release"),
                },
            ]
        )
        hm._on_press("a")
        hm._on_release("a")
        assert events == ["press", "release"], (
            "a momentary binding reports the press, then the release"
        )

    def test_toggle_does_not_fire_on_release(self, hm):
        """Toggle mode never invokes on_release callback."""
        events: list[str] = []
        hm.configure(
            [
                {
                    "combo": "a",
                    "mode": "toggle",
                    "on_press": lambda: events.append("press"),
                    "on_release": lambda: events.append("release"),
                },
            ]
        )
        hm._on_press("a")
        hm._on_release("a")
        assert events == ["press"], "toggle must not invoke on_release"

    def test_callback_exception_does_not_kill_dispatch(self, hm, caplog):
        """A user callback raising must be caught; subsequent bindings still fire."""
        good_calls: list[str] = []

        def bad():
            raise RuntimeError("user bug")

        hm.configure(
            [
                {"combo": "a", "mode": "toggle", "on_press": bad},
                {"combo": "a", "mode": "toggle", "on_press": lambda: good_calls.append("ok")},
            ]
        )
        hm._on_press("a")
        assert good_calls == ["ok"], "second binding must still fire after first one raised"


# ----------------------------------------------------------------------
# Multi-binding interactions
# ----------------------------------------------------------------------


class TestMultipleBindings:
    def test_independent_bindings_fire_independently(self, hm):
        a_calls: list[str] = []
        b_calls: list[str] = []
        hm.configure(
            [
                {"combo": "a", "mode": "toggle", "on_press": lambda: a_calls.append("a")},
                {"combo": "b", "mode": "toggle", "on_press": lambda: b_calls.append("b")},
            ]
        )
        hm._on_press("a")
        assert a_calls == ["a"], "the first combo fires when its key is pressed"
        assert b_calls == [], "the second combo must not fire for another key"
        hm._on_press("b")
        assert a_calls == ["a"], "the first combo must not fire again"
        assert b_calls == ["b"], "the second combo fires when its own key is pressed"


class TestDispatchThroughCanonical:
    def test_side_specific_and_shifted_keys_match_the_combo(self, hm):
        """Keys arrive as <ctrl_l> / 'E'; only canonical() makes them match <ctrl>+e."""
        fired: list[str] = []
        hm.configure(
            [{"combo": "<ctrl>+<shift>+e", "mode": "toggle", "on_press": lambda: fired.append("x")}]
        )

        for key in ("<ctrl_l>", "<shift_r>", "E"):
            hm._on_press(key)

        assert fired == ["x"], "the combo must fire through canonical()"


class TestCallbacksRunOutsideTheLock:
    """A callback that waits for the Tk main thread must not block configure() there."""

    def test_press_callback_does_not_hold_the_lock(self, hm):
        lock_free: list[bool] = []

        def cb() -> None:
            free = hm._lock.acquire(blocking=False)
            lock_free.append(free)
            if free:
                hm._lock.release()

        hm.configure([{"combo": "a", "mode": "toggle", "on_press": cb}])
        hm._on_press("a")

        assert lock_free == [True], "on_press must run after the lock is released"

    def test_release_callback_does_not_hold_the_lock(self, hm):
        lock_free: list[bool] = []

        def cb() -> None:
            free = hm._lock.acquire(blocking=False)
            lock_free.append(free)
            if free:
                hm._lock.release()

        hm.configure([{"combo": "a", "mode": "momentary", "on_release": cb}])
        hm._on_press("a")
        hm._on_release("a")

        assert lock_free == [True], "on_release must run after the lock is released"


class TestKeyReleasedAtAnotherShiftLevel:
    """X11 and macOS report Shift+1 as "!" at press, "1" at release once Shift is up."""

    def test_shift_released_first_does_not_leave_the_symbol_pressed(self, hm):
        fired: list[str] = []
        hm.configure(
            [{"combo": "<shift>+!", "mode": "toggle", "on_press": lambda: fired.append("x")}]
        )

        hm._on_press("<shift_l>")
        hm._on_press("!")
        hm._on_release("<shift_l>")
        hm._on_release("1")
        hm._on_press("<shift_l>")

        assert "!" not in hm.pressed, "a key released at another level must not stay pressed"
        assert fired == ["x"], "Shift alone must not fire <shift>+! again"

    def test_key_repeated_after_shift_release_does_not_leave_the_symbol_pressed(self, hm):
        """A held key repeats as presses only: "1", "1", ... then one release of "1"."""
        fired: list[str] = []
        hm.configure(
            [{"combo": "<shift>+!", "mode": "toggle", "on_press": lambda: fired.append("x")}]
        )

        hm._on_press("<shift_l>")
        hm._on_press("!")
        hm._on_release("<shift_l>")
        for _ in range(3):
            hm._on_press("1")
        hm._on_release("1")
        hm._on_press("<shift_l>")

        assert "!" not in hm.pressed, "the symbol must not outlive its key"
        assert fired == ["x"], "Shift alone must not fire <shift>+! again"

    def test_key_released_at_the_shifted_level_does_not_stay_pressed(self, hm):
        """Pressed as "1", then Shift goes down and the key comes up as "!":
        the release matches no pressed key (CLAUDE.md pitfall #20)."""
        fired: list[str] = []
        hm.configure(
            [{"combo": "<ctrl>+1", "mode": "toggle", "on_press": lambda: fired.append("x")}]
        )

        hm._on_press("1")
        hm._on_press("<shift_l>")
        hm._on_release("!")
        hm._on_press("<ctrl_l>")

        assert "1" not in hm.pressed, "the key is up, whatever name its release carried"
        assert hm.pressed == {"<shift>", "<ctrl>"}, "the modifiers still held are kept"
        assert fired == [], "Ctrl alone must not fire <ctrl>+1"

    def test_held_function_key_survives_a_modifier_release(self, hm):
        """Hold-to-click on F5 must not stop when Shift is tapped meanwhile."""
        events: list[str] = []
        hm.configure(
            [
                {
                    "combo": "<f5>",
                    "mode": "momentary",
                    "on_press": lambda: events.append("press"),
                    "on_release": lambda: events.append("release"),
                }
            ]
        )

        hm._on_press("<f5>")
        hm._on_press("<shift_l>")
        hm._on_release("<shift_l>")

        assert events == ["press"], "a key without a character is not forgotten"
        assert "<f5>" in hm.pressed, "F5 is still held"

    def test_held_modifiers_survive_a_release_at_another_level(self, hm):
        fired: list[str] = []
        hm.configure(
            [{"combo": "<ctrl>+<shift>+!", "mode": "toggle", "on_press": lambda: fired.append("x")}]
        )

        for key in ("<ctrl_l>", "<shift_l>", "!"):
            hm._on_press(key)
        hm._on_release("<shift_l>")
        hm._on_release("1")
        hm._on_press("<shift_r>")
        hm._on_press("!")

        assert hm.pressed == {"<ctrl>", "<shift>", "!"}, "Ctrl is still held"
        assert fired == ["x", "x"], "the combo fires again while Ctrl stays held"

    def test_momentary_combo_stops_when_shift_is_released_first(self, hm):
        events: list[str] = []
        hm.configure(
            [
                {
                    "combo": "<shift>+!",
                    "mode": "momentary",
                    "on_press": lambda: events.append("press"),
                    "on_release": lambda: events.append("release"),
                }
            ]
        )

        hm._on_press("<shift_l>")
        hm._on_press("!")
        hm._on_release("<shift_l>")
        hm._on_release("1")
        hm._on_press("<shift_l>")

        assert events == ["press", "release"], "hold-to-click stops and does not restart"


class TestCapturedSymbolCombos:
    """Combos the capture dialog now writes for keys typed with Shift."""

    def test_plus_key_combo_parses_and_fires(self, hm):
        """Swiss layouts type + with Shift+1: pynput reads "<shift>++" as Shift and plus."""
        fired: list[str] = []
        invalid = hm.configure(
            [{"combo": "<shift>++", "mode": "toggle", "on_press": lambda: fired.append("x")}]
        )

        hm._on_press("<shift_r>")
        hm._on_press("+")

        assert invalid == [], "<shift>++ is valid pynput syntax"
        assert fired == ["x"], "Shift and plus fire the combo"

    def test_emergency_stop_on_a_shifted_symbol_fires_once_per_press(self, hm):
        panics: list[str] = []
        hm.configure(
            [
                {"combo": "<ctrl>+<shift>+x", "mode": "toggle", "on_press": lambda: None},
                {
                    "combo": "<ctrl>+<shift>+!",
                    "mode": "toggle",
                    "on_press": lambda: panics.append("x"),
                },
            ]
        )

        for _ in range(2):
            for key in ("<ctrl_l>", "<shift_l>", "!"):
                hm._on_press(key)
            for key in ("<shift_l>", "1", "<ctrl_l>"):
                hm._on_release(key)
        hm._on_press("<ctrl_l>")
        hm._on_press("<shift_l>")

        assert panics == ["x", "x"], "each press fires the stop once, Ctrl+Shift alone never"


class TestSuspended:
    """While a shortcut is being recorded, pressing it must not trigger it."""

    @staticmethod
    def _configure(hm, events: list[str]) -> None:
        hm.configure(
            [
                {"combo": "<f9>", "mode": "toggle", "on_press": lambda: events.append("toggle")},
                {
                    "combo": "<f8>",
                    "mode": "momentary",
                    "on_press": lambda: events.append("hold"),
                    "on_release": lambda: events.append("unhold"),
                },
                {
                    "combo": "<f7>",
                    "mode": "toggle",
                    "always": True,
                    "on_press": lambda: events.append("panic"),
                },
            ]
        )

    @pytest.mark.parametrize("key", ["<f9>", "<f8>"])
    def test_suspended_binding_does_not_fire(self, hm, key):
        events: list[str] = []
        self._configure(hm, events)

        hm.set_suspended(True)
        hm._on_press(key)
        hm._on_release(key)

        assert events == [], "neither the press nor the release may reach the app"

    def test_always_binding_still_fires(self, hm):
        events: list[str] = []
        self._configure(hm, events)

        hm.set_suspended(True)
        hm._on_press("<f7>")

        assert events == ["panic"], "the emergency stop must never be suspended"

    def test_key_held_across_the_resume_does_not_fire_until_pressed_again(self, hm):
        events: list[str] = []
        self._configure(hm, events)

        hm.set_suspended(True)
        hm._on_press("<f9>")
        hm.set_suspended(False)
        hm._on_press("<f9>")  # auto-repeat of the same press
        held = list(events)
        hm._on_release("<f9>")
        hm._on_press("<f9>")

        assert held == [], "a key held since the recording must not fire"
        assert events == ["toggle"], "a new press fires normally"

    def test_release_of_a_momentary_started_before_is_delivered(self, hm):
        events: list[str] = []
        self._configure(hm, events)

        hm._on_press("<f8>")
        hm.set_suspended(True)
        hm._on_release("<f8>")

        assert events == ["hold", "unhold"], "a running momentary must still stop"

    def test_suspension_survives_a_reconfigure(self, hm):
        events: list[str] = []
        self._configure(hm, events)

        hm.set_suspended(True)
        self._configure(hm, events)
        hm._on_press("<f9>")

        assert events == [], "saving the new combo must not resume the shortcuts"


def _keysym(vk: int) -> object:
    """A key pynput reports by keysym only, as its xorg backend does for Meta_L."""
    return keyboard.KeyCode.from_vk(vk)


META_L, META_R, ISO_LEFT_TAB, SYS_REQ, BREAK = 0xFFE7, 0xFFE8, 0xFE20, 0xFF15, 0xFF6B
ISO_NEXT_GROUP, CAPS_LOCK, SHIFT_LOCK, TAB, SCROLL_LOCK = 0xFE08, 0xFFE5, 0xFFE6, 0xFF09, 0xFF14


class TestKeyNamedByAnotherShiftLevel:
    """X11 names a key by the keysym at the current level: with Shift held, Alt is Meta."""

    def test_alt_released_as_meta_is_no_longer_pressed(self, hm):
        """Alt down, Shift down, Alt up, Shift up: the layout-switch gesture."""
        fired: list[str] = []
        hm.configure(
            [{"combo": "<alt>+k", "mode": "toggle", "on_press": lambda: fired.append("x")}]
        )

        hm._on_press("<alt_l>")
        hm._on_press("<shift_l>")
        hm._on_release(_keysym(META_L))
        hm._on_release("<shift_l>")
        hm._on_press("k")

        assert hm.pressed == {"k"}, "Alt was released: only k is down"
        assert fired == [], "k alone must not fire <alt>+k"

    def test_alt_pressed_after_shift_fires_the_combo(self, hm):
        fired: list[str] = []
        hm.configure(
            [{"combo": "<shift>+<alt>+k", "mode": "toggle", "on_press": lambda: fired.append("x")}]
        )

        hm._on_press("<shift_l>")
        hm._on_press(_keysym(META_R))
        hm._on_press("K")

        assert fired == ["x"], "Shift then Alt is the combo the capture dialog records"

    @pytest.mark.parametrize(
        ("name", "shifted"),
        [
            ("<alt>", META_L),
            ("<tab>", ISO_LEFT_TAB),
            ("<print_screen>", SYS_REQ),
            ("<pause>", BREAK),
        ],
    )
    def test_key_released_under_its_other_name_is_forgotten(self, hm, name, shifted):
        hm.configure([{"combo": "<f1>", "mode": "toggle"}])

        hm._on_press(name)
        hm._on_release(_keysym(shifted))

        assert hm.pressed == set(), f"{name} released at another level must not stay pressed"

    @pytest.mark.parametrize(
        ("combo", "shifted"),
        [
            ("<shift>+<tab>", ISO_LEFT_TAB),
            ("<shift>+<print_screen>", SYS_REQ),
            ("<shift>+<pause>", BREAK),
        ],
    )
    def test_key_pressed_under_its_shifted_name_fires_the_combo(self, hm, combo, shifted):
        fired: list[str] = []
        hm.configure([{"combo": combo, "mode": "toggle", "on_press": lambda: fired.append("x")}])

        hm._on_press("<shift_l>")
        hm._on_press(_keysym(shifted))

        assert fired == ["x"], f"{combo} is what the capture dialog records"

    def test_unrelated_keysym_is_left_alone(self, hm):
        hm.configure([{"combo": "<f1>", "mode": "toggle"}])

        hm._on_press(_keysym(CAPS_LOCK))

        assert hm.pressed == {_keysym(CAPS_LOCK)}, "only the known level pairs are folded"


class TestReleaseOfAKeyNeverSeenPressed:
    """With the XKB layout-switch options (grp:alt_shift_toggle), Shift is
    released as ISO_Next_Group: no table can say which key that was."""

    def test_stuck_shift_does_not_complete_the_default_toggle(self, hm):
        fired: list[str] = []
        hm.configure(
            [{"combo": "<ctrl>+<shift>+e", "mode": "toggle", "on_press": lambda: fired.append("x")}]
        )

        hm._on_press("<shift_l>")
        hm._on_release(_keysym(ISO_NEXT_GROUP))
        hm._on_press("<ctrl_l>")
        hm._on_press("e")

        assert fired == [], "Ctrl+E without Shift must not fire <ctrl>+<shift>+e"

    def test_every_pressed_key_is_forgotten(self, hm):
        hm.configure([{"combo": "<f1>", "mode": "toggle"}])

        hm._on_press("<ctrl_l>")
        hm._on_press("<shift_l>")
        hm._on_press("<f5>")
        hm._on_release(_keysym(ISO_NEXT_GROUP))

        assert hm.pressed == set(), "a missed combo is safer than one fired by a stuck key"

    def test_held_hold_to_click_shortcut_is_released(self, hm):
        events: list[str] = []
        hm.configure(
            [
                {
                    "combo": "<shift>+<f5>",
                    "mode": "momentary",
                    "on_press": lambda: events.append("press"),
                    "on_release": lambda: events.append("release"),
                }
            ]
        )

        hm._on_press("<shift_l>")
        hm._on_press("<f5>")
        hm._on_release(_keysym(ISO_NEXT_GROUP))

        assert events == ["press", "release"], "the hold ends when its keys are forgotten"

    def test_default_toggle_still_fires_when_shift_is_released_that_way(self, hm):
        fired: list[str] = []
        hm.configure(
            [{"combo": "<ctrl>+<shift>+e", "mode": "toggle", "on_press": lambda: fired.append("x")}]
        )

        for _ in range(2):
            hm._on_press("<ctrl_l>")
            hm._on_press("<shift_l>")
            hm._on_press("E")
            hm._on_release("E")
            hm._on_release(_keysym(ISO_NEXT_GROUP))
            hm._on_release("<ctrl_l>")

        assert fired == ["x", "x"], "the shortcut works each time on such a layout"


class TestReconfigureWhileHeld:
    """configure() forgets the pressed keys: a held momentary would never see its release."""

    @staticmethod
    def _specs(events: list[str]) -> list[dict]:
        return [
            {
                "combo": "<ctrl>+<f7>",
                "mode": "momentary",
                "on_press": lambda: events.append("press"),
                "on_release": lambda: events.append("release"),
            },
            {
                "combo": "<f9>",
                "mode": "toggle",
                "on_press": lambda: events.append("toggle"),
                "on_release": lambda: events.append("toggle released"),
            },
        ]

    def test_held_momentary_is_released(self, hm):
        events: list[str] = []
        hm.configure(self._specs(events))
        hm._on_press("<ctrl_l>")
        hm._on_press("<f7>")

        hm.configure(self._specs(events))

        assert events == ["press", "release"], "the old binding must end what it started"

    def test_nothing_is_released_when_nothing_is_held(self, hm):
        events: list[str] = []
        hm.configure(self._specs(events))
        hm._on_press("<f9>")

        hm.configure(self._specs(events))

        assert events == ["toggle"], "toggles and idle momentaries have nothing to release"

    def test_momentary_muted_by_a_recording_is_not_released(self, hm):
        events: list[str] = []
        hm.configure(self._specs(events))
        hm.set_suspended(True)
        hm._on_press("<ctrl_l>")
        hm._on_press("<f7>")

        hm.configure(self._specs(events))

        assert events == [], "a press that was never delivered has no release"

    def test_release_callback_runs_outside_the_lock(self, hm):
        lock_free: list[bool] = []

        def released() -> None:
            free = hm._lock.acquire(blocking=False)
            lock_free.append(free)
            if free:
                hm._lock.release()

        spec = {"combo": "<f7>", "mode": "momentary", "on_release": released}
        hm.configure([spec])
        hm._on_press("<f7>")

        hm.configure([spec])

        assert lock_free == [True], "callbacks never run under the manager's lock"


class TestReleaseUnderANameAnotherKeyWasPressedWith:
    """grp:alt_shift_toggle, Shift down, Alt down, Shift up, Alt up: Alt is
    pressed as ISO_Next_Group, and Shift is released under that same name."""

    def test_shift_is_not_left_pressed(self, hm):
        hm.configure([{"combo": "<f1>", "mode": "toggle"}])

        hm._on_press("<shift_l>")
        hm._on_press(_keysym(ISO_NEXT_GROUP))
        hm._on_release(_keysym(ISO_NEXT_GROUP))
        hm._on_release("<alt_l>")

        assert hm.pressed == set(), "every key is up: none may be left pressed"

    @pytest.mark.parametrize("second_modifier", ["<alt_l>", "<ctrl_l>"])
    def test_layout_switch_does_not_complete_the_default_toggle(self, hm, second_modifier):
        fired: list[str] = []
        hm.configure(
            [{"combo": "<ctrl>+<shift>+e", "mode": "toggle", "on_press": lambda: fired.append("x")}]
        )

        hm._on_press("<shift_l>")
        hm._on_press(_keysym(ISO_NEXT_GROUP))
        hm._on_release(_keysym(ISO_NEXT_GROUP))
        hm._on_release(second_modifier)
        hm._on_press("<ctrl_l>")
        hm._on_press("e")

        assert fired == [], "Ctrl+E without Shift must not fire <ctrl>+<shift>+e"


class TestKeyReleasedUnderAnUnrelatedName:
    """shift:both_capslock ("both Shift keys together enable Caps Lock"): every
    Shift release is reported as Caps_Lock, a bare key code."""

    def test_shift_is_not_left_pressed(self, hm):
        hm.configure([{"combo": "<f1>", "mode": "toggle"}])

        hm._on_press("<shift_l>")
        hm._on_release(_keysym(CAPS_LOCK))

        assert hm.pressed == set(), "Shift is up: it may not be left pressed"

    def test_shift_tap_does_not_complete_the_default_toggle(self, hm):
        fired: list[str] = []
        hm.configure(
            [{"combo": "<ctrl>+<shift>+e", "mode": "toggle", "on_press": lambda: fired.append("x")}]
        )

        hm._on_press("<shift_l>")
        hm._on_release(_keysym(CAPS_LOCK))
        hm._on_press("<ctrl_l>")
        hm._on_press("e")

        assert fired == [], "Ctrl+E without Shift must not fire <ctrl>+<shift>+e"

    def test_release_of_a_key_seen_pressed_keeps_the_others(self, hm):
        fired: list[str] = []
        hm.configure(
            [{"combo": "<ctrl>+<f6>", "mode": "toggle", "on_press": lambda: fired.append("x")}]
        )

        hm._on_press("<ctrl_l>")
        hm._on_press(_keysym(SCROLL_LOCK))
        hm._on_release(_keysym(SCROLL_LOCK))
        hm._on_press("<f6>")

        assert fired == ["x"], "Scroll Lock tapped under its own name: Ctrl is still held"

    @pytest.mark.parametrize("lock", [CAPS_LOCK, SHIFT_LOCK])
    def test_shift_tapped_while_the_lock_key_is_held_is_not_left_pressed(self, hm, lock):
        """The release of Shift then matches the lock key that is really down."""
        hm.configure([{"combo": "<f1>", "mode": "toggle"}])

        hm._on_press(_keysym(lock))
        hm._on_press("<shift_l>")
        hm._on_release(_keysym(lock))

        assert hm.pressed == set(), "which of the two went up is unknown: both are forgotten"


class TestCapsLockOnAnOrdinaryLayout:
    """Caps Lock stands for Shift only while Shift is down: tapped alone, it
    must not make the app forget the keys that are held."""

    def test_caps_lock_tap_keeps_a_held_modifier(self, hm):
        fired: list[str] = []
        hm.configure(
            [{"combo": "<ctrl>+<f6>", "mode": "toggle", "on_press": lambda: fired.append("x")}]
        )

        hm._on_press("<ctrl_l>")
        hm._on_press(_keysym(CAPS_LOCK))
        hm._on_release(_keysym(CAPS_LOCK))
        hm._on_press("<f6>")

        assert fired == ["x"], "Ctrl is still held after a Caps Lock tap"

    def test_caps_lock_tap_does_not_end_a_hold_to_click(self, hm):
        events: list[str] = []
        hm.configure(
            [
                {
                    "combo": "<f6>",
                    "mode": "momentary",
                    "on_press": lambda: events.append("press"),
                    "on_release": lambda: events.append("release"),
                }
            ]
        )

        hm._on_press("<f6>")
        hm._on_press(_keysym(CAPS_LOCK))
        hm._on_release(_keysym(CAPS_LOCK))

        assert events == ["press"], "F6 is still held"


class TestNamedKeyReleasedWithoutHavingBeenPressed:
    """A named key that matches no pressed key was pressed under another name:
    which one is unknown, so every pressed key is forgotten. X11 key codes only."""

    @pytest.mark.parametrize("keysym", [0xFF20, 0xFF7E, 0xFFFF], ids=hex)
    def test_x11_named_key_empties_the_pressed_keys(self, hm, keysym):
        hm.configure([{"combo": "<f1>", "mode": "toggle"}])

        hm._on_press("<shift_l>")
        hm._on_release(_keysym(keysym))

        assert hm.pressed == set(), "the key pressed under another name may be Shift"

    @pytest.mark.parametrize("key_code", [0x3F, 0xFF, 0xFDFF], ids=hex)
    def test_key_code_of_another_system_keeps_them(self, hm, key_code):
        hm.configure([{"combo": "<f1>", "mode": "toggle"}])

        hm._on_press("<shift_l>")
        hm._on_release(_keysym(key_code))

        assert hm.pressed == {keyboard.Key.shift}, "an unknown key went up, not Shift"


class TestToggleHeldWhileThePressedKeysAreForgotten:
    """Forgetting every pressed key must not let the repeat of a key still
    held run its toggle a second time: auto mode would start, then stop."""

    def test_repeat_of_the_held_key_does_not_toggle_again(self, hm):
        fired: list[str] = []
        hm.configure([{"combo": "<f7>", "mode": "toggle", "on_press": lambda: fired.append("x")}])

        hm._on_press("<f7>")
        hm._on_release(_keysym(ISO_NEXT_GROUP))
        hm._on_press("<f7>")

        assert fired == ["x"], "F7 was pressed once"

    def test_modifier_tapped_meanwhile_does_not_toggle_again(self, hm):
        """A modifier release forgets the character keys: E, still held, comes
        back with its next repeat."""
        fired: list[str] = []
        hm.configure(
            [{"combo": "<ctrl>+<shift>+e", "mode": "toggle", "on_press": lambda: fired.append("x")}]
        )

        hm._on_press("<ctrl_l>")
        hm._on_press("<shift_l>")
        hm._on_press("e")
        hm._on_press("<alt_l>")
        hm._on_release("<alt_l>")
        hm._on_press("e")

        assert fired == ["x"], "Ctrl+Shift+E was pressed once"

    def test_toggle_works_again_once_its_key_was_released(self, hm):
        fired: list[str] = []
        hm.configure([{"combo": "<f7>", "mode": "toggle", "on_press": lambda: fired.append("x")}])

        hm._on_press("<f7>")
        hm._on_release(_keysym(ISO_NEXT_GROUP))
        hm._on_release("<f7>")
        hm._on_press("<f7>")

        assert fired == ["x", "x"], "released, then pressed again: a second toggle"

    def test_toggle_on_a_folded_key_works_again_once_released(self, hm):
        """Tab is known by its key code: its release, forgotten meanwhile,
        looks like a key released under another name."""
        fired: list[str] = []
        hm.configure([{"combo": "<tab>", "mode": "toggle", "on_press": lambda: fired.append("x")}])

        hm._on_press(_keysym(TAB))
        hm._on_release(_keysym(ISO_NEXT_GROUP))
        hm._on_release(_keysym(TAB))
        hm._on_press(_keysym(TAB))

        assert fired == ["x", "x"], "released, then pressed again: a second toggle"

    def test_hold_to_click_stops_instead(self, hm):
        events: list[str] = []
        hm.configure(
            [
                {
                    "combo": "<f8>",
                    "mode": "momentary",
                    "on_press": lambda: events.append("press"),
                    "on_release": lambda: events.append("release"),
                }
            ]
        )

        hm._on_press("<f8>")
        hm._on_release(_keysym(ISO_NEXT_GROUP))

        assert events == ["press", "release"], "in doubt, clicking stops"


MACOS_FN = 63


class TestUnmatchedReleaseOutsideX11:
    """pynput's macOS backend reports the fn key, press and release alike, as a
    release of key code 63: forgetting every pressed key there would break
    Ctrl+F6 on a keyboard whose function keys need fn."""

    def test_fn_does_not_forget_a_held_modifier(self, hm):
        fired: list[str] = []
        hm.configure(
            [{"combo": "<ctrl>+<f6>", "mode": "toggle", "on_press": lambda: fired.append("x")}]
        )

        hm._on_press("<ctrl_l>")
        hm._on_release(_keysym(MACOS_FN))
        hm._on_press("<f6>")

        assert fired == ["x"], "Ctrl, then fn, then F6 is Ctrl+F6"

    def test_fn_released_first_does_not_fire_a_held_function_key_again(self, hm):
        fired: list[str] = []
        hm.configure([{"combo": "<f6>", "mode": "toggle", "on_press": lambda: fired.append("x")}])

        hm._on_press("<f6>")
        hm._on_release(_keysym(MACOS_FN))
        hm._on_press("<f6>")

        assert fired == ["x"], "the repeat of a key still held must not toggle again"

    def test_hold_to_click_on_a_function_key_goes_on_when_fn_is_released(self, hm):
        events: list[str] = []
        hm.configure(
            [
                {
                    "combo": "<f6>",
                    "mode": "momentary",
                    "on_press": lambda: events.append("press"),
                    "on_release": lambda: events.append("release"),
                }
            ]
        )

        hm._on_press("<f6>")
        hm._on_release(_keysym(MACOS_FN))

        assert events == ["press"], "F6 is still held"
