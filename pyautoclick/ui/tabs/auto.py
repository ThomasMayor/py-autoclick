"""Auto mode tab: action + interval + press duration + jitter + limit + positions toggle."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from tkinter import ttk

from pyautoclick.core.buttons import ACTION_BUTTONS, ACTION_KEYS, effective_trigger
from pyautoclick.core.limits import SETTING_BOUNDS
from pyautoclick.ui.constants import (
    AUTO_INTERVAL_STEP_MS,
    AUTO_JITTER_STEP_MS,
    AUTO_LIMIT_STEP,
    AUTO_PRESS_STEP_MS,
    ROW_PADY,
    SECTION_PADY,
)
from pyautoclick.ui.tabs.base import BaseTab
from pyautoclick.ui.widgets.tooltip import Tooltip


class AutoTab(BaseTab):
    title_key = "tab_auto"

    def build(self) -> None:
        self.columnconfigure(self.col(1), weight=1)
        s, t = self.settings, self.t
        L, C = self.col(0), self.col(1)
        SL = self.sticky_label

        # Enable. Mirrors the engine (App._tick keeps it in sync); only read
        # it to decide anything.
        self.auto_var = tk.BooleanVar(value=self.clicker.auto_running.is_set())
        cbx = ttk.Checkbutton(
            self, text=t("auto_enable"), variable=self.auto_var, command=self._on_auto_toggle
        )
        cbx.grid(row=0, column=0, columnspan=2, sticky=SL, pady=(0, SECTION_PADY))
        Tooltip(cbx, t("auto_enable_tip"), justify=self.justify)

        # Action
        ttk.Label(self, text=t("label_action"), anchor=self.anchor_label).grid(
            row=1, column=L, sticky=SL, padx=self.label_padx, pady=ROW_PADY
        )
        self.auto_action_var = tk.StringVar(value=t(f"action_{s.auto_action}"))
        cb = ttk.Combobox(
            self, textvariable=self.auto_action_var, state="readonly", justify=self.justify
        )
        cb.configure(postcommand=lambda: cb.configure(values=self._action_labels()))
        cb.configure(values=self._action_labels())
        cb.grid(row=1, column=C, sticky="ew", pady=ROW_PADY)
        cb.bind("<<ComboboxSelected>>", self._on_auto_action_change)

        self.auto_interval_var = self._int_row(
            2,
            name="auto_interval_ms",
            label="label_interval",
            tip="interval_tip",
            step=AUTO_INTERVAL_STEP_MS,
            push=self.clicker.set_auto_interval_ms,
        )
        self.auto_press_var = self._int_row(
            3,
            name="auto_press_ms",
            label="label_press",
            tip="press_tip",
            step=AUTO_PRESS_STEP_MS,
            push=self.clicker.set_auto_press_ms,
        )
        self.auto_jitter_var = self._int_row(
            4,
            name="auto_jitter_ms",
            label="label_jitter",
            tip="auto_jitter_tip",
            step=AUTO_JITTER_STEP_MS,
            push=self.clicker.set_auto_jitter_ms,
        )
        self.auto_limit_var = self._int_row(
            5,
            name="auto_click_limit",
            label="label_limit",
            tip="limit_tip",
            step=AUTO_LIMIT_STEP,
            push=self.clicker.set_auto_click_limit,
        )

        # Cycle through positions
        self.use_positions_var = tk.BooleanVar(value=s.auto_use_positions)
        cbp = ttk.Checkbutton(
            self,
            text=t("use_positions"),
            variable=self.use_positions_var,
            command=self._on_use_positions_change,
        )
        cbp.grid(row=6, column=0, columnspan=2, sticky=SL, pady=(SECTION_PADY, 0))
        Tooltip(cbp, t("use_positions_tip"), justify=self.justify)

    def _int_row(
        self, row: int, *, name: str, label: str, tip: str, step: int, push: Callable[[int], None]
    ) -> tk.IntVar:
        """Label + spinbox bound to the integer setting ``name``."""
        bounds = SETTING_BOUNDS[name]
        ttk.Label(self, text=self.t(label), anchor=self.anchor_label).grid(
            row=row,
            column=self.col(0),
            sticky=self.sticky_label,
            padx=self.label_padx,
            pady=ROW_PADY,
        )
        var = tk.IntVar(value=getattr(self.settings, name))
        spin = ttk.Spinbox(
            self,
            from_=bounds.lo,
            to=bounds.hi,
            increment=step,
            textvariable=var,
            justify=self.justify,
        )
        spin.grid(row=row, column=self.col(1), sticky="ew", pady=ROW_PADY)
        self.bind_int_field(spin, var, name, push)
        Tooltip(spin, self.t(tip), justify=self.justify)
        return var

    def _action_labels(self) -> list[str]:
        """Auto actions except the hold trigger (see ``buttons.trigger_choices``)."""
        s = self.settings
        trigger = effective_trigger(s.trigger, s.action, s.auto_action)
        return [self.t(f"action_{k}") for k in ACTION_KEYS if k != trigger]

    # -------- Callbacks --------

    def _on_auto_toggle(self):
        self.ctx.request_auto(self.auto_var.get())

    def _on_auto_action_change(self, _e):
        for k in ACTION_KEYS:
            if self.t(f"action_{k}") == self.auto_action_var.get():
                self.settings.auto_action = k
                self.clicker.set_auto_btn(ACTION_BUTTONS[k])
                self.commit()
                return

    def _on_use_positions_change(self):
        v = self.use_positions_var.get()
        self.settings.auto_use_positions = v
        # Stop first: without positions the engine clicks where the pointer is,
        # on this checkbox, and the save takes a while.
        self.ctx.targets_changed()
        self.clicker.set_use_positions(v)
        self.commit()
