"""Key decoding of the hotkey capture dialog (pure functions, no display).

Tk's event.state bits mean different keys per windowing system; the table
follows Tk's sources (tkWinX.c: Alt = 0x20000, NumLock = Mod1; macOS:
Command = Mod1, Option = Mod2). Only X11 has been checked on a real machine.

The X11 key events below carry the values Tk 8.6 reported under Xvfb for
real key presses (us, fr, ch-fr, de, ru layouts); Tk 9.0 names printable
keysyms after their character and gives no ``char`` beyond Latin-1. The
expected tokens are what the real pynput listener's ``canonical()`` returned
for the same presses. tests/ui/test_hotkey_capture_x11.py replays some of them
end to end. The win32 and aqua cases follow pynput's and Tk's sources,
untested on those systems except ``_unmodified_char_win32`` on the Windows CI
runners.
"""

from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

from pyautoclick.ui.widgets.capture_dialog import (
    _unmodified_char_win32,
    held_modifiers,
    key_token,
    modifiers_from_state,
)

CTRL, SHIFT, MOD1, MOD2, MOD4, WIN_ALT = 0x4, 0x1, 0x8, 0x10, 0x40, 0x20000


@pytest.mark.parametrize(
    ("ws", "state", "expected"),
    [
        ("x11", CTRL | SHIFT, ["<ctrl>", "<shift>"]),
        ("x11", MOD1, ["<alt>"]),
        ("x11", MOD4, ["<cmd>"]),
        ("win32", CTRL | MOD1, ["<ctrl>"]),  # Mod1 is NumLock on Windows, not Alt
        ("win32", CTRL | WIN_ALT, ["<ctrl>", "<alt>"]),
        ("aqua", MOD1, ["<cmd>"]),  # Command
        ("aqua", MOD2, ["<alt>"]),  # Option
        ("unknown", MOD1, ["<alt>"]),  # falls back to the X11 meaning
    ],
)
def test_modifiers_follow_the_windowing_system(ws, state, expected) -> None:
    assert modifiers_from_state(state, ws) == expected, f"{ws} state {state:#x}"


def test_numlock_on_windows_does_not_add_alt() -> None:
    """With NumLock on, Ctrl+Shift+X used to be saved as Ctrl+Shift+Alt+X."""
    assert "<alt>" not in modifiers_from_state(CTRL | SHIFT | MOD1, "win32"), "NumLock is not Alt"


@pytest.mark.parametrize(
    ("ws", "keysym", "state", "pressed", "expected"),
    [
        ("x11", "Control_L", 0, True, ["<ctrl>"]),  # used to show nothing
        ("x11", "Shift_L", CTRL, True, ["<ctrl>", "<shift>"]),
        ("x11", "Control_R", SHIFT, True, ["<ctrl>", "<shift>"]),
        ("x11", "Shift_L", CTRL | SHIFT, False, ["<ctrl>"]),
        ("x11", "Control_L", CTRL, False, []),
        ("x11", "Meta_L", SHIFT, True, ["<shift>", "<alt>"]),  # Shift+Alt on X11
        ("x11", "Super_L", 0, True, ["<cmd>"]),
        ("aqua", "Meta_L", 0, True, ["<cmd>"]),  # Command
        ("win32", "Super_L", 0, True, []),  # never part of a combo recorded on Windows
    ],
)
def test_held_modifiers_include_the_key_of_the_event(ws, keysym, state, pressed, expected) -> None:
    """Tk's event.state is the state before the event."""
    held = held_modifiers(keysym, state, ws, pressed=pressed)

    assert held == expected, f"{ws}: {keysym} {'pressed' if pressed else 'released'}"


ALTGR, GROUP2 = 0x80, 0x2000


def _event(keysym: str, keysym_num: int = 0, char: str = "", state: int = 0, keycode: int = 0):
    return SimpleNamespace(
        keysym=keysym, keysym_num=keysym_num, char=char, state=state, keycode=keycode
    )


def _no_windows_lookup(vk: int) -> str:
    raise AssertionError(f"the Windows lookup must not run here (vk {vk:#x})")


@pytest.mark.parametrize(
    ("event", "expected"),
    [
        (_event("exclam", 0x21, "!", SHIFT), "!"),  # the reported bug: Shift+1, US
        (_event("exclam", 0x21, "!", CTRL | SHIFT), "!"),
        (_event("at", 0x40, "\x00", CTRL | SHIFT), "@"),  # Ctrl turns char into NUL
        (_event("asciicircum", 0x5E, "\x1e", CTRL | SHIFT), "^"),
        (_event("plus", 0x2B, "+", SHIFT), "+"),  # Swiss Shift+1
        (_event("ampersand", 0x26, "&"), "&"),  # AZERTY, no modifier
        (_event("minus", 0x2D, "-"), "-"),
        (_event("eacute", 0xE9, "é"), "é"),
        (_event("eacute", 0xE9, "", CTRL), "é"),  # Ctrl empties char for non-ASCII
        (_event("Odiaeresis", 0xD6, "", CTRL | SHIFT), "ö"),
        (_event("section", 0xA7, "§", SHIFT), "§"),
        (_event("dead_circumflex", 0xFE52, "^"), "^"),
        (_event("Cyrillic_zhe", 0x6D6, "ж"), "ж"),
        (_event("!", 0x21, "!", SHIFT), "!"),  # Tk 9 names the keysym after the char
    ],
)
def test_key_token_on_x11_is_the_character_typed(event, expected) -> None:
    token = key_token(event, "x11", unmodified_char=_no_windows_lookup)

    assert token == expected, f"{event.keysym} must be captured as pynput reports it"


@pytest.mark.parametrize(
    ("event", "expected"),
    [
        (_event("e", 0x65, "e"), "e"),
        (_event("E", 0x45, "\x05", CTRL | SHIFT), "e"),  # default <ctrl>+<shift>+e
        (_event("X", 0x58, "\x18", CTRL | SHIFT), "x"),  # default emergency stop
        (_event("1", 0x31, "1"), "1"),
        (_event("F9", 0xFFC6), "<f9>"),
        (_event("space", 0x20, " "), "<space>"),
        (_event("Return", 0xFF0D, "\r"), "<enter>"),
    ],
)
def test_key_token_keeps_the_tokens_captured_before(event, expected) -> None:
    token = key_token(event, "x11", unmodified_char=_no_windows_lookup)

    assert token == expected, f"{event.keysym} was already supported: its token must not change"


@pytest.mark.parametrize(
    "event",
    [
        _event("EuroSign", 0x20AC, "€", ALTGR),  # pynput reads e, not €
        _event("at", 0x40, "@", ALTGR),
        _event("@", 0x40, "@", ALTGR),  # Tk 9 name, same key
        _event("Cyrillic_ha", 0x6C8, "х", GROUP2),  # pynput reads the first group: [
        _event("exclam", 0x21, "!", GROUP2 | SHIFT),
        _event("Cyrillic_ef", 0x6C6, "", CTRL),  # no character to write
        _event("U20AC", 0x10020AC, ""),  # pynput's table lacks it: it reports a vk only
        _event("Iabovedot", 0x2A9, "İ", SHIFT),  # lower case is two characters
        _event("KP_1", 0xFFB1, "1"),  # pynput's keypad keys differ per backend
        _event("KP_Decimal", 0xFFAE, "."),
        _event("Shift_L", 0xFFE1),
        _event("nobreakspace", 0xA0, "\xa0"),
        _event("", 0, ""),
        _event("huge", 0x7FFFFFFF, ""),
    ],
)
def test_key_token_rejects_keys_pynput_would_see_differently(event) -> None:
    token = key_token(event, "x11", unmodified_char=_no_windows_lookup)

    assert token is None, f"{event.keysym} state {event.state:#x} must not be captured"


def test_key_token_in_a_second_x11_group_keeps_single_character_keysyms() -> None:
    """With Ctrl, Tk falls back to the first group, as pynput does: unchanged."""
    event = _event("a", 0x61, "\x01", CTRL | GROUP2)

    assert key_token(event, "x11") == "a", "Ctrl+letter in a second group was captured before"


@pytest.mark.parametrize(
    ("event", "expected"),
    [
        (_event("exclam", 0x21, "!", SHIFT), "!"),
        (_event("U20AC", 0x10020AC, "€"), "€"),
        (_event("E", 0x45, "\x05", CTRL | SHIFT), "e"),
        (_event("1", 0x31, "1", CTRL), "1"),
    ],
)
def test_key_token_on_macos_is_the_character_typed(event, expected) -> None:
    """pynput's darwin canonical() keeps the character typed with Shift."""
    token = key_token(event, "aqua", unmodified_char=_no_windows_lookup)

    assert token == expected, f"macOS: {event.keysym} must be captured as {expected!r}"


@pytest.mark.parametrize(
    "event",
    [
        _event("at", 0x40, "\x00", CTRL | SHIFT),
        _event("exclam", 0x21, "!", CTRL | SHIFT),
    ],
)
def test_key_token_on_macos_with_ctrl_keeps_the_former_rule(event) -> None:
    """Under Ctrl pynput may report a fixed US character: symbols stay refused."""
    token = key_token(event, "aqua", unmodified_char=_no_windows_lookup)

    assert token is None, f"macOS: Ctrl with {event.keysym} was refused before and still is"


US_VK = {0x31: "1", 0x32: "2", 0x45: "e"}
AZERTY_VK = {0x31: "&", 0x32: "é"}


@pytest.mark.parametrize(
    ("event", "layout", "expected"),
    [
        (_event("exclam", 0x21, "!", SHIFT, keycode=0x31), US_VK, "1"),
        (_event("at", 0x40, "@", CTRL | SHIFT, keycode=0x32), US_VK, "2"),
        (_event("E", 0x45, "E", SHIFT, keycode=0x45), US_VK, "e"),
        (_event("1", 0x31, "1", SHIFT, keycode=0x31), AZERTY_VK, "&"),
        (_event("eacute", 0xE9, "é", keycode=0x32), AZERTY_VK, "é"),
    ],
)
def test_key_token_on_windows_is_the_unmodified_character(event, layout, expected) -> None:
    """pynput's Windows canonical() folds a key press to what the key types alone."""
    token = key_token(event, "win32", unmodified_char=lambda vk: layout.get(vk, ""))

    assert token == expected, f"Windows: {event.keysym} must be captured as {expected!r}"


@pytest.mark.parametrize(
    "event",
    [
        _event("exclam", 0x21, "!", SHIFT, keycode=0),  # WM_CHAR without a key code
        _event("Scroll_Lock", 0xFF14, keycode=0x91),  # no character, not in the map
    ],
)
def test_key_token_on_windows_rejects_keys_without_a_character(event) -> None:
    token = key_token(event, "win32", unmodified_char=lambda vk: "")

    assert token is None, f"Windows: {event.keysym} has no character to write"


def test_key_token_on_windows_maps_named_keys_without_the_lookup() -> None:
    event = _event("F9", 0xFFC6, keycode=0x78)

    assert key_token(event, "win32", unmodified_char=_no_windows_lookup) == "<f9>", (
        "function keys keep their pynput name"
    )


@pytest.mark.skipif(sys.platform != "win32", reason="real user32 call, Windows only")
def test_unmodified_char_win32_reads_the_current_layout() -> None:
    """The CI runners use the US layout; letters come back in lower case."""
    vk_a, vk_1, vk_f1 = 0x41, 0x31, 0x70

    assert _unmodified_char_win32(vk_a) == "a", "VK_A types a"
    assert _unmodified_char_win32(vk_1) == "1", "VK_1 types 1 (US layout)"
    assert _unmodified_char_win32(vk_f1) == "", "F1 types no character"


@pytest.mark.skipif(sys.platform == "win32", reason="the stub is for other systems")
def test_unmodified_char_win32_is_empty_elsewhere() -> None:
    assert _unmodified_char_win32(0x41) == "", "no Windows layout to read here"
