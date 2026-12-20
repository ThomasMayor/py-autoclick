"""``core.hotkeys.parse_combo``: the check a combo passes before it is saved.

Headless and unmarked, so it runs on every system: the parser is the fake
pynput's, which splits and validates as the real one does. What each real
backend accepts is checked in tests/ui/test_ui_key_names_backends.py.
"""

from __future__ import annotations

import pytest

from pyautoclick.core.hotkeys import parse_combo


@pytest.mark.parametrize(
    "combo", ["a", "+", "<", "<f6>", "<ctrl>+<shift>+x", "<shift>++", "<ctrl>+<alt>+<f12>"]
)
def test_well_formed_combo_gives_its_keys(combo: str) -> None:
    keys = parse_combo(combo)

    assert keys is not None, f"{combo!r} is a combo the listener can match"
    assert len(keys) == len(combo.replace("++", "+p").split("+")) - (combo == "+"), (
        "one key per part"
    )


def test_order_and_case_of_the_keys_do_not_matter() -> None:
    reference = parse_combo("<ctrl>+<shift>+x")

    assert reference is not None, "precondition: the reference combo parses"
    assert parse_combo("x+<shift>+<ctrl>") == reference, "same keys in another order"
    assert parse_combo("<CTRL>+<Shift>+X") == reference, "same keys in capitals"
    assert parse_combo("<ctrl>+<shift>+y") != reference, "another key, another combo"


@pytest.mark.parametrize("combo", [None, "", "++", "<ctrl>+", "+<ctrl>"])
def test_nothing_or_an_unfinished_combo_is_refused(combo: object) -> None:
    assert parse_combo(combo) is None, f"{combo!r} names no complete set of keys"


@pytest.mark.parametrize("combo", [5, 5.0, True, b"a", ("a",), object()])
def test_value_that_is_not_text_is_refused(combo: object) -> None:
    assert parse_combo(combo) is None, f"{combo!r} is not a combo string"


@pytest.mark.parametrize("combo", [["a"], ["<ctrl>", "x"], {"a": 1}, {"a"}, [[]]])
def test_unhashable_value_is_refused_without_raising(combo: object) -> None:
    assert parse_combo(combo) is None, f"{combo!r} is not a combo string"


@pytest.mark.parametrize("combo", ["a+a", "<ctrl>+<ctrl>", "<ctrl>+x+<CTRL>", "ab", "<>", "ctrl+x"])
def test_repeated_or_malformed_key_is_refused(combo: str) -> None:
    assert parse_combo(combo) is None, f"{combo!r} is not a valid combo"


def test_very_long_combo_does_not_raise() -> None:
    letters = [chr(code) for code in range(0x4E00, 0x4E00 + 5000)]

    keys = parse_combo("+".join(letters))

    assert keys is not None and len(keys) == 5000, "every distinct key is kept"
    assert parse_combo("+".join(letters + letters[:1])) is None, "a repeated key is still seen"


@pytest.mark.parametrize(
    ("combo", "parses"),
    [
        ("é", True),
        ("<shift>+ß", True),
        ("<ctrl>+ش", True),  # right-to-left letter
        ("<ctrl>+ת", True),
        ("字", True),
        ("👍", True),  # one code point
        ("e\u0301", False),  # letter + combining accent: two code points
        ("👍🏽", False),  # emoji + skin tone modifier
        ("<ctrl>+\u202e", True),  # a bidi control is one character like any other
        ("\ud800", True),  # lone surrogate
    ],
)
def test_unicode_key_is_one_code_point(combo: str, parses: bool) -> None:
    assert (parse_combo(combo) is not None) is parses, f"{combo!r}: one part is one code point"


@pytest.mark.parametrize(
    "combo",
    [
        "../../etc/passwd",
        "<ctrl>+$(reboot)",
        "__import__('os').system('true')",
        "{x}",
        "%s%s%s",
        "a\x00b",
        "<ctrl>+x; rm -rf ~",
    ],
)
def test_hostile_text_is_refused_as_any_malformed_combo(combo: str) -> None:
    assert parse_combo(combo) is None, f"{combo!r} is only a string that names no key"
