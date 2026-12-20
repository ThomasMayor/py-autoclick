"""Read-only entry + Capture / Clear buttons for a single hotkey combo."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from tkinter import ttk

from pyautoclick.ui.constants import HOTKEY_CLEAR_GLYPH
from pyautoclick.ui.widgets.capture_dialog import capture_hotkey_dialog


class HotkeyEntry(ttk.Frame):
    """``set_capturing(True/False)`` surrounds each recording, so that the app
    can silence its shortcuts: the combo pressed may be an active one."""

    def __init__(
        self,
        parent,
        value: str,
        on_change,
        *,
        t_func,
        set_capturing: Callable[[bool], None],
        rtl: bool = False,
    ):
        super().__init__(parent)
        self.var = tk.StringVar(value=value or "")
        self.on_change = on_change
        self.t = t_func
        self.set_capturing = set_capturing

        side, gap = ("right", (0, 4)) if rtl else ("left", (4, 0))
        self.entry = ttk.Entry(
            self, textvariable=self.var, state="readonly", justify="right" if rtl else "left"
        )
        self.entry.pack(side=side, fill="x", expand=True)
        ttk.Button(self, text=t_func("btn_capture"), command=self._capture).pack(
            side=side, padx=gap
        )
        ttk.Button(self, text=HOTKEY_CLEAR_GLYPH, command=self._clear).pack(side=side, padx=gap)

    def _capture(self):
        if self.tk.call("grab", "current", self):
            return  # a dialog is already open: Space pressed twice on the button
        self.set_capturing(True)
        try:
            capture_hotkey_dialog(
                self.winfo_toplevel(),
                self._on_captured,
                title=self.t("capture_title"),
                prompt=self.t("capture_prompt"),
                in_progress_tpl=self.t("capture_inprogress"),
                unknown_tpl=self.t("capture_unknown"),
            )
        except tk.TclError:
            self.set_capturing(False)
            raise

    def _on_captured(self, combo):
        try:
            if combo is not None:
                self.var.set(combo)
                self.on_change(combo)
        finally:
            self.set_capturing(False)

    def _clear(self):
        self.var.set("")
        self.on_change("")
