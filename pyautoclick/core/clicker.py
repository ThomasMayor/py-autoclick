"""Click engine: hold mode + auto mode running on background threads.

Thread safety
-------------
All mutable state shared between the listener / loop threads and the UI
thread is protected by ``self.lock``. Setters used from the UI must go
through the explicit setter methods (``set_*``); the loops snapshot values
under the lock at the start of each iteration to avoid torn reads.

The lock is never held while calling the mouse controller: on Windows
``SendInput`` waits for the low-level hook of the mouse listener, whose
callback takes this lock.

Stop guarantees
---------------
Every start or stop of auto mode bumps ``_auto_generation`` under the lock and
wakes the loops through the ``_wake`` condition. Once ``panic_stop()``,
``set_auto(False)`` or ``shutdown()`` has returned:

- auto mode starts no new press, except one whose controller call was already
  being issued at that instant; that press is released at once;
- a button held by auto mode is released without waiting for the rest of the
  press duration, the interval or the jitter (``release()`` runs in a
  ``finally``).

After ``panic_stop()`` or ``shutdown()``, hold mode also emits no click until
the trigger is pressed again (same in-flight exception). ``set_auto(False)``
leaves hold mode alone.

A controller exception stops the affected mode (auto mode reports
``reason="error"``) instead of killing its thread, so the UI never shows a mode
as running while nothing clicks. ``shutdown()`` (main thread only) joins both
loop threads, waiting at most ``SHUTDOWN_JOIN_TIMEOUT_S`` for each.

``on_button_seen`` and ``on_auto_stopped`` run on the listener and loop threads
and must return at once (no wait for the UI thread): the listener handles one
event at a time, so a slow callback delays the trigger release behind it.

The listener also sees the engine's own clicks (asynchronously on X11 and
macOS), so the trigger must differ from both action buttons; ``Settings`` and
the UI enforce it.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable

from pynput import mouse
from pynput.mouse import Button, Controller

from pyautoclick.core import limits
from pyautoclick.core.timing import jittered

logger = logging.getLogger(__name__)

OnButtonSeen = Callable[[int, int, "Button", bool], None]
OnAutoStopped = Callable[..., None]  # accepts ``reason="..."`` kwarg

SHUTDOWN_JOIN_TIMEOUT_S = 1.0


class AutoClicker:
    """Two background loops: hold (gated by mouse trigger) and auto (free-running)."""

    def __init__(
        self,
        on_button_seen: OnButtonSeen | None = None,
        on_auto_stopped: OnAutoStopped | None = None,
    ) -> None:
        self.controller = Controller()
        self.lock = threading.RLock()  # all mutable state below
        self._wake = threading.Condition(self.lock)

        # Hold mode
        self.hold_enabled = threading.Event()
        self.hold_enabled.set()
        self.holding = threading.Event()
        self._cps = 15
        self._hold_jitter_ms = 0
        self._trigger: Button | None = None
        self._click_btn = Button.left

        # Auto mode
        self.auto_running = threading.Event()
        self._auto_generation = 0
        self._auto_btn = Button.left
        self._auto_interval_ms = 100
        self._auto_press_ms = 10
        self._auto_jitter_ms = 0
        self._auto_click_limit = 0
        self._auto_session_count = 0
        self._use_positions = False
        self._positions: list[tuple[int, int]] = []
        self._pos_idx = 0

        self._click_count = 0

        self.on_button_seen = on_button_seen
        self.on_auto_stopped = on_auto_stopped

        # Lifecycle
        self._stop_event = threading.Event()
        self._mouse_listener = mouse.Listener(on_click=self._on_click)
        self._mouse_listener.daemon = True
        self._mouse_listener.start()
        self._hold_thread = threading.Thread(
            target=self._hold_loop,
            name="autoclicker-hold",
            daemon=True,
        )
        self._auto_thread = threading.Thread(
            target=self._auto_loop,
            name="autoclicker-auto",
            daemon=True,
        )
        self._hold_thread.start()
        self._auto_thread.start()

    # ------------------------------------------------------------------
    # Read-only properties (locked snapshots) for UI tick
    # ------------------------------------------------------------------

    @property
    def click_count(self) -> int:
        with self.lock:
            return self._click_count

    @property
    def auto_session_count(self) -> int:
        with self.lock:
            return self._auto_session_count

    @property
    def auto_click_limit(self) -> int:
        with self.lock:
            return self._auto_click_limit

    @property
    def auto_generation(self) -> int:
        """Changes on every auto start or stop (panic included); see ``set_auto``."""
        with self.lock:
            return self._auto_generation

    @property
    def positions(self) -> list[tuple[int, int]]:
        # Returns a snapshot; mutating it doesn't affect the engine.
        # Use ``set_positions``/``add_position``/``clear_positions`` instead.
        with self.lock:
            return list(self._positions)

    # ------------------------------------------------------------------
    # Loops
    # ------------------------------------------------------------------

    def _hold_loop(self) -> None:
        while not self._stop_event.is_set():
            self.holding.wait()
            if self._stop_event.is_set():
                return
            with self.lock:
                if not self.holding.is_set():
                    continue
                btn = self._click_btn
                cps = self._cps
                jitter = self._hold_jitter_ms
            try:
                # press + release rather than click(): pynput's click() has no
                # try/finally, so a failing release would leave the button down.
                self.controller.press(btn)
                self._release(btn)
            except Exception:  # backend errors share no base class; the loop must survive
                logger.exception("hold click failed; hold released until the next trigger")
                self.holding.clear()
                continue
            with self.lock:
                self._click_count += 1
            self._stop_event.wait(jittered(1000.0 / max(1, cps), jitter) / 1000.0)

    def _auto_loop(self) -> None:
        while not self._stop_event.is_set():
            self.auto_running.wait()
            if self._stop_event.is_set():
                return

            with self.lock:
                if not self.auto_running.is_set():
                    continue
                generation = self._auto_generation
                btn = self._auto_btn
                press_ms = self._auto_press_ms
                jitter = self._auto_jitter_ms
                interval_ms = self._auto_interval_ms
                limit = self._auto_click_limit
                target = None
                if self._use_positions and self._positions:
                    target = self._positions[self._pos_idx % len(self._positions)]
                    self._pos_idx += 1

            try:
                clicked = self._auto_click(generation, btn, target, jittered(press_ms, jitter))
            except Exception:  # backend errors share no base class; the loop must survive
                logger.exception("auto click failed (target=%r); stopping auto mode", target)
                self._stop_auto(reason="error", only_generation=generation)
                continue
            if not clicked:
                continue

            with self.lock:
                self._click_count += 1
                if generation != self._auto_generation:
                    continue
                self._auto_session_count += 1
                reached = limit > 0 and self._auto_session_count >= limit
            if reached:
                self._stop_auto(reason="limit", only_generation=generation)
                continue

            self._wait_auto(generation, jittered(interval_ms, jitter))

    def _auto_click(
        self, generation: int, btn: Button, target: tuple[int, int] | None, press_ms: float
    ) -> bool:
        """Emit one auto click. Returns False if the session ended before the press.

        A failed cursor move raises before anything is pressed, so no click
        lands at a position other than the requested one.
        """
        if target is not None:
            with self.lock:
                if not self._auto_session_active(generation):
                    return False
            self.controller.position = target
        with self.lock:
            if not self._auto_session_active(generation):
                return False
        self.controller.press(btn)
        try:
            self._wait_auto(generation, press_ms)
        finally:
            self._release(btn)
        return True

    def _release(self, btn: Button) -> None:
        try:
            self.controller.release(btn)
        except Exception:  # backend errors share no base class; retry once below
            logger.warning("release of %r failed; retrying once", btn, exc_info=True)
            try:
                self.controller.release(btn)
            except Exception:
                logger.critical("%r may still be held down: release failed twice", btn)
                raise

    def _auto_session_active(self, generation: int) -> bool:
        """Must be called with ``self.lock`` held."""
        return generation == self._auto_generation and not self._stop_event.is_set()

    def _wait_auto(self, generation: int, duration_ms: float) -> None:
        """Sleep up to ``duration_ms``, returning early once the session ends."""
        with self._wake:
            self._wake.wait_for(
                lambda: not self._auto_session_active(generation),
                timeout=duration_ms / 1000.0,
            )

    def _stop_auto(self, *, reason: str, only_generation: int | None = None) -> None:
        """End the current auto session and notify ``on_auto_stopped``.

        With ``only_generation``, do nothing if that session already ended
        (a user stop or restart raced with the loop).
        """
        with self.lock:
            if only_generation is not None and only_generation != self._auto_generation:
                return
            was_running = self.auto_running.is_set()
            self._auto_generation += 1
            self.auto_running.clear()
            self._wake.notify_all()
        if (was_running or reason == "panic") and self.on_auto_stopped:
            try:
                self.on_auto_stopped(reason=reason)
            except Exception:  # never let a UI callback kill a loop or listener thread
                logger.exception("on_auto_stopped callback raised")

    # ------------------------------------------------------------------
    # Mouse listener
    # ------------------------------------------------------------------

    def _on_click(self, x: int, y: int, button: Button, pressed: bool) -> None:
        # State first: the callback also runs for the engine's own clicks, and
        # a slow one must never delay the release that ends a hold.
        with self.lock:
            if not self.hold_enabled.is_set():
                self.holding.clear()
            elif self._trigger is not None and button == self._trigger:
                if pressed:
                    self.holding.set()
                else:
                    self.holding.clear()
        if self.on_button_seen:
            try:
                self.on_button_seen(x, y, button, pressed)
            except Exception:  # never let a UI callback crash the listener
                logger.exception("on_button_seen callback raised")

    # ------------------------------------------------------------------
    # Setters (UI-thread)
    # ------------------------------------------------------------------

    def set_trigger(self, btn: Button) -> None:
        with self.lock:
            self._trigger = btn
            self.holding.clear()

    def set_click_btn(self, btn: Button) -> None:
        with self.lock:
            self._click_btn = btn

    def set_cps(self, cps: int) -> None:
        with self.lock:
            self._cps = limits.CPS.clamp(cps)

    def set_hold_jitter_ms(self, ms: int) -> None:
        with self.lock:
            self._hold_jitter_ms = limits.HOLD_JITTER_MS.clamp(ms)

    def set_auto_btn(self, btn: Button) -> None:
        with self.lock:
            self._auto_btn = btn

    def set_auto_interval_ms(self, ms: int) -> None:
        with self.lock:
            self._auto_interval_ms = limits.AUTO_INTERVAL_MS.clamp(ms)

    def set_auto_press_ms(self, ms: int) -> None:
        with self.lock:
            self._auto_press_ms = limits.AUTO_PRESS_MS.clamp(ms)

    def set_auto_jitter_ms(self, ms: int) -> None:
        with self.lock:
            self._auto_jitter_ms = limits.AUTO_JITTER_MS.clamp(ms)

    def set_auto_click_limit(self, n: int) -> None:
        with self.lock:
            self._auto_click_limit = limits.AUTO_CLICK_LIMIT.clamp(n)

    def set_use_positions(self, on: bool) -> None:
        with self.lock:
            self._use_positions = on

    def set_positions(self, positions: list[tuple[int, int]]) -> None:
        with self.lock:
            self._positions = [_in_range(pos) for pos in positions]
            self._pos_idx = 0

    def add_position(self, pos: tuple[int, int]) -> None:
        with self.lock:
            self._positions.append(_in_range(pos))

    def remove_position(self, idx: int) -> None:
        with self.lock:
            if 0 <= idx < len(self._positions):
                del self._positions[idx]

    def clear_positions(self) -> None:
        with self.lock:
            self._positions.clear()
            self._pos_idx = 0

    def set_hold_enabled(self, on: bool) -> None:
        with self.lock:
            if on:
                self.hold_enabled.set()
            else:
                self.hold_enabled.clear()
                self.holding.clear()

    def set_auto(self, on: bool, *, expected_generation: int | None = None) -> None:
        """Start or stop auto mode. Starting while already running is a no-op.

        With ``expected_generation`` (read from :attr:`auto_generation` when a
        start was requested), the start is dropped if any start or stop, a
        panic included, happened since: a delayed start can never undo a stop.
        """
        if not on:
            self._stop_auto(reason="user")
            return
        with self.lock:
            if self.auto_running.is_set() or self._stop_event.is_set():
                return
            if expected_generation is not None and expected_generation != self._auto_generation:
                return
            self._auto_generation += 1
            self._auto_session_count = 0
            self._pos_idx = 0
            self.auto_running.set()
            self._wake.notify_all()

    def reset_click_count(self) -> None:
        with self.lock:
            self._click_count = 0

    def panic_stop(self) -> None:
        """Stop both modes now. Thread-safe: may be called from a listener thread."""
        with self.lock:
            self.holding.clear()
        self._stop_auto(reason="panic")

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def shutdown(self) -> None:
        """Stop the mouse listener and both loops, releasing any held button.

        Safe to call multiple times. After calling, the clicker is unusable.
        """
        with self.lock:
            if self._stop_event.is_set():
                return
            self._stop_event.set()
            self._auto_generation += 1
            self._wake.notify_all()
        logger.info("shutting down clicker")
        # Wake up both wait()s so the loops can observe _stop_event
        self.holding.set()
        self.auto_running.set()
        try:
            self._mouse_listener.stop()
        except (RuntimeError, OSError):
            logger.exception("error stopping mouse listener")
        except AttributeError:
            # pynput xorg (Python 3.14): stop() during listener start-up hits a
            # missing _display_record because Thread already defines _context.
            logger.warning("mouse listener stopped during start-up", exc_info=True)
        for thread in (self._hold_thread, self._auto_thread):
            if thread is not threading.current_thread():
                thread.join(timeout=SHUTDOWN_JOIN_TIMEOUT_S)
                if thread.is_alive():
                    logger.warning(
                        "%s did not stop within %.1fs", thread.name, SHUTDOWN_JOIN_TIMEOUT_S
                    )
        # The wake-up sets above must not read as "running" afterwards.
        self.holding.clear()
        self.auto_running.clear()


def _in_range(pos: tuple[int, int]) -> tuple[int, int]:
    """A cursor move beyond these bounds raises in the backend and stops auto mode."""
    x, y = pos
    return limits.POSITION_COORDINATE.clamp(x), limits.POSITION_COORDINATE.clamp(y)
