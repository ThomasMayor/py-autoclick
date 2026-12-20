"""Positions tab: list of (x, y) cycled by auto mode."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from pyautoclick.persistence.settings import Position
from pyautoclick.ui.colors import MUTED_GRAY
from pyautoclick.ui.constants import (
    BUTTON_GAP,
    POSITION_CAPTURE_DELAY_MS,
    POSITIONS_LISTBOX_HEIGHT,
    ROW_PADY,
    SECTION_PADY,
)
from pyautoclick.ui.tabs.base import BaseTab
from pyautoclick.ui.theme import keep_foreground, theme_listbox
from pyautoclick.ui.widgets.tooltip import Tooltip


class PositionsTab(BaseTab):
    title_key = "tab_positions"

    def build(self) -> None:
        # Listbox column expands; scrollbar column stays compact
        self.columnconfigure(self.col(0), weight=1)
        self.rowconfigure(1, weight=1)
        t = self.t
        SL = self.sticky_label

        intro = ttk.Label(self, text=t("positions_intro"), anchor=self.anchor_label)
        keep_foreground(intro, MUTED_GRAY)
        intro.grid(
            row=0,
            column=0,
            columnspan=2,
            sticky=SL,
            pady=(0, ROW_PADY),
        )

        self.pos_listbox = tk.Listbox(
            self,
            height=POSITIONS_LISTBOX_HEIGHT,
            activestyle="dotbox",
            borderwidth=0,
            highlightthickness=1,
            relief="flat",
            exportselection=False,
            justify=self.justify,
        )
        theme_listbox(self.pos_listbox, self.ctx.get_theme())
        # On the tab: a plain Tk widget that was never shown gets no virtual event.
        self.bind(
            "<<ThemeChanged>>",
            lambda _e: theme_listbox(self.pos_listbox, self.ctx.get_theme()),
            add="+",
        )
        self.pos_listbox.grid(row=1, column=self.col(0), sticky="nsew")
        sb = ttk.Scrollbar(self, orient="vertical", command=self.pos_listbox.yview)
        sb.grid(row=1, column=self.col(1), sticky="ns")
        self.pos_listbox.config(yscrollcommand=sb.set)
        self._refresh()

        btns = ttk.Frame(self)
        btns.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(SECTION_PADY, 0))
        # In RTL, we still pack from the same anchor side so the visual order
        # of buttons mirrors (Add(3s) | Remove | Clear). There is no immediate
        # "Add": clicking it would always record the button's own position.
        side = self.side("left")
        gap = (0, BUTTON_GAP) if self.is_rtl else (BUTTON_GAP, 0)
        add = ttk.Button(btns, text=t("btn_add_delayed"), command=self._add_delayed)
        add.pack(side=side)
        Tooltip(add, t("btn_add_delayed_tip"), justify=self.justify)
        ttk.Button(btns, text=t("btn_remove"), command=self._remove).pack(side=side, padx=gap)
        ttk.Button(btns, text=t("btn_clear"), command=self._clear).pack(side=side, padx=gap)

    def _refresh(self) -> None:
        self.pos_listbox.delete(0, tk.END)
        for i, (x, y) in enumerate(self.clicker.positions, 1):
            self.pos_listbox.insert(tk.END, f"{i:3d}.  x={x}, y={y}")

    def _set_positions(self, positions: list[Position]) -> None:
        self.settings.auto_positions = positions
        # Stop first: once the list is empty the engine clicks where the pointer
        # is, on the button just clicked, and the save takes a while.
        self.ctx.targets_changed()
        self.clicker.set_positions(positions)
        self.commit()
        self._refresh()

    def _capture_position(self) -> None:
        try:
            x, y = self.clicker.controller.position
            pos = (int(x), int(y))
        except (TypeError, ValueError):
            return
        self._set_positions([*self.clicker.positions, pos])

    def _add_delayed(self) -> None:
        self.ctx.set_status(self.t("status_capture"))
        self.after(POSITION_CAPTURE_DELAY_MS, self._capture_position)

    def _remove(self) -> None:
        sel = self.pos_listbox.curselection()
        if not sel:
            return
        positions = self.clicker.positions
        del positions[sel[0]]
        self._set_positions(positions)

    def _clear(self) -> None:
        self._set_positions([])
