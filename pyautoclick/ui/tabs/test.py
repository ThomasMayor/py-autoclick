"""Test tab: live mouse event display."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from pyautoclick.ui.colors import MUTED_GRAY
from pyautoclick.ui.constants import (
    NO_VALUE,
    TEST_BOX_PADDING,
    TEST_INTRO_PADY,
    TEST_ROW_PADY,
    TEST_VALUE_FONT,
    TEST_VALUE_PADX,
)
from pyautoclick.ui.tabs.base import BaseTab
from pyautoclick.ui.theme import keep_foreground


class TestTab(BaseTab):
    title_key = "tab_test"

    def build(self) -> None:
        t = self.t
        SL = self.sticky_label
        L, C = self.col(0), self.col(1)

        intro = ttk.Label(
            self,
            text=t("test_intro"),
            anchor=self.anchor_label,
            justify=self.justify,
        )
        keep_foreground(intro, MUTED_GRAY)
        intro.pack(
            anchor=self.anchor_label,
            pady=(0, TEST_INTRO_PADY),
        )

        # Title and rows start on the side where reading starts.
        corner = "ne" if self.is_rtl else "nw"
        box = ttk.LabelFrame(
            self, text=t("test_box_title"), padding=TEST_BOX_PADDING, labelanchor=corner
        )
        box.pack(fill="x")
        box.grid_anchor(corner)

        self.button_var = tk.StringVar(value=NO_VALUE)
        self.state_var = tk.StringVar(value=NO_VALUE)
        self.pos_var = tk.StringVar(value=NO_VALUE)
        self.cursor_var = tk.StringVar(value=NO_VALUE)

        def labeled(parent, r, label_key, var):
            ttk.Label(parent, text=t(label_key), anchor=self.anchor_label).grid(
                row=r,
                column=L,
                sticky=SL,
                pady=TEST_ROW_PADY,
            )
            ttk.Label(parent, textvariable=var, font=TEST_VALUE_FONT).grid(
                row=r,
                column=C,
                sticky=SL,
                padx=TEST_VALUE_PADX,
            )

        labeled(box, 0, "label_button", self.button_var)
        labeled(box, 1, "label_state", self.state_var)
        labeled(box, 2, "label_clickpos", self.pos_var)
        labeled(box, 3, "label_curpos", self.cursor_var)

    # Called by App._on_button_seen (already marshaled to UI thread)
    def update_event(self, x: int, y: int, button, pressed: bool) -> None:
        try:
            self.button_var.set(str(button))
            self.state_var.set(self.t("state_pressed") if pressed else self.t("state_released"))
            self.pos_var.set(f"({x}, {y})")
        except (tk.TclError, AttributeError):
            pass

    # Called by App._tick
    def update_cursor(self, x: int, y: int) -> None:
        try:
            self.cursor_var.set(f"({x}, {y})")
        except (tk.TclError, AttributeError):
            pass
