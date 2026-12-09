"""Modal dialog that captures a keyboard combination from the user.

Strings are injected by the caller (i18n stays out of UI widgets).

The captured combo is matched later by ``core.hotkeys.HotkeyManager`` against
pynput's ``Listener.canonical()`` keys, so a character key is written the way
pynput reports it on this platform (see ``key_token``).
"""

from __future__ import annotations

import sys
import tkinter as tk
from collections.abc import Callable
from tkinter import ttk
from typing import Protocol

from pyautoclick.ui.constants import CAPTURE_DIALOG_GEOMETRY, CAPTURE_DIALOG_PADDING

# Mapping tk keysym -> pynput token
_KEYSYM_MAP = {
    "space": "<space>",
    "Return": "<enter>",
    "Escape": "<esc>",
    "Tab": "<tab>",
    "BackSpace": "<backspace>",
    "Delete": "<delete>",
    "Insert": "<insert>",
    "Home": "<home>",
    "End": "<end>",
    "Prior": "<page_up>",
    "Next": "<page_down>",
    "Left": "<left>",
    "Right": "<right>",
    "Up": "<up>",
    "Down": "<down>",
    "Caps_Lock": "<caps_lock>",
    "Num_Lock": "<num_lock>",
    "Print": "<print_screen>",
    "Pause": "<pause>",
}
for _i in range(1, 25):
    _KEYSYM_MAP[f"F{_i}"] = f"<f{_i}>"

_MODIFIER_KEYSYMS = {
    "Control_L",
    "Control_R",
    "Shift_L",
    "Shift_R",
    "Alt_L",
    "Alt_R",
    "Super_L",
    "Super_R",
    "Meta_L",
    "Meta_R",
}


# Tk reports modifiers as event.state bits whose meaning depends on the
# windowing system: Mod1 (0x8) is Alt on X11, NumLock on Windows and Command on
# macOS. Unlisted bits (NumLock, ScrollLock, CapsLock) are ignored.
_MODIFIER_BITS: dict[str, tuple[tuple[int, str], ...]] = {
    "x11": ((0x4, "<ctrl>"), (0x1, "<shift>"), (0x8, "<alt>"), (0x40, "<cmd>")),
    "win32": ((0x4, "<ctrl>"), (0x1, "<shift>"), (0x20000, "<alt>")),
    "aqua": ((0x4, "<ctrl>"), (0x1, "<shift>"), (0x10, "<alt>"), (0x8, "<cmd>")),
}


def modifiers_from_state(state: int, windowing_system: str) -> list[str]:
    """pynput modifier tokens held according to a Tk ``event.state``."""
    bits = _MODIFIER_BITS.get(windowing_system, _MODIFIER_BITS["x11"])
    return [token for mask, token in bits if state & mask]


class KeyEvent(Protocol):
    """The fields of a Tk ``<Key>`` event that ``key_token`` reads."""

    keysym: str
    keysym_num: int
    char: str
    keycode: int
    state: int


# pynput's xorg backend sees another key than Tk shows under AltGr (Mod5: it
# reads another keysym column), in a second layout group (it reads the first)
# and for Unicode keysyms missing from its table.
_X11_ALTGR = 0x80
_X11_GROUP = 0x6000
# Under Ctrl, pynput's darwin backend may fall back to a fixed US table.
_AQUA_CTRL = 0x4

_UNICODE_KEYSYM_OFFSET = 0x1000000
_LAST_CODE_POINT = 0x10FFFF


def _single_printable(text: str) -> str | None:
    return text if len(text) == 1 and text.isprintable() and not text.isspace() else None


def _typed_char(keysym_num: int, char: str) -> str | None:
    """The character a key types: from the keysym, because Ctrl turns
    ``event.char`` into a control code or an empty string."""
    if 0x20 <= keysym_num <= 0xFF:
        return _single_printable(chr(keysym_num))
    if _UNICODE_KEYSYM_OFFSET < keysym_num <= _UNICODE_KEYSYM_OFFSET + _LAST_CODE_POINT:
        return _single_printable(chr(keysym_num - _UNICODE_KEYSYM_OFFSET))
    return _single_printable(char)


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _MAPVK_VK_TO_VSC = 0
    _TOUNICODE_KEEP_KEYBOARD_STATE = 0x4

    def _unmodified_char_win32(vk: int) -> str:
        """The character a key types without any modifier on the current
        layout: what pynput's Windows ``canonical()`` folds every key press to.
        Same ``ToUnicodeEx`` lookup as pynput's ``KeyTranslator.char_from_scan``."""
        # A private WinDLL: pynput sets other argtypes on windll.user32's functions.
        user32 = ctypes.WinDLL("user32")
        user32.GetKeyboardLayout.argtypes = (wintypes.DWORD,)
        user32.GetKeyboardLayout.restype = wintypes.HKL
        user32.MapVirtualKeyExW.argtypes = (wintypes.UINT, wintypes.UINT, wintypes.HKL)
        user32.MapVirtualKeyExW.restype = wintypes.UINT
        user32.ToUnicodeEx.argtypes = (
            wintypes.UINT,
            wintypes.UINT,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_int,
            wintypes.UINT,
            wintypes.HKL,
        )
        user32.ToUnicodeEx.restype = ctypes.c_int

        layout = user32.GetKeyboardLayout(0)
        scan = user32.MapVirtualKeyExW(vk, _MAPVK_VK_TO_VSC, layout)
        no_modifier = (ctypes.c_ubyte * 256)()
        out = (ctypes.c_wchar * 5)()
        count = user32.ToUnicodeEx(
            vk,
            scan,
            ctypes.byref(no_modifier),
            ctypes.byref(out),
            len(out),
            _TOUNICODE_KEEP_KEYBOARD_STATE,
            layout,
        )
        return out[0] if count else ""

else:

    def _unmodified_char_win32(vk: int) -> str:
        """Only meaningful on Windows."""
        return ""


def key_token(
    event: KeyEvent,
    windowing_system: str,
    *,
    unmodified_char: Callable[[int], str] = _unmodified_char_win32,
) -> str | None:
    """pynput token of the key in a Tk ``<Key>`` event, or ``None`` if the
    hotkey listener would not see that key as Tk shows it.

    A character key is written as pynput's ``Listener.canonical()`` reports
    it, in lower case, and that is platform-dependent: on Windows it is the
    character the key types without any modifier (Shift+1 on a US layout gives
    ``1``), on X11 and macOS the character typed with the modifiers (``!``).
    ``unmodified_char`` maps a Windows virtual-key code (Tk's ``keycode``
    there) to that character.

    Where pynput may see another character than Tk shows (X11 AltGr or second
    layout group, macOS with Ctrl), the key is refused or follows the former
    rule: a keysym of one character only.
    """
    keysym = event.keysym
    if keysym in _KEYSYM_MAP:
        return _KEYSYM_MAP[keysym]
    if keysym.startswith("KP_"):
        return None
    x11 = windowing_system == "x11"
    if windowing_system == "win32":
        char = unmodified_char(event.keycode) if event.keycode else ""
    elif x11 and (event.state & _X11_ALTGR or event.keysym_num > _UNICODE_KEYSYM_OFFSET):
        return None
    elif (x11 and event.state & _X11_GROUP) or (
        windowing_system == "aqua" and event.state & _AQUA_CTRL
    ):
        char = keysym
    else:
        char = _typed_char(event.keysym_num, event.char) or ""
    printable = _single_printable(char)
    token = printable.lower() if printable else ""
    return token if len(token) == 1 else None


def capture_hotkey_dialog(
    parent, on_done, *, title: str, prompt: str, in_progress_tpl: str, unknown_tpl: str
) -> None:
    """Open a modal dialog. Calls ``on_done(combo_str | None)`` when finished."""
    win = tk.Toplevel(parent)
    win.title(title)
    win.geometry(CAPTURE_DIALOG_GEOMETRY)
    win.resizable(False, False)
    win.transient(parent)
    win.grab_set()

    label = ttk.Label(win, text=prompt, anchor="center", font=("", 10), justify="center")
    label.pack(
        fill="both", expand=True, padx=CAPTURE_DIALOG_PADDING[0], pady=CAPTURE_DIALOG_PADDING[1]
    )

    state = {"done": False}
    windowing_system = str(win.tk.call("tk", "windowingsystem"))

    def finish(combo):
        if state["done"]:
            return
        state["done"] = True
        win.destroy()
        on_done(combo)

    def on_key(event):
        keysym = event.keysym
        if keysym == "Escape":
            finish(None)
            return
        mods = modifiers_from_state(event.state, windowing_system)
        if keysym in _MODIFIER_KEYSYMS:
            label.config(text=in_progress_tpl.format(x="+".join(mods)))
            return
        token = key_token(event, windowing_system)
        if token is None:
            label.config(text=unknown_tpl.format(x=keysym))
            return
        finish("+".join([*mods, token]))

    win.bind("<Key>", on_key)
    win.protocol("WM_DELETE_WINDOW", lambda: finish(None))
    win.focus_force()
