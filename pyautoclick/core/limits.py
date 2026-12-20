"""Bounds of every numeric setting: the single source shared by UI, persistence and engine.

The UI derives its spinbox ranges and clamps from here, ``Settings.load``
clamps out-of-range values to the nearest bound, and the engine setters clamp
again as a last line of defence (a huge value would make ``Condition.wait``
overflow on a loop thread). Saved pointer positions are clamped on load to
``POSITION_COORDINATE``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final


@dataclass(frozen=True)
class Bounds:
    """Inclusive integer range ``[lo, hi]``."""

    lo: int
    hi: int

    def __post_init__(self) -> None:
        if self.lo > self.hi:
            raise ValueError(f"empty bounds [{self.lo}, {self.hi}]")

    def clamp(self, value: int) -> int:
        return max(self.lo, min(self.hi, value))


CPS: Final = Bounds(1, 200)
HOLD_JITTER_MS: Final = Bounds(0, 10_000)
AUTO_INTERVAL_MS: Final = Bounds(1, 600_000)
AUTO_PRESS_MS: Final = Bounds(0, 60_000)
AUTO_JITTER_MS: Final = Bounds(0, 60_000)
AUTO_CLICK_LIMIT: Final = Bounds(0, 10_000_000)

# The X11 protocol carries pointer coordinates as signed 16-bit integers: beyond
# this range the move raises instead of being clamped to the screen edge.
POSITION_COORDINATE: Final = Bounds(-32_768, 32_767)

SETTING_BOUNDS: Final[dict[str, Bounds]] = {
    "cps": CPS,
    "hold_jitter_ms": HOLD_JITTER_MS,
    "auto_interval_ms": AUTO_INTERVAL_MS,
    "auto_press_ms": AUTO_PRESS_MS,
    "auto_jitter_ms": AUTO_JITTER_MS,
    "auto_click_limit": AUTO_CLICK_LIMIT,
}
