"""Hotkeys tab: 3 global hotkeys + invalid-combo error label.

The notification toggle and the language selector used to live here too;
they were moved to the dedicated Settings tab in v0.3.1 so this tab
remains focused on its single responsibility.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from pyautoclick.core.hotkeys import parse_combo
from pyautoclick.ui.colors import ERROR_RED, WARNING_AMBER
from pyautoclick.ui.constants import HOTKEYS_TEXT_WRAP, ROW_PADY, SECTION_PADY
from pyautoclick.ui.tabs.base import BaseTab
from pyautoclick.ui.theme import keep_foreground
from pyautoclick.ui.widgets.hotkey_entry import HotkeyEntry
from pyautoclick.ui.widgets.tooltip import Tooltip

# Map platform_capabilities caveat code -> i18n key
_CAVEAT_KEYS = {
    "wayland_hotkeys_blocked": "caveat_wayland_hotkeys",
    "wayland_mouse_xwayland_only": "caveat_wayland_hotkeys",  # same message covers both
    "macos_accessibility_required": "caveat_macos_accessibility",
    "unknown_display_server": "caveat_unknown_display",
    "unknown_os": "caveat_unknown_display",
}

# (label key, setting, tooltip key) of each shortcut, in display order
_SHORTCUTS = (
    ("hk_toggle", "hotkey_auto_toggle", "hk_toggle_tip"),
    ("hk_momentary", "hotkey_auto_momentary", "hk_momentary_tip"),
    ("hk_panic", "hotkey_panic", "hk_panic_tip"),
)


class HotkeysTab(BaseTab):
    title_key = "tab_hotkeys"

    def build(self) -> None:
        self.columnconfigure(self.col(1), weight=1)
        t = self.t
        L, C = self.col(0), self.col(1)
        SL = self.sticky_label
        self._invalid = ""  # combos the listener could not parse, from the App
        self._refused = ""  # why the last recording was not accepted

        # Platform capability warning at the very top
        row_off = self._build_caveat_banner()

        def hk_row(r, label_key, cfg_attr, tip_key):
            ttk.Label(self, text=t(label_key), anchor=self.anchor_label).grid(
                row=r,
                column=L,
                sticky=SL,
                padx=self.label_padx,
                pady=ROW_PADY,
            )
            entry = HotkeyEntry(
                self,
                getattr(self.settings, cfg_attr),
                lambda combo, k=cfg_attr: self._on_hotkey_change(k, combo),
                t_func=t,
                set_capturing=self._set_capturing,
                on_unavailable=self._on_capture_unavailable,
                rtl=self.is_rtl,
            )
            entry.grid(row=r, column=C, sticky="ew", pady=ROW_PADY)
            Tooltip(entry.entry, t(tip_key), justify=self.justify)

        for offset, (label_key, cfg_attr, tip_key) in enumerate(_SHORTCUTS):
            hk_row(row_off + offset, label_key, cfg_attr, tip_key)

        # Invalid or refused combos
        self.error_var = tk.StringVar(value="")
        error = ttk.Label(
            self,
            textvariable=self.error_var,
            anchor=self.anchor_label,
            justify=self.justify,
            wraplength=HOTKEYS_TEXT_WRAP,
        )
        keep_foreground(error, ERROR_RED)
        error.grid(
            row=row_off + len(_SHORTCUTS), column=0, columnspan=2, sticky=SL, pady=(ROW_PADY, 0)
        )

    def _build_caveat_banner(self) -> int:
        """If the platform has known limitations, render an amber warning.

        Returns the row offset for subsequent widgets (0 if no banner, 1 if banner).
        """
        caps = self.ctx.capabilities
        if not caps.caveats:
            return 0
        # Deduplicate translation keys so we don't show "Wayland..." twice
        seen: list[str] = []
        for code in caps.caveats:
            key = _CAVEAT_KEYS.get(code)
            if key and key not in seen:
                seen.append(key)
        if not seen:
            return 0
        text = "\n".join(self.t(k) for k in seen)
        banner = ttk.Label(
            self,
            text="⚠ " + text,
            wraplength=HOTKEYS_TEXT_WRAP,
            justify=self.justify,
            anchor=self.anchor_label,
        )
        keep_foreground(banner, WARNING_AMBER)
        banner.grid(
            row=0,
            column=0,
            columnspan=2,
            sticky="ew",
            pady=(0, SECTION_PADY),
        )
        return 1

    # -------- Callbacks --------

    def _on_hotkey_change(self, key: str, combo: str) -> bool:
        """Store a recorded or cleared combo; return whether it was accepted.

        One combo for two actions would run both at each press (a toggle that
        is also the emergency stop starts, then stops at once): it is refused.
        """
        if self._used_by_another_action(key, combo):
            self._refused = self.t("combo_in_use", x=combo)
            self._show_errors()
            return False
        self._refused = ""
        setattr(self.settings, key, combo)
        self.commit()
        self.ctx.refresh_hotkeys()
        return True

    def _set_capturing(self, on: bool) -> None:
        if on:  # a new recording: what was said about the last one is over
            self._refused = ""
            self._show_errors()
        self.ctx.set_capturing(on)

    def _on_capture_unavailable(self) -> None:
        self._refused = self.t("capture_unavailable")
        self._show_errors()

    def _used_by_another_action(self, key: str, combo: str) -> bool:
        keys = parse_combo(combo) if combo else None
        if keys is None:
            return False
        others = (getattr(self.settings, attr) for _label, attr, _tip in _SHORTCUTS if attr != key)
        return any(parse_combo(other.strip()) == keys for other in others if other)

    # Called by App after (re)configuring the HotkeyManager
    def set_error(self, text: str) -> None:
        self._invalid = text
        self._show_errors()

    def _show_errors(self) -> None:
        self.error_var.set("\n".join(line for line in (self._refused, self._invalid) if line))
