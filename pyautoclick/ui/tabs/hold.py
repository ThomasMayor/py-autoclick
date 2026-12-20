"""Hold mode tab: trigger button + action + cps + jitter."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from pyautoclick.core import limits
from pyautoclick.core.buttons import (
    ACTION_BUTTONS,
    ACTION_KEYS,
    TRIGGER_BUTTONS,
    effective_trigger,
    trigger_choices,
)
from pyautoclick.ui.constants import (
    CPS_SLIDER_MAX,
    CPS_SPINBOX_WIDTH,
    HOLD_JITTER_STEP_MS,
    ROW_PADY,
    SECTION_PADY,
)
from pyautoclick.ui.tabs.base import BaseTab
from pyautoclick.ui.widgets.tooltip import Tooltip


class HoldTab(BaseTab):
    title_key = "tab_hold"

    def build(self) -> None:
        # Control column expands; label column stays compact
        self.columnconfigure(self.col(1), weight=1)
        s, t = self.settings, self.t
        L, C = self.col(0), self.col(1)
        SL = self.sticky_label

        # Enable
        self.hold_enabled_var = tk.BooleanVar(value=s.hold_enabled)
        cbe = ttk.Checkbutton(
            self,
            text=t("hold_enable"),
            variable=self.hold_enabled_var,
            command=self._on_hold_toggle,
        )
        cbe.grid(row=0, column=0, columnspan=2, sticky=SL, pady=(0, SECTION_PADY))
        Tooltip(cbe, t("hold_enable_tip"))

        # Trigger: only the buttons this pynput backend can report
        ttk.Label(self, text=t("label_trigger"), anchor=self.anchor_label).grid(
            row=1, column=L, sticky=SL, padx=self.label_padx, pady=ROW_PADY
        )
        self.trigger_var = tk.StringVar(
            value=t(f"trigger_{effective_trigger(s.trigger, s.action, s.auto_action)}")
        )
        self._trigger_cb = ttk.Combobox(
            self,
            textvariable=self.trigger_var,
            state="readonly",
            justify=self.justify,
            postcommand=self._refresh_choices,
        )
        self._trigger_cb.grid(row=1, column=C, sticky="ew", pady=ROW_PADY)
        self._trigger_cb.bind("<<ComboboxSelected>>", self._on_trigger_change)
        Tooltip(self._trigger_cb, t("trigger_tip"))

        # Action
        ttk.Label(self, text=t("label_action"), anchor=self.anchor_label).grid(
            row=2, column=L, sticky=SL, padx=self.label_padx, pady=ROW_PADY
        )
        self.action_var = tk.StringVar(value=t(f"action_{s.action}"))
        self._action_cb = ttk.Combobox(
            self,
            textvariable=self.action_var,
            state="readonly",
            justify=self.justify,
            postcommand=self._refresh_choices,
        )
        self._action_cb.grid(row=2, column=C, sticky="ew", pady=ROW_PADY)
        self._action_cb.bind("<<ComboboxSelected>>", self._on_action_change)
        Tooltip(self._action_cb, t("action_tip"))
        self._refresh_choices()

        # CPS (slider up to CPS_SLIDER_MAX + spinbox up to limits.CPS.hi)
        ttk.Label(self, text=t("label_cps"), anchor=self.anchor_label).grid(
            row=3, column=L, sticky=SL, padx=self.label_padx, pady=ROW_PADY
        )
        cps_frame = ttk.Frame(self)
        cps_frame.grid(row=3, column=C, sticky="ew", pady=ROW_PADY)
        self.cps_var = tk.IntVar(value=s.cps)
        sp_cps = ttk.Spinbox(
            cps_frame,
            from_=limits.CPS.lo,
            to=limits.CPS.hi,
            width=CPS_SPINBOX_WIDTH,
            textvariable=self.cps_var,
            justify=self.justify,
            command=self._on_cps_spin,
        )
        sp_cps.pack(side=self.side("right"), padx=(0, 6) if self.is_rtl else (6, 0))
        sp_cps.bind("<FocusOut>", lambda _e: self._on_cps_spin())
        sp_cps.bind("<Return>", lambda _e: self._on_cps_spin())
        self._cps_scale = ttk.Scale(
            cps_frame,
            from_=limits.CPS.lo,
            to=CPS_SLIDER_MAX,
            orient="horizontal",
            command=self._on_cps_scale,
        )
        self._cps_scale.set(min(CPS_SLIDER_MAX, s.cps))
        self._cps_scale.pack(side=self.side("left"), fill="x", expand=True)
        Tooltip(sp_cps, t("cps_tip"))

        # Jitter
        ttk.Label(self, text=t("label_jitter"), anchor=self.anchor_label).grid(
            row=4, column=L, sticky=SL, padx=self.label_padx, pady=ROW_PADY
        )
        self.hold_jitter_var = tk.IntVar(value=s.hold_jitter_ms)
        sp_j = ttk.Spinbox(
            self,
            from_=limits.HOLD_JITTER_MS.lo,
            to=limits.HOLD_JITTER_MS.hi,
            increment=HOLD_JITTER_STEP_MS,
            textvariable=self.hold_jitter_var,
            justify=self.justify,
            command=self._on_hold_jitter,
        )
        sp_j.grid(row=4, column=C, sticky="ew", pady=ROW_PADY)
        sp_j.bind("<FocusOut>", lambda _e: self._on_hold_jitter())
        sp_j.bind("<Return>", lambda _e: self._on_hold_jitter())
        Tooltip(sp_j, t("hold_jitter_tip"))

    # -------- Choice lists --------

    def _refresh_choices(self) -> None:
        """Offer only valid combinations (see ``trigger_choices``).

        Runs when a list opens, so a change made in the Auto tab is reflected.
        """
        s = self.settings
        trigger = effective_trigger(s.trigger, s.action, s.auto_action)
        self._trigger_cb.configure(
            values=[self.t(f"trigger_{k}") for k in trigger_choices(s.action, s.auto_action)]
        )
        self._action_cb.configure(
            values=[self.t(f"action_{k}") for k in ACTION_KEYS if k != trigger]
        )

    # -------- Callbacks --------

    def _on_hold_toggle(self):
        v = self.hold_enabled_var.get()
        self.clicker.set_hold_enabled(v)
        self.settings.hold_enabled = v
        self.commit()

    def _on_trigger_change(self, _e):
        for k in trigger_choices(self.settings.action, self.settings.auto_action):
            if self.t(f"trigger_{k}") == self.trigger_var.get():
                self.settings.trigger = k
                self.clicker.set_trigger(TRIGGER_BUTTONS[k])
                self.commit()
                self._refresh_choices()
                return

    def _on_action_change(self, _e):
        for k in ACTION_KEYS:
            if self.t(f"action_{k}") == self.action_var.get():
                self.settings.action = k
                self.clicker.set_click_btn(ACTION_BUTTONS[k])
                self.commit()
                self._refresh_choices()
                return

    def _on_cps_spin(self):
        v = self.apply_int_setting(self.cps_var, "cps", self.clicker.set_cps)
        self._cps_scale.set(min(CPS_SLIDER_MAX, v))

    def _on_cps_scale(self, value):
        v = int(float(value))
        # ttk.Scale.set() fires this callback too: during build() and when the
        # spinbox moves the slider. Only a real slider move may change the CPS,
        # otherwise a saved 51-200 would be cut to the slider maximum.
        if v == min(CPS_SLIDER_MAX, self.settings.cps):
            return
        self.cps_var.set(v)
        self.clicker.set_cps(v)
        self.settings.cps = v
        self.commit()

    def _on_hold_jitter(self):
        self.apply_int_setting(
            self.hold_jitter_var, "hold_jitter_ms", self.clicker.set_hold_jitter_ms
        )
