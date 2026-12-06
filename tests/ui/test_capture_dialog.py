"""Modifier decoding of the hotkey capture dialog (pure function, no display).

Tk's event.state bits mean different keys per windowing system; the table
follows Tk's sources (tkWinX.c: Alt = 0x20000, NumLock = Mod1; macOS:
Command = Mod1, Option = Mod2). Only X11 has been checked on a real machine.
"""

from __future__ import annotations

import pytest

from pyautoclick.ui.widgets.capture_dialog import modifiers_from_state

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
