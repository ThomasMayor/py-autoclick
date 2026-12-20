"""``limits``: the one table of numeric bounds, and its clamp (CLAUDE.md pitfall #19)."""

from __future__ import annotations

import dataclasses

import pytest

from pyautoclick.core import limits
from pyautoclick.core.limits import SETTING_BOUNDS, Bounds


class TestClamp:
    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            (-(10**18), 1),
            (-1, 1),
            (0, 1),
            (1, 1),
            (2, 2),
            (199, 199),
            (200, 200),
            (201, 200),
            (10**18, 200),
        ],
    )
    def test_value_is_brought_to_the_nearest_bound(self, value, expected):
        assert Bounds(1, 200).clamp(value) == expected, f"{value} clamped to [1, 200]"

    def test_single_value_range_is_allowed(self):
        assert Bounds(7, 7).clamp(99) == 7, "lo == hi leaves one possible value"

    def test_empty_range_is_refused(self):
        with pytest.raises(ValueError, match="empty bounds"):
            Bounds(5, 4)

    def test_bounds_cannot_be_changed(self):
        bounds = Bounds(1, 200)

        with pytest.raises(dataclasses.FrozenInstanceError):
            bounds.hi = 10_000

    @pytest.mark.parametrize(
        "value",
        [None, "", "150", "١٥٠", [150], {"cps": 150}, "150; rm -rf ~"],
        ids=["none", "empty", "digits", "arabic-digits", "list", "dict", "injection"],
    )
    def test_what_is_not_a_number_is_never_passed_through(self, value):
        """The callers convert first (``int(...)`` in the UI, the type check of
        ``Settings.load``): a clamp must not let anything else through."""
        with pytest.raises(TypeError):
            Bounds(1, 200).clamp(value)


class TestTable:
    def test_every_bounded_setting_is_an_integer_setting(self):
        from pyautoclick.persistence.settings import Settings

        defaults = Settings()

        for name in SETTING_BOUNDS:
            assert isinstance(getattr(defaults, name), int), f"{name} must be a numeric setting"

    def test_defaults_are_within_their_bounds(self):
        from pyautoclick.persistence.settings import Settings

        defaults = Settings()

        for name, bounds in SETTING_BOUNDS.items():
            value = getattr(defaults, name)
            assert bounds.clamp(value) == value, f"the default {name}={value} is out of bounds"

    def test_longest_wait_is_one_a_thread_wait_accepts(self):
        """``Condition.wait`` overflows above ``threading.TIMEOUT_MAX`` seconds."""
        import threading

        longest_jitter_ms = max(limits.AUTO_JITTER_MS.hi, limits.HOLD_JITTER_MS.hi)

        for bounds in (limits.AUTO_INTERVAL_MS, limits.AUTO_PRESS_MS):
            seconds = (bounds.hi + longest_jitter_ms) / 1000
            assert seconds < threading.TIMEOUT_MAX, f"a wait of {seconds} s would overflow"

    def test_coordinates_fit_the_x11_protocol(self):
        assert (limits.POSITION_COORDINATE.lo, limits.POSITION_COORDINATE.hi) == (
            -32_768,
            32_767,
        ), "X11 carries pointer coordinates as signed 16-bit integers"
