"""``jittered``: the random part of every wait of the click loops.

``random.uniform`` is the boundary: the tests replace it to see what is asked
of it and to choose what it draws. The loops' use of the result is tested in
``tests/core/test_clicker.py``.
"""

from __future__ import annotations

import random

import pytest

from pyautoclick.core.timing import jittered


@pytest.fixture
def uniform(monkeypatch):
    """Replace ``random.uniform``: records the bounds asked, draws ``uniform.draw(low, high)``."""

    class Uniform:
        def __init__(self) -> None:
            self.asked: list[tuple[float, float]] = []
            self.draw = lambda low, high: high

        def __call__(self, low: float, high: float) -> float:
            self.asked.append((low, high))
            return self.draw(low, high)

    fake = Uniform()
    monkeypatch.setattr("random.uniform", fake)
    return fake


class TestJitterRange:
    def test_draws_between_minus_and_plus_the_jitter(self, uniform):
        jittered(100, 30)

        assert uniform.asked == [(-30, 30)], "one draw, as far below the value as above"

    @pytest.mark.parametrize(("drawn", "expected"), [(30.0, 130.0), (-30.0, 70.0), (0.0, 100.0)])
    def test_adds_what_was_drawn(self, uniform, drawn, expected):
        uniform.draw = lambda low, high: drawn

        result = jittered(100, 30)

        assert result == pytest.approx(expected), f"100 ms with a draw of {drawn} ms"

    def test_real_draws_fall_on_both_sides_within_the_jitter(self, monkeypatch):
        monkeypatch.setattr("random.uniform", random.Random(20261220).uniform)

        results = [jittered(100, 30) for _ in range(200)]

        assert min(results) >= 70 and max(results) <= 130, "never further than the jitter"
        assert min(results) < 100 < max(results), "a wait is sometimes shorter, sometimes longer"
        assert len(set(results)) > 100, "the waits must really vary"


class TestNoJitter:
    @pytest.mark.parametrize("jitter", [0, 0.0, -1, -1000])
    def test_no_draw_and_the_value_unchanged(self, uniform, jitter):
        result = jittered(250, jitter)

        assert result == 250, "without jitter the wait is the configured one"
        assert uniform.asked == [], "nothing is drawn when there is no jitter"


class TestNeverNegative:
    def test_draw_below_zero_is_floored(self, uniform):
        uniform.draw = lambda low, high: low

        result = jittered(5, 50)

        assert result == 0.0, "a wait shorter than nothing is no wait"

    @pytest.mark.parametrize("jitter", [0, 10])
    def test_negative_value_is_floored(self, uniform, jitter):
        uniform.draw = lambda low, high: 0.0

        result = jittered(-20, jitter)

        assert result == 0.0, "a negative wait would raise in the loop"
