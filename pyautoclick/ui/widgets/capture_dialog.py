"""Modal dialog that captures a keyboard combination from the user.

Strings are injected by the caller (i18n stays out of UI widgets).

The captured combo is matched later by ``core.hotkeys.HotkeyManager`` against
pynput's ``Listener.canonical()`` keys, so a character key is written the way
pynput reports it on this platform (see ``key_token``).
"""

from __future__ import annotations

import logging
import sys
import tkinter as tk
from collections.abc import Callable
from tkinter import ttk
from typing import Protocol

from pyautoclick.core.hotkeys import parse_combo
from pyautoclick.ui.constants import (
    CAPTURE_DIALOG_FONT,
    CAPTURE_DIALOG_GEOMETRY,
    CAPTURE_DIALOG_PADDING,
    CAPTURE_GRAB_ATTEMPTS,
    CAPTURE_GRAB_RETRY_MS,
    CAPTURE_RELEASE_GRACE_MS,
    CAPTURE_RELEASE_TIMEOUT_MS,
)

logger = logging.getLogger(__name__)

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

# Tk's answer when X refuses a grab because the window is not on screen yet.
_GRAB_NOT_VIEWABLE = "not viewable"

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


def held_modifiers(keysym: str, state: int, windowing_system: str, *, pressed: bool) -> list[str]:
    """Modifier tokens held once the press or release of ``keysym`` is done.

    Tk's ``event.state`` is the state *before* the event: without the key
    itself, pressing Ctrl alone would show no modifier.
    """
    held = set(modifiers_from_state(state, windowing_system))
    token = {
        "Control": "<ctrl>",
        "Shift": "<shift>",
        "Alt": "<alt>",
        "Super": "<cmd>",
        "Meta": "<cmd>" if windowing_system == "aqua" else "<alt>",
    }.get(keysym.removesuffix("_L").removesuffix("_R"))
    if token:
        (held.add if pressed else held.discard)(token)
    bits = _MODIFIER_BITS.get(windowing_system, _MODIFIER_BITS["x11"])
    return [t for _mask, t in bits if t in held]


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
    parent: tk.Tk | tk.Toplevel,
    on_done: Callable[[str | None], None],
    *,
    title: str,
    prompt: str,
    in_progress_tpl: str,
    unknown_tpl: str,
    opened_by_keycode: int | None = None,
    on_unavailable: Callable[[], None] | None = None,
) -> Callable[[tk.Event], None]:
    """Open a modal dialog. Calls ``on_done(combo_str | None)`` once, when it closes.

    ``opened_by_keycode`` is the Tk keycode of the key whose press opened the
    dialog (Space on a focused button), if any. That key may be released, or
    repeat, before the dialog has the focus: pass the key events the opening
    widget receives meanwhile, presses and releases, to the returned handler.

    ``on_unavailable`` is called, after ``on_done(None)``, when the dialog
    closed because it could not become modal (another application holds the
    pointer).
    """
    dialog = _CaptureDialog(
        parent,
        on_done,
        title=title,
        prompt=prompt,
        in_progress_tpl=in_progress_tpl,
        unknown_tpl=unknown_tpl,
        opened_by_keycode=opened_by_keycode,
        on_unavailable=on_unavailable,
    )
    return dialog.key_event_elsewhere


class _CaptureDialog:
    """A recorded combo is reported after its key is released: applied earlier,
    the new shortcut would fire on the auto-repeat of the key still held.

    For the same reason the key that opened the dialog is not listened to
    until it is up: still held, its auto-repeat would be recorded. It counts as
    up after a release that no press follows within the grace period, or when
    it stops repeating (the release went to another window). The dialog does
    not close before: the repeat would press the button again and reopen it.
    """

    def __init__(
        self,
        parent: tk.Tk | tk.Toplevel,
        on_done: Callable[[str | None], None],
        *,
        title: str,
        prompt: str,
        in_progress_tpl: str,
        unknown_tpl: str,
        opened_by_keycode: int | None = None,
        on_unavailable: Callable[[], None] | None = None,
    ) -> None:
        self._on_done = on_done
        self._on_unavailable = on_unavailable
        self._prompt = prompt
        self._in_progress_tpl = in_progress_tpl
        self._unknown_tpl = unknown_tpl
        self._done = False
        self._recorded: str | None = None
        self._recorded_keycode = 0
        self._closing: str | None = None  # id of the pending close
        self._opening_keycode = opened_by_keycode
        self._opening_key_up: str | None = None  # id of the pending "that key is up"

        self._win = win = tk.Toplevel(parent)
        win.title(title)
        win.geometry(CAPTURE_DIALOG_GEOMETRY)
        win.resizable(False, False)
        win.transient(parent)
        self._windowing_system = str(win.tk.call("tk", "windowingsystem"))

        self._label = ttk.Label(
            win, text=prompt, anchor="center", font=CAPTURE_DIALOG_FONT, justify="center"
        )
        self._label.pack(
            fill="both",
            expand=True,
            padx=CAPTURE_DIALOG_PADDING[0],
            pady=CAPTURE_DIALOG_PADDING[1],
        )

        win.bind("<KeyPress>", self._on_press)
        win.bind("<KeyRelease>", self._on_release)
        win.bind("<Destroy>", self._on_destroy)
        win.protocol("WM_DELETE_WINDOW", lambda: self._finish(None))
        win.focus_force()
        if opened_by_keycode is not None:
            self._opening_key_up_in(CAPTURE_RELEASE_TIMEOUT_MS)
        self._grab_attempts = CAPTURE_GRAB_ATTEMPTS
        self._grab_retry: str | None = None
        self._take_grab()

    def _take_grab(self) -> None:
        self._grab_retry = None
        try:
            self._win.grab_set()
            return
        except tk.TclError as exc:
            refusal = str(exc)
        self._grab_attempts -= 1
        # Only a window not shown yet is worth another try. For a pointer that
        # another application holds, Tk has already waited a second, blocking.
        if _GRAB_NOT_VIEWABLE in refusal and self._grab_attempts > 0:
            self._grab_retry = self._win.after(CAPTURE_GRAB_RETRY_MS, self._take_grab)
            return
        logger.warning("the capture dialog could not take the grab (%s); closing it", refusal)
        self._finish(None)
        if self._on_unavailable is not None:
            self._on_unavailable()

    def _finish(self, combo: str | None) -> None:
        if self._done:
            return
        self._done = True
        for pending in (self._closing, self._opening_key_up, self._grab_retry):
            if pending is not None:
                self._win.after_cancel(pending)
        self._win.destroy()
        self._on_done(combo)

    def _close_in(self, delay_ms: int) -> None:
        if self._closing is not None:
            self._win.after_cancel(self._closing)
        self._closing = self._win.after(delay_ms, self._close)

    def _close(self) -> None:
        self._closing = None
        if self._opening_keycode is None:
            self._finish(self._recorded)

    def _opening_key_up_in(self, delay_ms: int) -> None:
        if self._opening_key_up is not None:
            self._win.after_cancel(self._opening_key_up)
        self._opening_key_up = self._win.after(delay_ms, self._listen_to_opening_key)

    def _listen_to_opening_key(self) -> None:
        self._opening_key_up = None
        self._opening_keycode = None
        if self._recorded is not None and self._closing is None:
            self._finish(self._recorded)

    def _show_held(self, event: tk.Event, *, pressed: bool) -> None:
        mods = held_modifiers(
            event.keysym, int(event.state), self._windowing_system, pressed=pressed
        )
        held = self._in_progress_tpl.format(x="+".join(mods))
        self._label.config(text=held if mods else self._prompt)

    def _on_press(self, event: tk.Event) -> None:
        if event.keysym == "Escape":
            self._finish(None)
        elif event.keycode == self._opening_keycode:
            self._opening_key_up_in(CAPTURE_RELEASE_TIMEOUT_MS)
        elif self._recorded is not None:
            self._close_in(CAPTURE_RELEASE_TIMEOUT_MS)
        elif event.keysym in _MODIFIER_KEYSYMS:
            self._show_held(event, pressed=True)
        elif (combo := self._combo(event)) is None:
            self._label.config(text=self._unknown_tpl.format(x=event.keysym))
        else:
            self._recorded = combo
            self._recorded_keycode = event.keycode
            self._label.config(text=self._recorded)
            self._close_in(CAPTURE_RELEASE_TIMEOUT_MS)

    def _combo(self, event: tk.Event) -> str | None:
        """The combo of a key press, or ``None`` if the hotkey listener of this
        system could not match it (``<f21>`` on X11, ``<insert>`` on macOS)."""
        token = key_token(event, self._windowing_system)
        if token is None:
            return None
        mods = modifiers_from_state(int(event.state), self._windowing_system)
        combo = "+".join([*mods, token])
        return combo if parse_combo(combo) is not None else None

    def _on_release(self, event: tk.Event) -> None:
        if event.keycode == self._opening_keycode:
            self._opening_key_up_in(CAPTURE_RELEASE_GRACE_MS)
        elif self._recorded is not None:
            # Not on a modifier's release: the key still held may be a shortcut too.
            if event.keycode == self._recorded_keycode:
                self._close_in(CAPTURE_RELEASE_GRACE_MS)
        elif event.keysym in _MODIFIER_KEYSYMS:
            self._show_held(event, pressed=False)

    def key_event_elsewhere(self, event: tk.Event) -> None:
        if self._done or event.keycode != self._opening_keycode:
            return
        pressed = event.type == tk.EventType.KeyPress
        self._opening_key_up_in(CAPTURE_RELEASE_TIMEOUT_MS if pressed else CAPTURE_RELEASE_GRACE_MS)

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is self._win:
            self._finish(None)
