"""Read-only entry + Capture / Clear buttons for a single hotkey combo."""

from __future__ import annotations

import time
import tkinter as tk
from collections.abc import Callable
from tkinter import ttk

from pyautoclick.ui.constants import (
    CAPTURE_BACKLOG_WINDOW_MS,
    HOTKEY_CLEAR_GLYPH,
    HOTKEY_ENTRY_GAP,
)
from pyautoclick.ui.widgets.capture_dialog import capture_hotkey_dialog


class HotkeyEntry(ttk.Frame):
    """``set_capturing(True/False)`` surrounds each recording, so that the app
    can silence its shortcuts: the combo pressed may be an active one.

    ``on_change(combo)`` returns whether the combo is accepted; the field keeps
    its former value otherwise. An empty combo clears the shortcut.
    ``on_unavailable()`` tells that the recording could not take place.
    """

    def __init__(
        self,
        parent,
        value: str,
        on_change: Callable[[str], bool],
        *,
        t_func,
        set_capturing: Callable[[bool], None],
        on_unavailable: Callable[[], None] | None = None,
        rtl: bool = False,
    ):
        super().__init__(parent)
        self.var = tk.StringVar(value=value or "")
        self.on_change = on_change
        self.on_unavailable = on_unavailable
        self.t = t_func
        self.set_capturing = set_capturing
        # Keycode of the key held down on the Capture button: Space opens the
        # dialog on its press, and the dialog must not record that same key.
        self._key_down: int | None = None
        self._key_down_at: int | None = None  # event time of that press, in ms
        # Event time at which a dialog gave up. While Tk waits a second for the
        # grab, a held Space repeats: each queued press would wait again.
        self._gave_up_at: int | None = None
        self._recording = False
        self._to_dialog: Callable[[tk.Event], None] | None = None

        side, gap = ("right", (0, HOTKEY_ENTRY_GAP)) if rtl else ("left", (HOTKEY_ENTRY_GAP, 0))
        self.entry = ttk.Entry(
            self, textvariable=self.var, state="readonly", justify="right" if rtl else "left"
        )
        self.entry.pack(side=side, fill="x", expand=True)
        self.capture_button = ttk.Button(self, text=t_func("btn_capture"), command=self._capture)
        self.capture_button.pack(side=side, padx=gap)
        self.capture_button.bind("<KeyPress>", self._on_button_key_press, add="+")
        self.capture_button.bind("<KeyRelease>", self._on_button_key_release, add="+")
        self.capture_button.bind("<FocusOut>", self._on_button_focus_out, add="+")
        ttk.Button(self, text=HOTKEY_CLEAR_GLYPH, command=self._clear).pack(side=side, padx=gap)

    def _on_button_key_press(self, event: tk.Event) -> str | None:
        if self._to_dialog is not None:
            # Sent before the dialog had the focus (the key repeats while Tk
            # waits for the grab): the dialog's to know, not a new request.
            self._to_dialog(event)
            return "break"
        # Time 0 is "unknown": what a program that sends keys may put there.
        pressed_at = event.time if isinstance(event.time, int) and event.time > 0 else None
        if self._pressed_before_the_give_up(pressed_at):
            return "break"
        self._key_down = event.keycode
        self._key_down_at = pressed_at
        return None

    def _on_button_key_release(self, event: tk.Event) -> None:
        if event.keycode == self._key_down:
            self._key_down = None
            self._key_down_at = None
        if self._to_dialog is not None:
            self._to_dialog(event)

    def _on_button_focus_out(self, _event: tk.Event) -> None:
        self._key_down = None
        self._key_down_at = None

    def _pressed_before_the_give_up(self, pressed_at: int | None) -> bool:
        if pressed_at is None or self._gave_up_at is None:
            return False
        return 0 <= self._gave_up_at - pressed_at <= CAPTURE_BACKLOG_WINDOW_MS

    def _capture(self):
        window = self.winfo_toplevel()
        if any(isinstance(child, tk.Toplevel) for child in window.winfo_children()):
            return  # a capture dialog is already open: Space pressed twice on the button
        pressed_at = self._key_down_at
        started = time.monotonic()

        def unavailable() -> None:
            if pressed_at is not None:
                waited_ms = round((time.monotonic() - started) * 1000)
                self._gave_up_at = pressed_at + waited_ms
            if self.on_unavailable is not None:
                self.on_unavailable()

        self.set_capturing(True)
        self._recording = True
        try:
            to_dialog = capture_hotkey_dialog(
                self.winfo_toplevel(),
                self._on_captured,
                title=self.t("capture_title"),
                prompt=self.t("capture_prompt"),
                in_progress_tpl=self.t("capture_inprogress"),
                unknown_tpl=self.t("capture_unknown"),
                opened_by_keycode=self._key_down,
                on_unavailable=unavailable,
            )
        except tk.TclError:
            self._recording = False
            self.set_capturing(False)
            raise
        if self._recording:  # not when the dialog gave up while it was built
            self._to_dialog = to_dialog

    def _on_captured(self, combo):
        self._recording = False
        self._to_dialog = None
        try:
            if combo is not None and self.on_change(combo):
                self.var.set(combo)
        finally:
            self.set_capturing(False)

    def _clear(self):
        if self.on_change(""):
            self.var.set("")
