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
from unittest.mock import MagicMock

import pytest
from pynput.mouse import Button

from pyautoclick.core.clicker import AutoClicker

WAIT_TIMEOUT_S = 5.0


@pytest.fixture
def clicker():
    """Fresh AutoClicker, shut down after the test."""
    c = AutoClicker()
    yield c
    c.shutdown()


# ----------------------------------------------------------------------
# Construction
# ----------------------------------------------------------------------


class TestConstruction:
    def test_initial_state_is_idle(self, clicker):
        assert clicker.holding.is_set() is False
        assert clicker.auto_running.is_set() is False
        assert clicker.click_count == 0
        assert clicker.auto_session_count == 0

    def test_default_callbacks_are_none(self):
        c = AutoClicker()
        try:
            assert c.on_button_seen is None
            assert c.on_auto_stopped is None
        finally:
            c.shutdown()

    def test_callbacks_are_stored(self):
        cb1 = MagicMock()
        cb2 = MagicMock()
        c = AutoClicker(on_button_seen=cb1, on_auto_stopped=cb2)
        try:
            assert c.on_button_seen is cb1
            assert c.on_auto_stopped is cb2
        finally:
            c.shutdown()

    def test_threads_are_daemons(self, clicker):
        """Loop threads must be daemons so the interpreter can exit."""
        assert clicker._hold_thread.daemon is True
        assert clicker._auto_thread.daemon is True

    def test_mouse_listener_started(self, clicker):
        """The mouse listener handle is captured for later shutdown()."""
        assert clicker._mouse_listener is not None


# ----------------------------------------------------------------------
# set_hold_enabled
# ----------------------------------------------------------------------


class TestHoldEnabled:
    def test_initial_state_enabled(self, clicker):
        assert clicker.hold_enabled.is_set() is True

    def test_disabling_clears_holding(self, clicker):
        clicker.holding.set()
        clicker.set_hold_enabled(False)
        assert clicker.hold_enabled.is_set() is False
        assert clicker.holding.is_set() is False, "disabling must stop in-flight hold"

    def test_re_enabling_does_not_set_holding(self, clicker):
        clicker.set_hold_enabled(False)
        clicker.set_hold_enabled(True)
        assert clicker.hold_enabled.is_set() is True
        assert clicker.holding.is_set() is False, "re-enable does not auto-trigger"


# ----------------------------------------------------------------------
# Mouse trigger via _on_click
# ----------------------------------------------------------------------


class TestMouseTrigger:
    def test_press_of_trigger_sets_holding(self, clicker):
        clicker._on_click(0, 0, clicker._trigger, pressed=True)
        assert clicker.holding.is_set() is True

    def test_release_of_trigger_clears_holding(self, clicker):
        clicker._on_click(0, 0, clicker._trigger, pressed=True)
        clicker._on_click(0, 0, clicker._trigger, pressed=False)
        assert clicker.holding.is_set() is False

    def test_press_of_other_button_does_not_set_holding(self, clicker):
        from pynput.mouse import Button

        # Use a different button than the trigger
        other = Button.left if clicker._trigger != Button.left else Button.right
        clicker._on_click(0, 0, other, pressed=True)
        assert clicker.holding.is_set() is False

    def test_disabled_hold_ignores_trigger_press(self, clicker):
        clicker.set_hold_enabled(False)
        clicker._on_click(0, 0, clicker._trigger, pressed=True)
        assert clicker.holding.is_set() is False

    def test_on_button_seen_called_for_every_event(self):
        seen: list[tuple] = []
        c = AutoClicker(on_button_seen=lambda x, y, b, p: seen.append((x, y, p)))
        try:
            from pynput.mouse import Button

            c._on_click(10, 20, Button.left, pressed=True)
            c._on_click(11, 21, Button.right, pressed=False)
        finally:
            c.shutdown()
        assert seen == [(10, 20, True), (11, 21, False)]

    def test_callback_exception_does_not_break_listener(self, caplog):
        """A user callback raising must be caught and logged."""
        c = AutoClicker(on_button_seen=lambda *_a, **_k: 1 / 0)
        try:
            from pynput.mouse import Button

            c._on_click(0, 0, Button.left, pressed=True)
            # Trigger logic still ran (but on the 'left' button, not trigger)
            assert c.holding.is_set() is False
        finally:
            c.shutdown()


# ----------------------------------------------------------------------
# set_auto + panic_stop
# ----------------------------------------------------------------------


class TestAutoMode:
    def test_set_auto_true_sets_event(self, clicker):
        clicker.set_auto(True)
        assert clicker.auto_running.is_set() is True

    def test_set_auto_true_resets_session_counter(self, clicker):
        # Manually bump
        with clicker.lock:
            clicker._auto_session_count = 42
        clicker.set_auto(True)
        assert clicker.auto_session_count == 0

    def test_set_auto_true_no_reset_when_explicit(self, clicker):
        with clicker.lock:
            clicker._auto_session_count = 42
        clicker.set_auto(True, reset_session=False)
        assert clicker.auto_session_count == 42

    def test_set_auto_false_clears_event(self, clicker):
        clicker.set_auto(True)
        clicker.set_auto(False)
        assert clicker.auto_running.is_set() is False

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
        assert events == ["user"]

    def test_panic_clears_both_modes(self, clicker):
        clicker.set_auto(True)
        clicker.holding.set()
        clicker.panic_stop()
        assert clicker.auto_running.is_set() is False
        assert clicker.holding.is_set() is False

    def test_panic_invokes_user_callback_with_panic_reason(self):
        events: list[str] = []
        c = AutoClicker(on_auto_stopped=lambda reason: events.append(reason))
        try:
            c.panic_stop()
        finally:
            c.shutdown()
        assert events == ["panic"]


# ----------------------------------------------------------------------
# Position management
# ----------------------------------------------------------------------


class TestPositions:
    def test_initial_positions_empty(self, clicker):
        assert clicker.positions == []

    def test_add_position(self, clicker):
        clicker.add_position((100, 200))
        clicker.add_position((300, 400))
        assert clicker.positions == [(100, 200), (300, 400)]

    def test_remove_position(self, clicker):
        clicker.set_positions([(1, 1), (2, 2), (3, 3)])
        clicker.remove_position(1)
        assert clicker.positions == [(1, 1), (3, 3)]

    def test_remove_position_out_of_range_is_noop(self, clicker):
        clicker.set_positions([(1, 1)])
        clicker.remove_position(99)
        assert clicker.positions == [(1, 1)]

    def test_clear_positions(self, clicker):
        clicker.set_positions([(1, 1), (2, 2)])
        clicker.clear_positions()
        assert clicker.positions == []

    def test_positions_property_returns_snapshot(self, clicker):
        """Mutating the returned list must not affect the engine's state."""
        clicker.set_positions([(1, 1)])
        snap = clicker.positions
        snap.append((99, 99))
        assert clicker.positions == [(1, 1)], "snapshot must be a copy"

    def test_set_positions_resets_index(self, clicker):
        clicker.set_positions([(1, 1), (2, 2)])
        clicker._pos_idx = 5
        clicker.set_positions([(3, 3)])
        assert clicker._pos_idx == 0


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
        assert getattr(clicker, attr) == value

    def test_set_use_positions(self, clicker):
        clicker.set_use_positions(True)
        assert clicker._use_positions is True
        clicker.set_use_positions(False)
        assert clicker._use_positions is False


# ----------------------------------------------------------------------
# Click count & reset
# ----------------------------------------------------------------------


class TestClickCount:
    def test_reset_click_count(self, clicker):
        with clicker.lock:
            clicker._click_count = 999
        clicker.reset_click_count()
        assert clicker.click_count == 0

    def test_click_count_thread_safe_under_load(self, clicker):
        """Concurrent increments via the lock must not lose updates."""
        n = 1000
        threads = []

        def bump():
            for _ in range(n):
                with clicker.lock:
                    clicker._click_count += 1

        for _ in range(4):
            t = threading.Thread(target=bump)
            threads.append(t)
            t.start()
        for t in threads:
            t.join()

        assert clicker.click_count == 4 * n


# ----------------------------------------------------------------------
# Lifecycle: shutdown
# ----------------------------------------------------------------------


class TestShutdown:
    def test_shutdown_sets_stop_event(self):
        c = AutoClicker()
        c.shutdown()
        assert c._stop_event.is_set() is True

    def test_shutdown_unblocks_loops(self):
        c = AutoClicker()
        c.shutdown()
        # Both events are set so loops can observe stop
        assert c.holding.is_set() is True
        assert c.auto_running.is_set() is True

    def test_shutdown_stops_mouse_listener(self):
        c = AutoClicker()
        listener = c._mouse_listener
        c.shutdown()
        # The fake listener tracks _stopped; the real one's stop() returns None
        if hasattr(listener, "_stopped"):
            assert listener._stopped is True

    def test_shutdown_idempotent(self):
        c = AutoClicker()
        c.shutdown()
        c.shutdown()  # must not raise


# ----------------------------------------------------------------------
# Loops, driven deterministically
# ----------------------------------------------------------------------


class RecordingController:
    """Stand-in for the pynput mouse ``Controller`` (the hardware boundary).

    Records every call in order and sets ``reached`` once ``target`` clicks
    were emitted: a ``click()`` for hold mode, a ``release()`` for auto mode.
    """

    def __init__(self, target: int, *, fail_moves: bool = False) -> None:
        self.events: list[tuple[str, object]] = []
        self.reached = threading.Event()
        self._target = target
        self._clicks = 0
        self._fail_moves = fail_moves
        self._lock = threading.Lock()

    @property
    def position(self) -> tuple[int, int]:
        return (0, 0)

    @position.setter
    def position(self, pos: tuple[int, int]) -> None:
        if self._fail_moves:
            raise OSError("cursor move refused")
        self._record("move", pos)

    def click(self, button: object) -> None:
        self._record("click", button, counts=True)

    def press(self, button: object) -> None:
        self._record("press", button)

    def release(self, button: object) -> None:
        self._record("release", button, counts=True)

    def of_kind(self, kind: str) -> list[object]:
        with self._lock:
            return [value for k, value in self.events if k == kind]

    def _record(self, kind: str, value: object, *, counts: bool = False) -> None:
        with self._lock:
            self.events.append((kind, value))
            if counts:
                self._clicks += 1
                if self._clicks >= self._target:
                    self.reached.set()


def _stop_and_join(clicker: AutoClicker) -> None:
    """Shut down and wait for both loops, so no iteration is still in flight."""
    clicker.shutdown()
    for thread in (clicker._hold_thread, clicker._auto_thread):
        thread.join(timeout=WAIT_TIMEOUT_S)
        assert not thread.is_alive(), f"{thread.name} still running after shutdown()"


@pytest.fixture
def fast_clicker():
    """AutoClicker with a recording controller swapped in by each test, 1 ms timings."""
    c = AutoClicker()
    c.set_cps(1000)
    c.set_auto_press_ms(0)
    c.set_auto_interval_ms(1)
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
        clicks = ctl.of_kind("click")
        assert all(b == Button.right for b in clicks), "hold loop must click the action button"
        assert fast_clicker.click_count == len(clicks), "click_count must match emitted clicks"

    def test_idle_hold_loop_never_clicks(self, fast_clicker):
        ctl = RecordingController(target=1)
        fast_clicker.controller = ctl

        _stop_and_join(fast_clicker)

        assert ctl.events == [], "no click may be emitted while the trigger is not held"
        assert fast_clicker.click_count == 0, "click_count must stay at 0"


class TestAutoLoop:
    def test_presses_then_releases_configured_button(self, fast_clicker):
        ctl = RecordingController(target=3)
        fast_clicker.controller = ctl
        fast_clicker.set_auto_btn(Button.middle)

        fast_clicker.set_auto(True)
        reached = ctl.reached.wait(WAIT_TIMEOUT_S)
        _stop_and_join(fast_clicker)

        assert reached, "auto loop never completed 3 clicks"
        kinds = [k for k, _ in ctl.events]
        assert kinds == ["press", "release"] * (len(kinds) // 2), "each click is press then release"
        assert all(b == Button.middle for _, b in ctl.events), "auto loop must use the auto button"
        releases = len(ctl.of_kind("release"))
        assert fast_clicker.click_count == releases, "click_count must match completed clicks"
        assert fast_clicker.auto_session_count == releases, "session count must match clicks"

    def test_stops_at_limit_and_reports_reason(self):
        stopped = threading.Event()
        reasons: list[str] = []

        def on_stopped(reason: str) -> None:
            reasons.append(reason)
            stopped.set()

        c = AutoClicker(on_auto_stopped=on_stopped)
        ctl = RecordingController(target=3)
        c.controller = ctl
        c.set_auto_press_ms(0)
        c.set_auto_interval_ms(1)
        c.set_auto_click_limit(3)

        c.set_auto(True)
        fired = stopped.wait(WAIT_TIMEOUT_S)
        _stop_and_join(c)

        assert fired, "on_auto_stopped was never called at the limit"
        assert reasons == ["limit"], "limit stop must report reason='limit'"
        assert len(ctl.of_kind("release")) == 3, "exactly `limit` clicks must be emitted"
        assert c.auto_session_count == 3, "session count must equal the limit"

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
        kinds = [k for k, _ in ctl.events]
        assert kinds[:3] == ["move", "press", "release"], "cursor moves before each click"

    def test_ignores_positions_when_list_is_empty(self, fast_clicker):
        ctl = RecordingController(target=2)
        fast_clicker.controller = ctl
        fast_clicker.set_use_positions(True)

        fast_clicker.set_auto(True)
        reached = ctl.reached.wait(WAIT_TIMEOUT_S)
        _stop_and_join(fast_clicker)

        assert reached, "auto loop never completed 2 clicks"
        assert ctl.of_kind("move") == [], "no cursor move without positions"

    def test_failed_cursor_move_still_clicks(self, fast_clicker, caplog):
        ctl = RecordingController(target=2, fail_moves=True)
        fast_clicker.controller = ctl
        fast_clicker.set_positions([(10, 20)])
        fast_clicker.set_use_positions(True)

        with caplog.at_level("ERROR", logger="pyautoclick.core.clicker"):
            fast_clicker.set_auto(True)
            reached = ctl.reached.wait(WAIT_TIMEOUT_S)
            _stop_and_join(fast_clicker)

        assert reached, "a refused cursor move must not stop the clicks"
        assert any("failed to move cursor" in r.message for r in caplog.records), (
            "the refused move must be logged"
        )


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
