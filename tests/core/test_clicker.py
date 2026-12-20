"""AutoClicker: setters, locking, lifecycle, callbacks, and the click loops.

The mouse trigger is exercised through the Listener event handler
(``_on_click``). The hold and auto loops are driven deterministically (see
``TestHoldLoop`` / ``TestAutoLoop``): a recording controller replaces the
pynput mouse controller, tests wait on its events instead of sleeping, and
every loop test ends with ``shutdown()`` + thread join so the counters can be
compared exactly with what the controller saw.
"""

from __future__ import annotations

import threading
from unittest.mock import MagicMock, patch

import pytest
from pynput.mouse import Button

from pyautoclick.core.clicker import AutoClicker

WAIT_TIMEOUT_S = 5.0


class WatchedEvent(threading.Event):
    """An ``Event`` whose clearing can be waited for.

    The engine tells nobody when a hold ends: without this, a test could only
    poll ``holding``.
    """

    def __init__(self) -> None:
        super().__init__()
        self._changed = threading.Condition()

    def clear(self) -> None:
        super().clear()
        with self._changed:
            self._changed.notify_all()

    def wait_cleared(self, timeout: float = WAIT_TIMEOUT_S) -> bool:
        with self._changed:
            return self._changed.wait_for(lambda: not self.is_set(), timeout)


def _watch_holding(clicker: AutoClicker) -> WatchedEvent:
    """Give the engine a ``holding`` event the test can watch being cleared."""
    idle = clicker.holding
    watched = WatchedEvent()
    clicker.holding = watched
    idle.set()  # the idle hold loop wakes, finds the new event clear and waits on it
    return watched


@pytest.fixture
def clicker():
    """Fresh AutoClicker with a trigger configured, shut down after the test."""
    c = AutoClicker()
    c.set_trigger(Button.button8)
    yield c
    c.shutdown()


# ----------------------------------------------------------------------
# Construction
# ----------------------------------------------------------------------


class TestConstruction:
    def test_initial_state_is_idle(self, clicker):
        assert clicker.holding.is_set() is False, "a new engine must not be holding"
        assert clicker.auto_running.is_set() is False, "a new engine must not run auto mode"
        assert clicker.click_count == 0, "the click counter starts at 0"
        assert clicker.auto_session_count == 0, "the session counter starts at 0"

    def test_default_callbacks_are_none(self):
        c = AutoClicker()
        try:
            assert c.on_button_seen is None, "no button callback unless one is given"
            assert c.on_auto_stopped is None, "no stop callback unless one is given"
        finally:
            c.shutdown()

    def test_callbacks_are_stored(self):
        cb1 = MagicMock()
        cb2 = MagicMock()
        c = AutoClicker(on_button_seen=cb1, on_auto_stopped=cb2)
        try:
            assert c.on_button_seen is cb1, "the button callback given must be kept"
            assert c.on_auto_stopped is cb2, "the stop callback given must be kept"
        finally:
            c.shutdown()

    def test_threads_are_daemons(self, clicker):
        """Loop threads must be daemons so the interpreter can exit."""
        assert clicker._hold_thread.daemon is True, "the hold thread must be a daemon"
        assert clicker._auto_thread.daemon is True, "the auto thread must be a daemon"

    def test_mouse_listener_started(self, clicker):
        """The mouse listener handle is captured for later shutdown()."""
        assert clicker._mouse_listener is not None, "shutdown() needs the listener handle"


# ----------------------------------------------------------------------
# set_hold_enabled
# ----------------------------------------------------------------------


class TestHoldEnabled:
    def test_initial_state_enabled(self, clicker):
        assert clicker.hold_enabled.is_set() is True, "hold mode is enabled by default"

    def test_disabling_clears_holding(self, clicker):
        clicker.holding.set()
        clicker.set_hold_enabled(False)
        assert clicker.hold_enabled.is_set() is False, "hold mode must read as disabled"
        assert clicker.holding.is_set() is False, "disabling must stop in-flight hold"

    def test_re_enabling_does_not_set_holding(self, clicker):
        clicker.set_hold_enabled(False)
        clicker.set_hold_enabled(True)
        assert clicker.hold_enabled.is_set() is True, "hold mode must read as enabled again"
        assert clicker.holding.is_set() is False, "re-enable does not auto-trigger"


# ----------------------------------------------------------------------
# Mouse trigger via _on_click
# ----------------------------------------------------------------------


class TestMouseTrigger:
    def test_press_of_trigger_sets_holding(self, clicker):
        clicker._on_click(0, 0, clicker._trigger, pressed=True)
        assert clicker.holding.is_set() is True, "pressing the trigger must start the hold"

    def test_release_of_trigger_clears_holding(self, clicker):
        clicker._on_click(0, 0, clicker._trigger, pressed=True)
        clicker._on_click(0, 0, clicker._trigger, pressed=False)
        assert clicker.holding.is_set() is False, "releasing the trigger must end the hold"

    def test_press_of_other_button_does_not_set_holding(self, clicker):
        from pynput.mouse import Button

        # Use a different button than the trigger
        other = Button.left if clicker._trigger != Button.left else Button.right
        clicker._on_click(0, 0, other, pressed=True)
        assert clicker.holding.is_set() is False, (
            "a button other than the trigger must not start the hold"
        )

    def test_no_trigger_configured_never_arms_hold(self):
        c = AutoClicker()
        try:
            c._on_click(0, 0, Button.button8, pressed=True)
            assert c.holding.is_set() is False, "an unconfigured trigger must match nothing"
        finally:
            c.shutdown()

    def test_disabled_hold_ignores_trigger_press(self, clicker):
        clicker.set_hold_enabled(False)
        clicker._on_click(0, 0, clicker._trigger, pressed=True)
        assert clicker.holding.is_set() is False, "a disabled hold mode must ignore its trigger"

    def test_changing_the_trigger_while_it_is_held_ends_the_hold(self, clicker):
        """The release of the old trigger no longer matches: nothing else would end the hold."""
        clicker._on_click(0, 0, Button.button8, pressed=True)

        clicker.set_trigger(Button.button9)
        clicker._on_click(0, 0, Button.button8, pressed=False)

        assert clicker.holding.is_set() is False, (
            "a hold started with the old trigger must end when the trigger changes"
        )

    def test_on_button_seen_called_for_every_event(self):
        seen: list[tuple] = []
        c = AutoClicker(on_button_seen=lambda x, y, b, p: seen.append((x, y, p)))
        try:
            from pynput.mouse import Button

            c._on_click(10, 20, Button.left, pressed=True)
            c._on_click(11, 21, Button.right, pressed=False)
        finally:
            c.shutdown()
        assert seen == [(10, 20, True), (11, 21, False)], (
            "every mouse event must reach the callback, in order"
        )

    def test_trigger_state_changes_before_the_ui_callback(self):
        """A slow UI callback must not delay the stop: at 200 clicks per second
        the release used to queue behind the callbacks of the app's own clicks."""
        seen: list[bool] = []
        c = AutoClicker(on_button_seen=lambda *_event: seen.append(c.holding.is_set()))
        c.set_trigger(Button.button8)
        try:
            c._on_click(0, 0, Button.button8, pressed=True)
            c._on_click(0, 0, Button.button8, pressed=False)
        finally:
            c.shutdown()

        assert seen == [True, False], "hold state must be updated before the callback runs"

    def test_callback_exception_does_not_break_listener(self, caplog):
        """A user callback raising must be caught and logged."""
        c = AutoClicker(on_button_seen=lambda *_a, **_k: 1 / 0)
        try:
            from pynput.mouse import Button

            c._on_click(0, 0, Button.left, pressed=True)
            # Trigger logic still ran (but on the 'left' button, not trigger)
            assert c.holding.is_set() is False, "a raising callback must not change the hold state"
        finally:
            c.shutdown()


# ----------------------------------------------------------------------
# set_auto + panic_stop
# ----------------------------------------------------------------------


class TestAutoMode:
    def test_set_auto_true_sets_event(self, clicker):
        clicker.set_auto(True)
        assert clicker.auto_running.is_set() is True, "set_auto(True) must start auto mode"

    def test_set_auto_true_resets_session_counter(self, clicker):
        # Manually bump
        with clicker.lock:
            clicker._auto_session_count = 42
        clicker.set_auto(True)
        assert clicker.auto_session_count == 0, "a new session counts from 0"

    def test_set_auto_true_while_running_keeps_session(self, clicker):
        clicker.set_auto(True)
        with clicker.lock:
            clicker._auto_session_count = 42
        clicker.set_auto(True)
        assert clicker.auto_session_count == 42, "a second start must not reset the session"

    def test_delayed_start_is_dropped_after_a_panic(self, clicker):
        """An armed start (UI) must never undo a panic that happened meanwhile."""
        requested_at = clicker.auto_generation

        clicker.panic_stop()
        clicker.set_auto(True, expected_generation=requested_at)

        assert clicker.auto_running.is_set() is False, "the panic must win over the delayed start"

    def test_delayed_start_happens_when_nothing_intervened(self, clicker):
        requested_at = clicker.auto_generation

        clicker.set_auto(True, expected_generation=requested_at)

        assert clicker.auto_running.is_set() is True, "an undisturbed delayed start must start"

    def test_set_auto_false_when_idle_does_not_notify(self):
        events: list[str] = []
        c = AutoClicker(on_auto_stopped=lambda reason: events.append(reason))
        try:
            c.set_auto(False)
        finally:
            c.shutdown()
        assert events == [], "stopping an idle auto mode must not report a stop"

    def test_set_auto_after_shutdown_is_ignored(self):
        events: list[str] = []
        c = AutoClicker(on_auto_stopped=lambda reason: events.append(reason))
        c.shutdown()
        c.set_auto(True)
        c.set_auto(False)
        assert c.auto_running.is_set() is False, "a shut-down engine must not restart"
        assert events == [], "a shut-down engine that never ran reports no stop"

    def test_raising_stop_callback_does_not_kill_the_engine(self, caplog):
        """A UI callback failing (e.g. Tk already gone) must not break auto mode."""

        reported = threading.Event()

        def boom(reason: str) -> None:
            reported.set()
            raise RuntimeError("main thread is not in main loop")

        c = _fast(AutoClicker(on_auto_stopped=boom))
        ctl = RecordingController(target=2)
        c.controller = ctl
        c.set_auto_click_limit(1)
        try:
            c.set_auto(True)
            assert reported.wait(WAIT_TIMEOUT_S), "the limit stop was never reported"
            assert c.auto_running.is_set() is False, "the limit must stop auto mode"
            c.set_auto(True)
            reached = ctl.reached.wait(WAIT_TIMEOUT_S)
        finally:
            c.shutdown()

        assert reached, "auto mode must work again after the callback raised"
        assert any("on_auto_stopped" in r.getMessage() for r in caplog.records), "logged"

    def test_set_auto_false_clears_event(self, clicker):
        clicker.set_auto(True)
        clicker.set_auto(False)
        assert clicker.auto_running.is_set() is False, "set_auto(False) must stop auto mode"

    def test_set_auto_false_invokes_user_callback(self):
        events: list[str] = []
        # NB: the lambda is required — production calls
        # on_auto_stopped(reason="user") with a keyword arg, while
        # list.append only accepts positional args.
        c = AutoClicker(on_auto_stopped=lambda reason: events.append(reason))
        try:
            c.set_auto(True)
            c.set_auto(False)
        finally:
            c.shutdown()
        assert events == ["user"], "a user stop must be reported once with reason 'user'"

    def test_panic_clears_both_modes(self, clicker):
        clicker.set_auto(True)
        clicker.holding.set()
        clicker.panic_stop()
        assert clicker.auto_running.is_set() is False, "panic must stop auto mode"
        assert clicker.holding.is_set() is False, "panic must end the hold"

    def test_panic_invokes_user_callback_with_panic_reason(self):
        events: list[str] = []
        c = AutoClicker(on_auto_stopped=lambda reason: events.append(reason))
        try:
            c.panic_stop()
        finally:
            c.shutdown()
        assert events == ["panic"], "panic is reported even when nothing ran"


# ----------------------------------------------------------------------
# Position management
# ----------------------------------------------------------------------


class TestPositions:
    def test_initial_positions_empty(self, clicker):
        assert clicker.positions == [], "a new engine has no saved position"

    def test_add_position(self, clicker):
        clicker.add_position((100, 200))
        clicker.add_position((300, 400))
        assert clicker.positions == [(100, 200), (300, 400)], (
            "positions are kept in the order added"
        )

    def test_remove_position(self, clicker):
        clicker.set_positions([(1, 1), (2, 2), (3, 3)])
        clicker.remove_position(1)
        assert clicker.positions == [(1, 1), (3, 3)], "only the position at the index must go"

    def test_remove_position_out_of_range_is_noop(self, clicker):
        clicker.set_positions([(1, 1)])
        clicker.remove_position(99)
        assert clicker.positions == [(1, 1)], "an index out of range must remove nothing"

    def test_clear_positions(self, clicker):
        clicker.set_positions([(1, 1), (2, 2)])
        clicker.clear_positions()
        assert clicker.positions == [], "clear_positions must empty the list"

    def test_positions_property_returns_snapshot(self, clicker):
        """Mutating the returned list must not affect the engine's state."""
        clicker.set_positions([(1, 1)])
        snap = clicker.positions
        snap.append((99, 99))
        assert clicker.positions == [(1, 1)], "snapshot must be a copy"

    @pytest.mark.parametrize(
        ("given", "kept"),
        [((40_000, -40_000), (32_767, -32_768)), ((-5, 12), (-5, 12))],
    )
    def test_positions_are_kept_within_what_the_backend_can_move_to(self, clicker, given, kept):
        clicker.set_positions([given])
        clicker.add_position(given)

        assert clicker.positions == [kept, kept], "an out-of-range move would stop auto mode"

    def test_set_positions_resets_index(self, clicker):
        clicker.set_positions([(1, 1), (2, 2)])
        clicker._pos_idx = 5
        clicker.set_positions([(3, 3)])
        assert clicker._pos_idx == 0, "a new list starts again at its first position"


# ----------------------------------------------------------------------
# Numeric setters
# ----------------------------------------------------------------------


class TestNumericSetters:
    @pytest.mark.parametrize(
        "attr,setter,value",
        [
            ("_cps", "set_cps", 25),
            ("_hold_jitter_ms", "set_hold_jitter_ms", 10),
            ("_auto_interval_ms", "set_auto_interval_ms", 200),
            ("_auto_press_ms", "set_auto_press_ms", 30),
            ("_auto_jitter_ms", "set_auto_jitter_ms", 5),
            ("_auto_click_limit", "set_auto_click_limit", 1000),
        ],
    )
    def test_setter_updates_attribute(self, clicker, attr, setter, value):
        getattr(clicker, setter)(value)
        assert getattr(clicker, attr) == value, "the setter must store an in-range value unchanged"

    @pytest.mark.parametrize(
        "attr,setter,value,expected",
        [
            ("_cps", "set_cps", 0, 1),
            ("_cps", "set_cps", 10**6, 200),
            ("_hold_jitter_ms", "set_hold_jitter_ms", 10**13, 10_000),
            ("_auto_interval_ms", "set_auto_interval_ms", 0, 1),
            ("_auto_press_ms", "set_auto_press_ms", 10**13, 60_000),
            ("_auto_jitter_ms", "set_auto_jitter_ms", -5, 0),
            ("_auto_click_limit", "set_auto_click_limit", 10**9, 10_000_000),
        ],
    )
    def test_setter_clamps_to_shared_bounds(self, clicker, attr, setter, value, expected):
        """Out-of-range values would overflow the loop waits; the engine clamps them."""
        getattr(clicker, setter)(value)
        assert getattr(clicker, attr) == expected, f"{setter}({value}) must clamp to {expected}"

    def test_set_use_positions(self, clicker):
        clicker.set_use_positions(True)
        assert clicker._use_positions is True, "set_use_positions(True) must turn the option on"
        clicker.set_use_positions(False)
        assert clicker._use_positions is False, "set_use_positions(False) must turn the option off"


# ----------------------------------------------------------------------
# Click count & reset
# ----------------------------------------------------------------------


class TestClickCount:
    def test_reset_click_count(self, clicker):
        with clicker.lock:
            clicker._click_count = 999
        clicker.reset_click_count()
        assert clicker.click_count == 0, "the counter must be back at 0"


# ----------------------------------------------------------------------
# Lifecycle: shutdown
# ----------------------------------------------------------------------


class TestShutdown:
    def test_shutdown_joins_loop_threads(self):
        c = AutoClicker()
        c.shutdown()
        assert not c._hold_thread.is_alive(), "hold thread must be joined by shutdown()"
        assert not c._auto_thread.is_alive(), "auto thread must be joined by shutdown()"

    def test_shutdown_sets_stop_event(self):
        c = AutoClicker()
        c.shutdown()
        assert c._stop_event.is_set() is True, "shutdown() must set the stop event the loops watch"

    def test_shutdown_leaves_no_mode_marked_running(self):
        c = AutoClicker()
        c.set_auto(True)
        c.holding.set()
        c.shutdown()
        assert c.holding.is_set() is False, "nothing may read as holding after shutdown"
        assert c.auto_running.is_set() is False, "nothing may read as running after shutdown"

    def test_shutdown_stops_mouse_listener(self):
        c = AutoClicker()
        listener = c._mouse_listener
        c.shutdown()
        assert listener._stopped is True, "shutdown() must stop the mouse listener"

    def test_shutdown_idempotent(self):
        c = AutoClicker()
        listener = c._mouse_listener
        c.shutdown()

        with patch.object(listener, "stop") as second_stop:
            c.shutdown()

        assert second_stop.call_count == 0, "a second shutdown() must not stop the listener again"
        assert c._stop_event.is_set(), "the engine stays shut down"


class TestShutdownWhenTheListenerStopFails:
    """pynput's ``Listener.stop()`` can raise: on Python 3.14 its xorg backend
    raises AttributeError when stopped right after ``start()``. The fake
    listener never fails, so its ``stop`` is made to raise here."""

    STOP_ERRORS = (
        AttributeError("'Listener' object has no attribute '_display_record'"),
        RuntimeError("listener thread not started"),
        OSError("X connection broken"),
    )

    @pytest.mark.parametrize("error", STOP_ERRORS, ids=lambda e: type(e).__name__)
    def test_shutdown_still_joins_the_loops(self, error, caplog):
        c = AutoClicker()
        c.set_auto(True)

        with patch.object(c._mouse_listener, "stop", side_effect=error) as stop:
            c.shutdown()

        assert stop.call_count == 1, "precondition: the failing stop() was called"
        assert not c._hold_thread.is_alive(), "the hold thread must be joined all the same"
        assert not c._auto_thread.is_alive(), "the auto thread must be joined all the same"
        assert c.auto_running.is_set() is False, "nothing may read as running afterwards"
        assert c.holding.is_set() is False, "nothing may read as holding afterwards"
        assert any("mouse listener" in r.getMessage() for r in caplog.records), (
            "the failed stop must leave a trace in the log"
        )

    @pytest.mark.parametrize("error", STOP_ERRORS, ids=lambda e: type(e).__name__)
    def test_shutdown_still_releases_a_held_button(self, error):
        """Closing the app must wait for the release even if the listener cannot stop."""
        c = _fast(AutoClicker())
        ctl = RecordingController(target=99)
        c.controller = ctl
        c.set_auto_press_ms(60_000)
        c.set_auto(True)
        assert ctl.pressed.wait(WAIT_TIMEOUT_S), "auto loop never pressed"

        with patch.object(c._mouse_listener, "stop", side_effect=error):
            c.shutdown()

        assert ctl.kinds() == ["press", "release"], "the held button must be released"
        assert not c._auto_thread.is_alive(), "shutdown() must have waited for the release"


# ----------------------------------------------------------------------
# Loops, driven deterministically
# ----------------------------------------------------------------------


class RecordingController:
    """Stand-in for the pynput mouse ``Controller`` (the hardware boundary).

    Records every call in order and sets ``reached`` once ``target`` clicks
    were emitted: a ``click()`` for hold mode, a ``release()`` for auto mode.
    ``pressed`` is set on every ``press()``. ``fail`` names calls that raise
    (``"move"``, ``"press"``, ``"release"``, ``"click"``); ``press_gate``, when
    given, blocks ``press()`` until the test sets it.
    """

    def __init__(
        self,
        target: int,
        *,
        fail: frozenset[str] = frozenset(),
        press_gate: threading.Event | None = None,
    ) -> None:
        self.events: list[tuple[str, object]] = []
        self.reached = threading.Event()
        self.pressed = threading.Event()
        self.press_entered = threading.Event()
        self.released = threading.Event()
        self.fail = set(fail)
        self._target = target
        self._clicks = 0
        self._press_gate = press_gate
        self._lock = threading.Lock()

    @property
    def position(self) -> tuple[int, int]:
        return (0, 0)

    @position.setter
    def position(self, pos: tuple[int, int]) -> None:
        self._record("move", pos)

    def click(self, button: object) -> None:
        self._record("click", button, counts=True)

    def press(self, button: object) -> None:
        self.press_entered.set()
        if self._press_gate is not None:
            assert self._press_gate.wait(WAIT_TIMEOUT_S), "test never opened the press gate"
        self._record("press", button)
        self.pressed.set()

    def release(self, button: object) -> None:
        self._record("release", button, counts=True)
        self.released.set()

    def of_kind(self, kind: str) -> list[object]:
        with self._lock:
            return [value for k, value in self.events if k == kind]

    def kinds(self) -> list[str]:
        with self._lock:
            return [k for k, _ in self.events]

    def _record(self, kind: str, value: object, *, counts: bool = False) -> None:
        if kind in self.fail:
            raise RuntimeError(f"backend refused {kind}")
        with self._lock:
            self.events.append((kind, value))
            if counts:
                self._clicks += 1
                if self._clicks >= self._target:
                    self.reached.set()


class StopRecorder:
    """Collects ``on_auto_stopped`` reasons; ``got`` is set on each call."""

    def __init__(self) -> None:
        self.reasons: list[str] = []
        self.got = threading.Event()
        self._cond = threading.Condition()

    def __call__(self, reason: str) -> None:
        with self._cond:
            self.reasons.append(reason)
            self._cond.notify_all()
        self.got.set()

    def wait_count(self, n: int) -> bool:
        with self._cond:
            return self._cond.wait_for(lambda: len(self.reasons) >= n, timeout=WAIT_TIMEOUT_S)


class RecordingStop(threading.Event):
    """The engine's stop event, recording its timed waits: the pauses between hold clicks."""

    def __init__(self) -> None:
        super().__init__()
        self.waits: list[float] = []
        self.recorded = threading.Event()

    def wait(self, timeout: float | None = None) -> bool:
        if timeout is not None:
            self.waits.append(timeout)
            self.recorded.set()
        return super().wait(timeout)


class RecordingCondition(threading.Condition):
    """The engine's wake-up condition, recording the waits of auto mode: press, then interval."""

    def __init__(self, lock: threading.RLock) -> None:
        super().__init__(lock)
        self.waits: list[float | None] = []
        self.recorded = threading.Event()

    def wait_for(self, predicate, timeout=None):
        self.waits.append(timeout)
        if len(self.waits) >= 2:
            self.recorded.set()
        return super().wait_for(predicate, timeout)


@pytest.fixture
def drawn_jitter(monkeypatch):
    """``random.uniform`` always draws its upper bound; returns the bounds it was asked for."""
    asked: list[tuple[float, float]] = []

    def uniform(low: float, high: float) -> float:
        asked.append((low, high))
        return high

    monkeypatch.setattr("random.uniform", uniform)
    return asked


def _stop_and_join(clicker: AutoClicker) -> None:
    """Shut down and wait for both loops, so no iteration is still in flight."""
    clicker.shutdown()
    for thread in (clicker._hold_thread, clicker._auto_thread):
        thread.join(timeout=WAIT_TIMEOUT_S)
        assert not thread.is_alive(), f"{thread.name} still running after shutdown()"


def _fast(c: AutoClicker) -> AutoClicker:
    c.set_cps(200)
    c.set_auto_press_ms(0)
    c.set_auto_interval_ms(1)
    return c


@pytest.fixture
def fast_clicker():
    """AutoClicker with a recording controller swapped in by each test, 1 ms timings."""
    c = _fast(AutoClicker())
    yield c
    c.shutdown()


@pytest.fixture
def stops():
    return StopRecorder()


@pytest.fixture
def reporting_clicker(stops):
    """Fast AutoClicker whose ``on_auto_stopped`` reasons land in ``stops``."""
    c = _fast(AutoClicker(on_auto_stopped=stops))
    yield c
    c.shutdown()


class TestHoldLoop:
    def test_clicks_configured_button_while_holding(self, fast_clicker):
        ctl = RecordingController(target=3)
        fast_clicker.controller = ctl
        fast_clicker.set_click_btn(Button.right)

        fast_clicker.holding.set()
        reached = ctl.reached.wait(WAIT_TIMEOUT_S)
        _stop_and_join(fast_clicker)

        assert reached, "hold loop never emitted 3 clicks"
        clicks = ctl.of_kind("release")
        assert all(b == Button.right for b in clicks), "hold loop must click the action button"
        assert fast_clicker.click_count == len(clicks), "click_count must match emitted clicks"

    def test_idle_hold_loop_never_clicks(self, fast_clicker):
        ctl = RecordingController(target=1)
        fast_clicker.controller = ctl

        _stop_and_join(fast_clicker)

        assert ctl.events == [], "no click may be emitted while the trigger is not held"
        assert fast_clicker.click_count == 0, "click_count must stay at 0"

    def test_waits_one_cps_period_between_clicks(self, fast_clicker):
        stop = RecordingStop()
        fast_clicker._stop_event = stop
        fast_clicker.controller = RecordingController(target=1)
        fast_clicker.set_cps(40)

        fast_clicker.holding.set()
        got = stop.recorded.wait(WAIT_TIMEOUT_S)
        _stop_and_join(fast_clicker)

        assert got, "hold loop never waited between clicks"
        assert stop.waits[0] == pytest.approx(1 / 40), "40 cps means 25 ms between clicks"

    def test_period_varies_by_the_hold_jitter(self, fast_clicker, drawn_jitter):
        stop = RecordingStop()
        fast_clicker._stop_event = stop
        fast_clicker.controller = RecordingController(target=1)
        fast_clicker.set_cps(40)
        fast_clicker.set_hold_jitter_ms(7)
        fast_clicker.set_auto_jitter_ms(9)

        fast_clicker.holding.set()
        got = stop.recorded.wait(WAIT_TIMEOUT_S)
        _stop_and_join(fast_clicker)

        assert got, "hold loop never waited between clicks"
        assert stop.waits[0] == pytest.approx(0.032), "25 ms period plus the 7 ms drawn"
        assert set(drawn_jitter) == {(-7, 7)}, "each draw spans the hold jitter, both ways"

    def test_no_click_after_panic_even_if_the_loop_was_past_its_wait(self, fast_clicker):
        """panic_stop() lands after holding.wait() returned but before the click."""

        class TracedEvent(threading.Event):
            def __init__(self) -> None:
                super().__init__()
                self.entered = threading.Event()
                self.returned = threading.Event()

            def wait(self, timeout: float | None = None) -> bool:
                self.entered.set()
                result = super().wait(timeout)
                self.returned.set()
                return result

        ctl = RecordingController(target=1)
        fast_clicker.controller = ctl
        first = TracedEvent()
        idle = fast_clicker.holding  # the Event the idle hold loop is blocked on
        fast_clicker.holding = first
        idle.set()  # the loop finds holding cleared under the lock and waits on `first`
        assert first.entered.wait(WAIT_TIMEOUT_S), "hold loop never waited on the traced event"
        second = TracedEvent()

        with fast_clicker.lock:  # the loop cannot take its snapshot until we leave
            first.set()
            assert first.returned.wait(WAIT_TIMEOUT_S), "hold loop never passed its wait"
            fast_clicker.holding = second
            fast_clicker.panic_stop()
        reentered = second.entered.wait(WAIT_TIMEOUT_S)
        _stop_and_join(fast_clicker)

        assert reentered, "the loop must go back to waiting, through the re-check"
        assert ctl.events == [], "no hold click may follow a returned panic_stop()"

    def test_failed_release_disarms_hold_and_is_logged_critical(self, fast_clicker, caplog):
        ctl = RecordingController(target=1, fail=frozenset({"release"}))
        fast_clicker.controller = ctl
        holding = _watch_holding(fast_clicker)

        fast_clicker.holding.set()
        cleared = holding.wait_cleared()
        _stop_and_join(fast_clicker)

        assert cleared, "a failed release must disarm hold mode"
        assert any(r.levelname == "CRITICAL" for r in caplog.records), "stuck button is critical"

    def test_backend_error_releases_hold_and_keeps_thread(self, fast_clicker):
        ctl = RecordingController(target=1, fail=frozenset({"press"}))
        fast_clicker.controller = ctl
        holding = _watch_holding(fast_clicker)

        fast_clicker.holding.set()
        cleared = holding.wait_cleared()
        alive = fast_clicker._hold_thread.is_alive()
        ctl.fail.clear()
        fast_clicker.holding.set()
        reached = ctl.reached.wait(WAIT_TIMEOUT_S)
        _stop_and_join(fast_clicker)

        assert cleared, "a failed click must disarm hold mode"
        assert alive, "the hold thread must survive a backend error"
        assert reached, "hold mode must work again on the next trigger press"


class TestAutoLoop:
    def test_presses_then_releases_configured_button(self, fast_clicker):
        ctl = RecordingController(target=3)
        fast_clicker.controller = ctl
        fast_clicker.set_auto_btn(Button.middle)

        fast_clicker.set_auto(True)
        reached = ctl.reached.wait(WAIT_TIMEOUT_S)
        _stop_and_join(fast_clicker)

        assert reached, "auto loop never completed 3 clicks"
        kinds = ctl.kinds()
        assert kinds == ["press", "release"] * (len(kinds) // 2), "each click is press then release"
        assert all(b == Button.middle for _, b in ctl.events), "auto loop must use the auto button"
        releases = len(ctl.of_kind("release"))
        assert fast_clicker.click_count == releases, "click_count must match completed clicks"
        assert fast_clicker.auto_session_count == releases, "session count must match clicks"

    def test_waits_press_then_interval(self, fast_clicker):
        wake = RecordingCondition(fast_clicker.lock)
        fast_clicker._wake = wake
        fast_clicker.controller = RecordingController(target=1)
        fast_clicker.set_auto_press_ms(30)
        fast_clicker.set_auto_interval_ms(70)

        fast_clicker.set_auto(True)
        got = wake.recorded.wait(WAIT_TIMEOUT_S)
        _stop_and_join(fast_clicker)

        assert got, "auto loop never waited"
        assert wake.waits[:2] == [pytest.approx(0.03), pytest.approx(0.07)], "press then interval"

    def test_press_and_interval_vary_by_the_auto_jitter(self, fast_clicker, drawn_jitter):
        wake = RecordingCondition(fast_clicker.lock)
        fast_clicker._wake = wake
        fast_clicker.controller = RecordingController(target=1)
        fast_clicker.set_auto_press_ms(30)
        fast_clicker.set_auto_interval_ms(70)
        fast_clicker.set_auto_jitter_ms(9)
        fast_clicker.set_hold_jitter_ms(7)

        fast_clicker.set_auto(True)
        got = wake.recorded.wait(WAIT_TIMEOUT_S)
        _stop_and_join(fast_clicker)

        assert got, "auto loop never waited"
        assert wake.waits[:2] == [pytest.approx(0.039), pytest.approx(0.079)], (
            "press and interval are each longer by the 9 ms drawn"
        )
        assert drawn_jitter[:2] == [(-9, 9), (-9, 9)], "each draw spans the auto jitter, both ways"

    def test_stops_at_limit_and_reports_reason(self, reporting_clicker, stops):
        ctl = RecordingController(target=3)
        reporting_clicker.controller = ctl
        reporting_clicker.set_auto_click_limit(3)

        reporting_clicker.set_auto(True)
        fired = stops.got.wait(WAIT_TIMEOUT_S)
        _stop_and_join(reporting_clicker)

        assert fired, "on_auto_stopped was never called at the limit"
        assert stops.reasons == ["limit"], "limit stop must report reason='limit'"
        assert len(ctl.of_kind("release")) == 3, "exactly `limit` clicks must be emitted"
        assert reporting_clicker.auto_session_count == 3, "session count must equal the limit"

    def test_limit_clears_running_flag(self):
        stopped = threading.Event()
        running_at_stop: list[bool] = []
        holder: dict[str, AutoClicker] = {}

        def on_stopped(reason: str) -> None:
            running_at_stop.append(holder["c"].auto_running.is_set())
            stopped.set()

        c = AutoClicker(on_auto_stopped=on_stopped)
        holder["c"] = c
        c.controller = RecordingController(target=1)
        c.set_auto_press_ms(0)
        c.set_auto_click_limit(1)

        c.set_auto(True)
        fired = stopped.wait(WAIT_TIMEOUT_S)
        _stop_and_join(c)

        assert fired, "on_auto_stopped was never called at the limit"
        assert running_at_stop == [False], "auto mode must be off when the limit callback runs"

    def test_cycles_through_positions_before_each_click(self, fast_clicker):
        ctl = RecordingController(target=3)
        fast_clicker.controller = ctl
        fast_clicker.set_positions([(10, 20), (30, 40)])
        fast_clicker.set_use_positions(True)

        fast_clicker.set_auto(True)
        reached = ctl.reached.wait(WAIT_TIMEOUT_S)
        _stop_and_join(fast_clicker)

        assert reached, "auto loop never completed 3 clicks"
        assert ctl.of_kind("move")[:3] == [(10, 20), (30, 40), (10, 20)], "positions must rotate"
        assert ctl.kinds()[:3] == ["move", "press", "release"], "cursor moves before each click"

    def test_ignores_positions_when_list_is_empty(self, fast_clicker):
        ctl = RecordingController(target=2)
        fast_clicker.controller = ctl
        fast_clicker.set_use_positions(True)

        fast_clicker.set_auto(True)
        reached = ctl.reached.wait(WAIT_TIMEOUT_S)
        _stop_and_join(fast_clicker)

        assert reached, "auto loop never completed 2 clicks"
        assert ctl.of_kind("move") == [], "no cursor move without positions"

    def test_ignores_saved_positions_when_the_option_is_off(self, fast_clicker):
        ctl = RecordingController(target=2)
        fast_clicker.controller = ctl
        fast_clicker.set_positions([(10, 20), (30, 40)])
        fast_clicker.set_use_positions(False)

        fast_clicker.set_auto(True)
        reached = ctl.reached.wait(WAIT_TIMEOUT_S)
        _stop_and_join(fast_clicker)

        assert reached, "auto loop never completed 2 clicks"
        assert ctl.of_kind("move") == [], "saved positions are used only when the option is on"


class TestAutoStopGuarantees:
    """What panic / stop / shutdown promise while a long press or interval is in progress."""

    @pytest.fixture
    def long_press(self, reporting_clicker):
        ctl = RecordingController(target=99)
        reporting_clicker.controller = ctl
        reporting_clicker.set_auto_press_ms(60_000)
        reporting_clicker.set_auto(True)
        assert ctl.pressed.wait(WAIT_TIMEOUT_S), "auto loop never pressed"
        return reporting_clicker, ctl

    @pytest.fixture
    def wake_results(self, reporting_clicker):
        """Record why each wait ended: True = woken by the stop, False = timeout."""
        results: list[bool] = []

        class RecordingCondition(threading.Condition):
            def wait_for(self, predicate, timeout=None):
                result = super().wait_for(predicate, timeout)
                results.append(bool(result))
                return result

        reporting_clicker._wake = RecordingCondition(reporting_clicker.lock)
        return results

    @pytest.mark.parametrize("stop", ["panic_stop", "user_stop"])
    def test_stop_wakes_the_press_wait_instead_of_timing_out(
        self, reporting_clicker, wake_results, stop
    ):
        ctl = RecordingController(target=99)
        reporting_clicker.controller = ctl
        reporting_clicker.set_auto_press_ms(60_000)
        reporting_clicker.set_auto(True)
        assert ctl.pressed.wait(WAIT_TIMEOUT_S), "auto loop never pressed"

        if stop == "panic_stop":
            reporting_clicker.panic_stop()
        else:
            reporting_clicker.set_auto(False)
        assert ctl.released.wait(WAIT_TIMEOUT_S), "never released"
        _stop_and_join(reporting_clicker)

        assert wake_results[:1] == [True], "the press wait must end because of the stop"

    def test_panic_releases_a_long_press_at_once(self, long_press, stops):
        c, ctl = long_press

        c.panic_stop()
        released = ctl.released.wait(WAIT_TIMEOUT_S)
        _stop_and_join(c)

        assert released, "panic must release the button without waiting 60 s"
        assert ctl.kinds() == ["press", "release"], "no click may follow the panic"
        assert stops.reasons == ["panic"], "panic must be reported once"

    def test_user_stop_releases_a_long_press_at_once(self, long_press, stops):
        c, ctl = long_press

        c.set_auto(False)
        released = ctl.released.wait(WAIT_TIMEOUT_S)
        _stop_and_join(c)

        assert released, "stopping must release the button without waiting 60 s"
        assert ctl.kinds() == ["press", "release"], "no click may follow the stop"

    def test_shutdown_releases_before_returning(self, long_press):
        c, ctl = long_press

        c.shutdown()

        assert ctl.kinds() == ["press", "release"], "shutdown must release the held button"
        assert not c._auto_thread.is_alive(), "shutdown must join the auto thread"

    def test_shutdown_interrupts_a_long_interval(self, fast_clicker):
        ctl = RecordingController(target=1)
        fast_clicker.controller = ctl
        fast_clicker.set_auto_interval_ms(600_000)
        fast_clicker.set_auto(True)
        assert ctl.reached.wait(WAIT_TIMEOUT_S), "auto loop never clicked"

        fast_clicker.shutdown()

        assert not fast_clicker._auto_thread.is_alive(), "a 10 min interval must not delay exit"

    @pytest.mark.parametrize("stop", ["panic_stop", "user_stop", "shutdown"])
    def test_iteration_past_its_snapshot_does_not_move_the_cursor(self, stop):
        """The stop lands after the loop read its settings and before it moves:
        the click is given the generation of a session that has ended."""
        c = AutoClicker()
        ctl = RecordingController(target=99)
        c.controller = ctl
        c.set_auto(True)
        snapshot = c.auto_generation
        if stop == "panic_stop":
            c.panic_stop()
        elif stop == "user_stop":
            c.set_auto(False)
        else:
            c.shutdown()

        try:
            clicked = c._auto_click(snapshot, Button.left, (10, 20), 0.0)
        finally:
            _stop_and_join(c)

        assert clicked is False, "a click of an ended session must report that it did nothing"
        assert ctl.of_kind("move") == [], "the cursor must not jump once the stop has returned"

    def test_no_further_position_is_visited_once_stopped(self, fast_clicker):
        """A stop landing during a click: the loop must not go on to the next position."""
        gate = threading.Event()
        ctl = RecordingController(target=99, press_gate=gate)
        fast_clicker.controller = ctl
        fast_clicker.set_positions([(10, 20), (30, 40)])
        fast_clicker.set_use_positions(True)
        fast_clicker.set_auto(True)
        assert ctl.press_entered.wait(WAIT_TIMEOUT_S), "auto loop never reached press()"

        fast_clicker.set_auto(False)
        gate.set()
        _stop_and_join(fast_clicker)

        assert ctl.of_kind("move") == [(10, 20)], "only the move before the stop may happen"

    def test_stop_between_move_and_press_prevents_the_press(self, fast_clicker):
        """The session is re-checked after the cursor move, right before pressing."""

        class StopOnMove(RecordingController):
            @property
            def position(self) -> tuple[int, int]:
                return (0, 0)

            @position.setter
            def position(self, pos: tuple[int, int]) -> None:
                self._record("move", pos)
                fast_clicker.set_auto(False)
                moved.set()

        moved = threading.Event()
        ctl = StopOnMove(target=1)
        fast_clicker.controller = ctl
        fast_clicker.set_positions([(10, 20)])
        fast_clicker.set_use_positions(True)

        fast_clicker.set_auto(True)
        assert moved.wait(WAIT_TIMEOUT_S), "the loop never moved"
        _stop_and_join(fast_clicker)

        assert ctl.kinds() == ["move"], "a stop during the move must prevent the press"

    def test_restart_does_not_wait_for_the_old_interval(self, fast_clicker):
        ctl = RecordingController(target=2)
        fast_clicker.controller = ctl
        fast_clicker.set_auto_interval_ms(600_000)
        fast_clicker.set_auto(True)
        assert ctl.released.wait(WAIT_TIMEOUT_S), "auto loop never clicked"

        fast_clicker.set_auto(False)
        fast_clicker.set_auto(True)
        reached = ctl.reached.wait(WAIT_TIMEOUT_S)
        _stop_and_join(fast_clicker)

        assert reached, "a restart must click at once, not after the old 10 min interval"

    def test_click_in_flight_at_restart_is_not_counted_in_new_session(self, stops):
        gate = threading.Event()
        c = _fast(AutoClicker(on_auto_stopped=stops))
        ctl = RecordingController(target=2, press_gate=gate)
        c.controller = ctl
        c.set_auto_click_limit(1)
        c.set_auto(True)
        assert ctl.press_entered.wait(WAIT_TIMEOUT_S), "auto loop never reached press()"

        c.set_auto(False)
        c.set_auto(True)
        gate.set()
        reached = ctl.reached.wait(WAIT_TIMEOUT_S)
        both_stops = stops.wait_count(2)
        _stop_and_join(c)

        assert reached, "both the old and the new click must complete"
        assert both_stops, "the user stop and the limit stop must both be reported"
        assert stops.reasons == ["user", "limit"], "the old click must not trigger the limit"
        assert c.click_count == 2, "every physical click counts in the total"
        assert c.auto_session_count == 1, "the old session's click must not count in the new one"


class TestEngineNeverHoldsItsLockOutward:
    """Controller calls and callbacks may wait for other threads (Windows hook,
    root.after): the engine lock must be free whenever they run."""

    def test_lock_is_free_during_controller_calls_and_callbacks(self):
        held_during: list[str] = []
        probed: set[str] = set()
        holder: dict[str, AutoClicker] = {}

        def probe(where: str) -> None:
            probed.add(where)
            got: list[bool] = []

            def try_lock() -> None:  # acquire and release on the same (helper) thread
                free = holder["c"].lock.acquire(blocking=False)
                if free:
                    holder["c"].lock.release()
                got.append(free)

            t = threading.Thread(target=try_lock)
            t.start()
            t.join()
            if not got[0]:
                held_during.append(where)

        class ProbingController(RecordingController):
            @property
            def position(self) -> tuple[int, int]:
                return (0, 0)

            @position.setter
            def position(self, pos: tuple[int, int]) -> None:
                probe("move")
                self._record("move", pos)

            def press(self, button: object) -> None:
                probe("press")
                super().press(button)

            def release(self, button: object) -> None:
                probe("release")
                super().release(button)

        stops = StopRecorder()

        def on_stopped(reason: str) -> None:
            probe("on_auto_stopped")
            stops(reason)

        c = _fast(
            AutoClicker(
                on_button_seen=lambda *_a: probe("on_button_seen"), on_auto_stopped=on_stopped
            )
        )
        holder["c"] = c
        ctl = ProbingController(target=2)
        c.controller = ctl
        c.set_positions([(10, 20)])
        c.set_use_positions(True)
        c.set_auto_click_limit(1)
        c.set_auto(True)
        stopped = stops.wait_count(1)
        c.holding.set()
        hold_clicked = ctl.reached.wait(WAIT_TIMEOUT_S)
        c._on_click(0, 0, Button.left, pressed=True)
        _stop_and_join(c)

        assert stopped and hold_clicked, "both loops must have run"
        assert probed == {"move", "press", "release", "on_auto_stopped", "on_button_seen"}, (
            "every outward call must have been probed"
        )
        assert held_during == [], f"engine lock held during: {held_during}"


class TestAutoBackendErrors:
    def test_old_iteration_error_does_not_stop_a_restarted_session(self, stops):
        gate = threading.Event()

        class FailFirstPress(RecordingController):
            def __init__(self) -> None:
                super().__init__(target=1, press_gate=gate)
                self.first = True

            def press(self, button: object) -> None:
                super().press(button) if not self.first else self._fail_once()

            def _fail_once(self) -> None:
                self.press_entered.set()
                assert gate.wait(WAIT_TIMEOUT_S), "test never opened the gate"
                self.first = False
                raise RuntimeError("old session backend error")

        c = _fast(AutoClicker(on_auto_stopped=stops))
        ctl = FailFirstPress()
        c.controller = ctl
        c.set_auto(True)
        assert ctl.press_entered.wait(WAIT_TIMEOUT_S), "auto loop never reached press()"

        c.set_auto(False)
        c.set_auto(True)
        gate.set()
        clicked = ctl.reached.wait(WAIT_TIMEOUT_S)
        running = c.auto_running.is_set()
        c.shutdown()

        assert clicked, "the restarted session must click"
        assert running, "an error from the old session must not stop the new one"
        assert stops.reasons == ["user"], "only the user stop may be reported"

    def test_release_is_retried_once(self, reporting_clicker, stops):
        ctl = RecordingController(target=1)
        failures = iter([True])
        real_release = ctl.release

        def flaky_release(button: object) -> None:
            if next(failures, False):
                raise RuntimeError("transient backend error")
            real_release(button)

        ctl.release = flaky_release
        reporting_clicker.controller = ctl

        reporting_clicker.set_auto(True)
        reached = ctl.reached.wait(WAIT_TIMEOUT_S)
        _stop_and_join(reporting_clicker)

        assert reached, "the retried release must complete the click"
        assert stops.reasons == [], "a transient release error must not stop auto mode"

    def test_release_failing_twice_is_reported(self, reporting_clicker, stops, caplog):
        ctl = RecordingController(target=1, fail=frozenset({"release"}))
        reporting_clicker.controller = ctl

        reporting_clicker.set_auto(True)
        fired = stops.wait_count(1)
        _stop_and_join(reporting_clicker)

        assert fired and stops.reasons == ["error"], "a stuck button must stop auto mode"
        assert any(r.levelname == "CRITICAL" for r in caplog.records), "must be logged critical"

    @pytest.mark.parametrize("failing", ["press", "release"])
    def test_error_stops_auto_and_keeps_thread(self, reporting_clicker, stops, failing):
        ctl = RecordingController(target=1, fail=frozenset({failing}))
        reporting_clicker.controller = ctl

        reporting_clicker.set_auto(True)
        fired = stops.got.wait(WAIT_TIMEOUT_S)

        assert fired, "a backend error must be reported"
        assert stops.reasons == ["error"], "the stop reason must be 'error'"
        assert reporting_clicker.auto_running.is_set() is False, "auto mode must be off"
        assert reporting_clicker._auto_thread.is_alive(), "the auto thread must survive"
        ctl.fail.clear()
        reporting_clicker.set_auto(True)
        assert ctl.reached.wait(WAIT_TIMEOUT_S), "auto mode must work again after the error"

    def test_failed_press_is_never_released(self, reporting_clicker, stops):
        ctl = RecordingController(target=1, fail=frozenset({"press"}))
        reporting_clicker.controller = ctl

        reporting_clicker.set_auto(True)
        assert stops.got.wait(WAIT_TIMEOUT_S), "a backend error must be reported"
        _stop_and_join(reporting_clicker)

        assert ctl.events == [], "nothing was pressed, so nothing may be released"

    def test_failed_cursor_move_emits_no_click(self, reporting_clicker, stops, caplog):
        ctl = RecordingController(target=1, fail=frozenset({"move"}))
        reporting_clicker.controller = ctl
        reporting_clicker.set_positions([(10, 20)])
        reporting_clicker.set_use_positions(True)

        with caplog.at_level("ERROR", logger="pyautoclick.core.clicker"):
            reporting_clicker.set_auto(True)
            fired = stops.got.wait(WAIT_TIMEOUT_S)
            _stop_and_join(reporting_clicker)

        assert fired, "a refused cursor move must stop auto mode"
        assert stops.reasons == ["error"], "the stop reason must be 'error'"
        assert ctl.events == [], "no click may land somewhere other than the requested position"
        assert any("(10, 20)" in r.getMessage() for r in caplog.records), "the target is logged"


class TestLoopShutdown:
    def test_idle_loops_exit_on_shutdown(self):
        c = AutoClicker()

        _stop_and_join(c)

        assert c._stop_event.is_set(), "stop event must be set"

    def test_running_loops_exit_on_shutdown(self, fast_clicker):
        ctl = RecordingController(target=2)
        fast_clicker.controller = ctl
        fast_clicker.holding.set()
        fast_clicker.set_auto(True)

        reached = ctl.reached.wait(WAIT_TIMEOUT_S)
        _stop_and_join(fast_clicker)

        assert reached, "loops never started clicking"
