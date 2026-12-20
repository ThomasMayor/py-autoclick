"""Button key resolution per backend vocabulary (pure logic, fake pynput)."""

from __future__ import annotations

import pytest
from pynput.mouse import Button

from pyautoclick.core.buttons import (
    ACTION_BUTTONS,
    ACTION_KEYS,
    TRIGGER_BUTTONS,
    TRIGGER_KEYS,
    effective_trigger,
    trigger_choices,
)

# What pynput's darwin backend offers: no side buttons at all.
DARWIN = {"middle": Button.middle, "right": Button.right}


@pytest.fixture
def darwin_vocabulary(monkeypatch):
    monkeypatch.setattr(TRIGGER_BUTTONS, "_cache", dict(DARWIN))


class TestFullVocabulary:
    def test_every_key_available(self):
        assert TRIGGER_BUTTONS.available() == TRIGGER_KEYS, "the fake backend has every key"

    def test_trigger_choices_exclude_both_actions(self):
        assert trigger_choices("right", "middle") == ["button8", "button9"], "no action button"

    def test_stored_trigger_kept_when_valid(self):
        assert effective_trigger("button9", "left", "left") == "button9", "valid key kept"


class TestWin32Vocabulary:
    """pynput's win32 backend names the side buttons x1/x2."""

    @pytest.fixture
    def win32_button(self, monkeypatch):
        import sys

        fake_button = type(Button.left)  # the conftest fake's button class

        class Win32Button:
            left, middle, right = Button.left, Button.middle, Button.right
            x1, x2 = fake_button("x1"), fake_button("x2")

        monkeypatch.setattr(sys.modules["pynput.mouse"], "Button", Win32Button)
        monkeypatch.setattr(TRIGGER_BUTTONS, "_cache", None)
        return Win32Button

    def test_side_buttons_resolve_to_x1_x2(self, win32_button):
        assert TRIGGER_BUTTONS["button8"] == win32_button.x1, "button8 is X1 on Windows"
        assert TRIGGER_BUTTONS["button9"] == win32_button.x2, "button9 is X2 on Windows"
        assert TRIGGER_BUTTONS.available() == TRIGGER_KEYS, "every trigger key is available"


class TestDarwinVocabulary:
    def test_side_buttons_are_not_offered(self, darwin_vocabulary):
        assert TRIGGER_BUTTONS.available() == ["middle", "right"], "darwin has no side buttons"

    def test_side_button_falls_back_to_a_free_button(self, darwin_vocabulary):
        assert effective_trigger("button8", "left", "right") == "middle", "middle is free"

    def test_hold_action_is_avoided_before_auto_action(self, darwin_vocabulary):
        """With both buttons taken, the trigger may equal the auto action, never the hold one."""
        assert effective_trigger("button8", "middle", "right") == "right", "hold action wins"

    def test_choices_never_empty(self, darwin_vocabulary):
        assert trigger_choices("middle", "right") == ["right"], "relaxed, not empty"

    def test_unknown_key_raises_key_error(self, darwin_vocabulary):
        with pytest.raises(KeyError):
            TRIGGER_BUTTONS["button8"]


NOT_A_KEY = [
    None,
    "",
    8,
    ["button8"],
    {"button8": 1},
    "BUTTON8",
    "button10",
    "button8 ",
    "\u202ebutton8",
    "bouton8\u0301",
    "../button8",
    "__class__",
]
NOT_A_KEY_IDS = [
    "none",
    "empty",
    "int",
    "list",
    "dict",
    "wrong-case",
    "out-of-range",
    "trailing-space",
    "rtl-override",
    "combining-accent",
    "path-traversal",
    "attribute-name",
]


class TestKeyInputFamilies:
    """``in`` is how ``Settings.load`` validates a stored key: it must answer
    for any JSON value, hashable or not (CLAUDE.md 4.7)."""

    @pytest.mark.parametrize("key", NOT_A_KEY, ids=NOT_A_KEY_IDS)
    def test_unknown_value_is_not_a_key(self, key):
        assert key not in TRIGGER_BUTTONS, f"{key!r} is not a trigger key"
        assert key not in ACTION_BUTTONS, f"{key!r} is not an action key"

    def test_every_listed_key_is_a_key(self):
        assert all(k in TRIGGER_BUTTONS for k in TRIGGER_KEYS), "every trigger key is known"
        assert all(k in ACTION_BUTTONS for k in ACTION_KEYS), "every action key is known"
        assert "left" not in TRIGGER_BUTTONS, "the left button can never be the hold trigger"

    @pytest.mark.parametrize("key", NOT_A_KEY, ids=NOT_A_KEY_IDS)
    def test_unknown_trigger_falls_back_to_a_real_button(self, key):
        chosen = effective_trigger(key, "left", "right")

        assert chosen == "button8", "the first free trigger replaces a value that is not a key"

    @pytest.mark.parametrize("key", NOT_A_KEY, ids=NOT_A_KEY_IDS)
    def test_unknown_actions_exclude_nothing(self, key):
        assert trigger_choices(key, key) == TRIGGER_KEYS, "only a real action key is excluded"
