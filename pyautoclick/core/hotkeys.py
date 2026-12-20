"""Global hotkey manager: single keyboard listener, multiple bindings."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable

from pynput import keyboard

logger = logging.getLogger(__name__)


class HotkeyManager:
    """One keyboard listener dispatching to several bindings.

    Each binding is a dict ``{combo, mode, on_press, on_release?, always?}``
    where ``mode`` is ``"toggle"`` (callback once when all keys pressed) or
    ``"momentary"`` (callbacks at full-press and full-release). ``always``
    exempts the binding from :meth:`set_suspended` (emergency stop).

    Callbacks run on the listener thread *after* ``_lock`` is released: a
    callback that waits for the Tk main thread (``root.after`` from a worker
    thread) must never block ``configure()`` running on that main thread.
    """

    def __init__(self) -> None:
        self.listener: keyboard.Listener | None = None
        self.bindings: list[dict] = []
        self.pressed: set[object] = set()
        self._suspended = False
        self._lock = threading.Lock()

    def set_suspended(self, on: bool) -> None:
        """Silence the bindings (except ``always`` ones) while a combo is recorded.

        Presses are still tracked: a combo pressed meanwhile stays silent until
        it is released, so a key held across the resume cannot fire.
        """
        with self._lock:
            self._suspended = on

    def configure(self, specs: list[dict]) -> list[str]:
        """(Re)configure the listener with the given bindings.

        Returns the list of combo strings that failed to parse.
        """
        self.stop()
        new_bindings = []
        invalid: list[str] = []
        for spec in specs:
            combo = (spec.get("combo") or "").strip()
            if not combo:
                continue
            try:
                keys = frozenset(keyboard.HotKey.parse(combo))
            except (ValueError, TypeError):
                logger.warning("invalid hotkey combo %r — ignored", combo)
                invalid.append(combo)
                continue
            new_bindings.append(
                {
                    "combo": combo,
                    "keys": keys,
                    "mode": spec["mode"],
                    "on_press": spec.get("on_press"),
                    "on_release": spec.get("on_release"),
                    "always": bool(spec.get("always")),
                    "active": False,
                    "muted": False,
                }
            )
        with self._lock:
            self.bindings = new_bindings
            self.pressed = set()
        if new_bindings:
            self.listener = keyboard.Listener(on_press=self._on_press, on_release=self._on_release)
            self.listener.start()
        return invalid

    def stop(self) -> None:
        if self.listener is not None:
            try:
                self.listener.stop()
            except (RuntimeError, OSError):
                logger.exception("error stopping keyboard listener")
            except AttributeError:
                # pynput xorg (Python 3.14): stop() during listener start-up hits a
                # missing _display_record because Thread already defines _context.
                logger.warning("keyboard listener stopped during start-up", exc_info=True)
            self.listener = None

    def _canonical(self, key: object) -> object:
        if self.listener is not None:
            try:
                return self.listener.canonical(key)
            except (AttributeError, ValueError):
                return key
        return key

    def _on_press(self, key: object) -> None:
        ck = self._canonical(key)
        due: list[Callable[[], None]] = []
        with self._lock:
            self.pressed.add(ck)
            for b in self.bindings:
                if not b["active"] and b["keys"].issubset(self.pressed):
                    b["active"] = True
                    b["muted"] = self._suspended and not b["always"]
                    if b["on_press"] and not b["muted"]:
                        due.append(b["on_press"])
        _run_callbacks(due, "on_press")

    def _on_release(self, key: object) -> None:
        ck = self._canonical(key)
        due: list[Callable[[], None]] = []
        with self._lock:
            was_pressed = ck in self.pressed
            self.pressed.discard(ck)
            if not was_pressed or isinstance(ck, keyboard.Key):
                _forget_character_keys(self.pressed)
            for b in self.bindings:
                if b["active"] and not b["keys"].issubset(self.pressed):
                    b["active"] = False
                    if b["mode"] == "momentary" and b["on_release"] and not b["muted"]:
                        due.append(b["on_release"])
        _run_callbacks(due, "on_release")


def _forget_character_keys(pressed: set[object]) -> None:
    """Forget the pressed keys that type a character.

    X11 and macOS report such a key at the shift level of each event: Shift+1
    is pressed as ``!`` then, once Shift is up, repeated and released as
    ``1``. A ``!`` left in ``pressed`` would let Shift alone fire ``<shift>+!``
    later. Called when a modifier is released and when a release matches no
    pressed key. Keys without a character (modifiers, function keys, space)
    are kept; a character key still held comes back with its next repeat.
    """
    pressed.difference_update([k for k in pressed if getattr(k, "char", None) is not None])


def _run_callbacks(callbacks: list[Callable[[], None]], kind: str) -> None:
    for cb in callbacks:
        try:
            cb()
        except Exception:  # never let user callback kill the listener
            logger.exception("hotkey %s callback raised", kind)
