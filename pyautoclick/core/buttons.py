"""Mouse button identifiers.

Stable language-agnostic keys -> pynput Button objects. Combobox labels are
resolved via the i18n layer (translation keys ``trigger_<key>`` and
``action_<key>``).

pynput is imported lazily
-------------------------
``pynput.mouse``'s xorg backend tries to acquire an X display at import time,
which breaks headless environments (CI runners, container builds, IDEs without
a screen). By exposing the button maps as ``_ButtonMap`` proxies, modules that
only need to *check* whether a key is valid (``persistence/migrations.py``,
``persistence/settings.py``) can import this module without triggering the
pynput chain.

The lazy load happens on the first ``__getitem__`` call, which is only made
from the UI / engine code paths that already require a display.

Backends do not share one ``Button`` vocabulary
-----------------------------------------------
pynput's xorg backend names the side buttons ``button8`` / ``button9``, win32
names them ``x1`` / ``x2``, and darwin has no side buttons at all (its listener
reports them as ``middle``). Keys are therefore resolved through aliases, and
keys the running backend cannot provide are left out of :meth:`available`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator

    from pynput.mouse import Button

TRIGGER_KEYS = ["button8", "button9", "middle", "right"]
ACTION_KEYS = ["left", "right", "middle"]

_BACKEND_NAMES: dict[str, tuple[str, ...]] = {
    "button8": ("button8", "x1"),
    "button9": ("button9", "x2"),
}


class _ButtonMap:
    """Mapping ``str -> pynput.mouse.Button`` with deferred pynput import."""

    def __init__(self, keys: list[str]) -> None:
        self._keys: tuple[str, ...] = tuple(keys)
        self._cache: dict[str, Button] | None = None

    def _load(self) -> dict[str, Button]:
        if self._cache is None:
            from pynput.mouse import Button as _Button

            cache: dict[str, Button] = {}
            for key in self._keys:
                for name in _BACKEND_NAMES.get(key, (key,)):
                    button = getattr(_Button, name, None)
                    if button is not None:
                        cache[key] = button
                        break
            self._cache = cache
        return self._cache

    def __getitem__(self, key: str) -> Button:
        """Raise ``KeyError`` for a key the running backend cannot provide."""
        return self._load()[key]

    def available(self) -> list[str]:
        """Keys the running pynput backend can provide, in display order."""
        loaded = self._load()
        return [k for k in self._keys if k in loaded]

    def choices(self, avoid: tuple[str, ...] = ()) -> list[str]:
        """Available keys minus ``avoid``, most important exclusion first.

        If excluding every key in ``avoid`` leaves nothing (macOS offers only
        middle and right), the last exclusions are dropped one by one.
        """
        available = self.available()
        for n in range(len(avoid), -1, -1):
            candidates = [k for k in available if k not in avoid[:n]]
            if candidates:
                return candidates
        return available

    def effective(self, key: str, *, avoid: tuple[str, ...] = ()) -> str:
        """``key`` if it is among :meth:`choices`, else the first choice.

        Settings keep the stored key, so a config moved between machines keeps
        its trigger wherever the button exists.
        """
        candidates = self.choices(avoid)
        return key if key in candidates else candidates[0]

    def __contains__(self, key: object) -> bool:
        return key in self._keys

    def __iter__(self) -> Iterator[str]:
        return iter(self._keys)

    def keys(self) -> tuple[str, ...]:
        return self._keys


TRIGGER_BUTTONS: _ButtonMap = _ButtonMap(TRIGGER_KEYS)
ACTION_BUTTONS: _ButtonMap = _ButtonMap(ACTION_KEYS)


def trigger_choices(action: str, auto_action: str) -> list[str]:
    """Trigger keys offered for these actions.

    The listener also sees the engine's own clicks, so a trigger equal to the
    hold action ends the hold after one click and a trigger equal to the auto
    action starts hold clicks on every auto click.
    """
    return TRIGGER_BUTTONS.choices((action, auto_action))


def effective_trigger(trigger: str, action: str, auto_action: str) -> str:
    """The trigger key actually used on this backend for these settings."""
    return TRIGGER_BUTTONS.effective(trigger, avoid=(action, auto_action))
