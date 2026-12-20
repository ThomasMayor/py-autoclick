"""Global hotkey manager: single keyboard listener, multiple bindings."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import Any

from pynput import keyboard

logger = logging.getLogger(__name__)

# X11 names a key by the keysym at the current shift level: while Shift is
# held, Alt is Meta_L, Tab is ISO_Left_Tab, Print is Sys_Req and Pause is Break.
# Folded to the form ``canonical()`` gives the unshifted key, so that a press
# and its release name the same key. Tab, Print and Pause are written as key
# codes: pynput's macOS ``Key`` has no ``print_screen`` or ``pause`` member.
_X11_LEVEL_ALIASES: dict[int, object] = {
    0xFFE7: keyboard.Key.alt,
    0xFFE8: keyboard.Key.alt,
    0xFE20: keyboard.KeyCode.from_vk(0xFF09),
    0xFF15: keyboard.KeyCode.from_vk(0xFF61),
    0xFF6B: keyboard.KeyCode.from_vk(0xFF13),
}
# Keysyms X11 gives a modifier key at another level (ISO_Next_Group with the
# layout-switch options, ISO_Level3_Shift...). One name for several keys: its
# release does not say which key went up. No Windows or macOS key code is in
# these ranges: there an unmatched release is ordinary (macOS reports fn, press
# and release alike, as a release) and must not empty the pressed keys.
_X11_ISO_KEYSYMS = range(0xFE00, 0xFF00)
# Caps_Lock and Shift_Lock: with shift:both_capslock, the name Shift is
# released under.
_X11_LOCK_KEYSYMS = (0xFFE5, 0xFFE6)
# The X11 keysyms of keys that type no character, as ``canonical()`` reports
# every named key but the modifiers. One that matches no pressed key is a key
# released under another name than it was pressed with.
_X11_FUNCTION_KEYSYMS = range(0xFE00, 0x10000)


class HotkeyManager:
    """One keyboard listener dispatching to several bindings.

    Each binding is a dict ``{combo, mode, on_press, on_release?, always?}``
    where ``mode`` is ``"toggle"`` (callback once when all keys pressed) or
    ``"momentary"`` (callbacks at full-press and full-release). ``always``
    exempts the binding from :meth:`set_suspended` (emergency stop).

    Callbacks run on the listener thread, after ``_lock`` is released, and
    must return at once: while one waits (for the Tk main thread, say), no
    later key is processed, the emergency stop included.
    """

    def __init__(self) -> None:
        self.listener: keyboard.Listener | None = None
        self.bindings: list[dict[str, Any]] = []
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

    def configure(self, specs: list[dict[str, Any]]) -> list[str]:
        """(Re)configure the listener with the given bindings.

        Returns the list of combo strings that failed to parse. A momentary
        binding held at that moment is released first: the new listener forgets
        the pressed keys and would never report the end of that hold.
        """
        self.stop()
        new_bindings = []
        invalid: list[str] = []
        for spec in specs:
            combo = spec.get("combo") or ""
            if isinstance(combo, str):
                combo = combo.strip()
            if not combo:
                continue
            keys = parse_combo(combo)
            if keys is None:
                logger.warning("invalid hotkey combo %r — ignored", combo)
                invalid.append(str(combo))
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
            held = [
                b["on_release"]
                for b in self.bindings
                if b["active"] and b["mode"] == "momentary" and b["on_release"] and not b["muted"]
            ]
            self.bindings = new_bindings
            self.pressed = set()
        _run_callbacks(held, "on_release")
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
                key = self.listener.canonical(key)
            except (AttributeError, ValueError):
                return key
        vk = getattr(key, "vk", None)
        return _X11_LEVEL_ALIASES.get(vk, key) if isinstance(vk, int) else key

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
            vk = getattr(ck, "vk", None)
            # With the XKB layout-switch options, Shift held with Alt is
            # released as ISO_Next_Group, the name Alt was pressed under: even
            # a release that matches may be another key's. Missing a combo
            # beats firing one on a stuck key.
            emptied = (
                vk in _X11_ISO_KEYSYMS
                or (vk in _X11_LOCK_KEYSYMS and keyboard.Key.shift in self.pressed)
                or (not was_pressed and vk in _X11_FUNCTION_KEYSYMS)
            )
            if emptied:
                self.pressed.clear()
            elif not was_pressed or isinstance(ck, keyboard.Key):
                _forget_character_keys(self.pressed)
            for b in self.bindings:
                if not b["active"] or b["keys"].issubset(self.pressed):
                    continue
                if b["mode"] == "toggle" and ck not in b["keys"]:
                    # A toggle ends when one of its own keys goes up: ended
                    # because other keys were forgotten, the repeat of its key
                    # still held would toggle again.
                    continue
                b["active"] = False
                if b["mode"] == "momentary" and b["on_release"] and not b["muted"]:
                    due.append(b["on_release"])
        _run_callbacks(due, "on_release")


def parse_combo(combo: object) -> frozenset[object] | None:
    """Keys of ``combo`` as the running pynput backend names them, or ``None``
    if that backend cannot parse it. Anything but a string gives ``None``.

    The key names differ per backend (X11 stops at ``<f20>``, macOS has no
    ``<insert>`` or ``<pause>``): a combo is checked here before it is saved.
    Two combos made of the same keys compare equal, whatever their order.
    """
    if not isinstance(combo, str):
        return None
    try:
        return frozenset(keyboard.HotKey.parse(combo))
    except (ValueError, TypeError):
        return None


def _forget_character_keys(pressed: set[object]) -> None:
    """Forget the pressed keys that type a character.

    X11 and macOS report such a key at the shift level of each event: Shift+1
    is pressed as ``!`` then, once Shift is up, repeated and released as
    ``1``. A ``!`` left in ``pressed`` would let Shift alone fire ``<shift>+!``
    later. Called when a modifier is released and when the release of a
    character matches no pressed key. Keys without a character (modifiers,
    function keys, space) are kept; a character key still held comes back with
    its next repeat.
    """
    pressed.difference_update([k for k in pressed if getattr(k, "char", None) is not None])


def _run_callbacks(callbacks: list[Callable[[], None]], kind: str) -> None:
    for cb in callbacks:
        try:
            cb()
        except Exception:  # never let user callback kill the listener
            logger.exception("hotkey %s callback raised", kind)
