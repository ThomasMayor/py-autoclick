"""Shortening of the status text (pure function, no display)."""

from __future__ import annotations

import pytest

from pyautoclick.ui.constants import STATUS_ELLIPSIS
from pyautoclick.ui.status_bar import list_shortcuts, shorten


def _ten_per_char(text: str) -> int:
    return 10 * len(text)


def test_text_that_fits_is_unchanged() -> None:
    assert shorten("Idle", 40, _ten_per_char) == "Idle", "exactly enough room: nothing to cut"


def test_text_is_cut_to_the_longest_beginning_that_fits_with_the_ellipsis() -> None:
    shown = shorten("Auto mode running", 100, _ten_per_char)

    assert shown == "Auto mode" + STATUS_ELLIPSIS, "nine characters and the ellipsis make 100"
    assert _ten_per_char(shown) <= 100, "the result fits"


def test_space_before_the_ellipsis_is_dropped() -> None:
    shown = shorten("Auto mode running", 110, _ten_per_char)

    assert shown == "Auto mode" + STATUS_ELLIPSIS, "no blank between the last word and the ellipsis"


@pytest.mark.parametrize("available", [9, 0, -500])
def test_ellipsis_alone_when_nothing_fits(available: int) -> None:
    assert shorten("Clicking", available, _ten_per_char) == STATUS_ELLIPSIS, (
        "a status exists: the bar must not look empty"
    )


def test_empty_text_stays_empty() -> None:
    assert shorten("", -1, _ten_per_char) == "", "nothing to announce, nothing to cut"


@pytest.mark.parametrize(
    "text",
    [
        "الوضع التلقائي يعمل",  # right-to-left
        "מצב אוטומטי פועל",
        "自動モード実行中 (10000000/10000000)",
        "e\u0301te\u0301 👍🏽 mode",  # combining marks, emoji with a modifier
        "../../etc/passwd; {x} %s $(reboot)",
    ],
)
@pytest.mark.parametrize("available", [0, 35, 80, 10_000])
def test_any_text_gives_a_beginning_of_it_that_fits(text: str, available: int) -> None:
    shown = shorten(text, available, _ten_per_char)

    cut = shown.removesuffix(STATUS_ELLIPSIS)
    assert shown == text or text.startswith(cut), "the result is the text or its beginning"
    assert shown in (text, STATUS_ELLIPSIS) or _ten_per_char(shown) <= available, "and it fits"


def test_width_is_asked_to_the_caller_not_guessed() -> None:
    """Characters differ in width: the measure decides, not the length."""
    widths = {"W": 30, "i": 4}

    def measure(text: str) -> int:
        return sum(widths.get(char, 10) for char in text)

    assert shorten("iiiiiiiiii", 50, measure) == "iiiiiiiiii", "ten narrow letters take 40"
    assert shorten("WWWWWWWWWW", 50, measure) == "W" + STATUS_ELLIPSIS, (
        "one wide letter and the ellipsis"
    )


class TestKeepingTheEnd:
    def test_text_is_cut_to_the_longest_end_that_fits_after_the_ellipsis(self) -> None:
        shown = shorten("<ctrl>+<alt>+<f8>", 100, _ten_per_char, keep_end=True)

        assert shown == STATUS_ELLIPSIS + "<alt>+<f8>"[1:], (
            "the ellipsis and the last nine characters"
        )
        assert _ten_per_char(shown) <= 100, "the result fits"

    def test_space_after_the_ellipsis_is_dropped(self) -> None:
        shown = shorten("stop <f8>", 60, _ten_per_char, keep_end=True)

        assert shown == STATUS_ELLIPSIS + "<f8>", "no blank between the ellipsis and the first word"

    def test_text_that_fits_is_unchanged(self) -> None:
        assert shorten("<f8>", 40, _ten_per_char, keep_end=True) == "<f8>", "nothing to cut"

    @pytest.mark.parametrize("available", [9, 0, -500])
    def test_ellipsis_alone_when_nothing_fits(self, available: int) -> None:
        assert shorten("<f8>", available, _ten_per_char, keep_end=True) == STATUS_ELLIPSIS, (
            "something was there: the bar must not look empty"
        )


def _label(combos: str) -> str:
    return f"Keys: {combos}"


class TestListOfShortcuts:
    """``list_shortcuts``: which shortcuts are listed when not all of them fit."""

    COMBOS = ("<f6>", "<f7>", "<f8>")

    def test_all_are_listed_when_they_fit(self) -> None:
        shown = list_shortcuts(self.COMBOS, 240, _ten_per_char, _label)

        assert shown == "Keys: <f6> | <f7> | <f8>", "24 characters fit 240 pixels"

    def test_first_shortcut_goes_first(self) -> None:
        shown = list_shortcuts(self.COMBOS, 239, _ten_per_char, _label)

        assert shown == f"Keys: {STATUS_ELLIPSIS} | <f7> | <f8>", "one ellipsis for the missing one"

    def test_last_shortcut_is_the_last_one_left(self) -> None:
        shown = list_shortcuts(self.COMBOS, 140, _ten_per_char, _label)

        assert shown == f"Keys: {STATUS_ELLIPSIS} | <f8>", "the emergency stop is listed last"

    def test_end_of_the_last_shortcut_when_even_it_does_not_fit(self) -> None:
        shown = list_shortcuts(("<f6>", "<ctrl>+<shift>+<f8>"), 100, _ten_per_char, _label)

        assert shown == STATUS_ELLIPSIS + "ift>+<f8>", "its key is the part that tells it apart"

    def test_single_shortcut(self) -> None:
        assert list_shortcuts(("<f8>",), 100, _ten_per_char, _label) == "Keys: <f8>", "it fits"
        assert list_shortcuts(("<f8>",), 99, _ten_per_char, _label) == "<f8>", (
            "the label gives way before the shortcut"
        )

    def test_no_shortcut_gives_an_empty_text(self) -> None:
        assert list_shortcuts((), 0, _ten_per_char, _label) == "", "nothing to list"

    @pytest.mark.parametrize(
        "combos",
        [
            ("<ctrl>+ش", "<ctrl>+ת", "<cmd>+字"),
            ("👍", "e\u0301", "<ctrl>+<alt>+<shift>+<cmd>+<print_screen>"),
            ("../../etc/passwd", "{x}", "%s $(reboot)"),
        ],
    )
    @pytest.mark.parametrize("available", [-5, 0, 35, 120, 300, 10_000])
    def test_result_fits_and_ends_like_the_last_shortcut(
        self, combos: tuple[str, ...], available: int
    ) -> None:
        shown = list_shortcuts(combos, available, _ten_per_char, _label)

        assert shown == STATUS_ELLIPSIS or _ten_per_char(shown) <= available, "the result fits"
        assert combos[-1].endswith(shown.removeprefix(STATUS_ELLIPSIS)) or shown.endswith(
            combos[-1]
        ), "what is left ends like the last shortcut"
