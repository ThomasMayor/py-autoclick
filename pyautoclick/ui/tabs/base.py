"""Abstract base class for notebook tabs.

Includes RTL-aware layout helpers. Subclasses should use ``self.col(0)`` /
``self.col(1)`` and ``self.side("left")`` / ``self.side("right")`` instead of
hardcoded values so the layout mirrors automatically for RTL languages.
"""

from __future__ import annotations

import tkinter as tk
from abc import ABC, abstractmethod
from collections.abc import Callable
from tkinter import ttk
from typing import ClassVar

from pyautoclick.core.clicker import AutoClicker
from pyautoclick.core.limits import SETTING_BOUNDS
from pyautoclick.i18n import is_rtl
from pyautoclick.persistence.settings import Settings
from pyautoclick.ui.constants import LABEL_GAP, TAB_PADDING
from pyautoclick.ui.context import AppContext


class BaseTab(ttk.Frame, ABC):
    """Common contract: ``title_key`` + ``build()``.

    RTL helpers
    -----------
    For a 2-column "label + control" layout, use ``self.col(0)`` for the label
    column and ``self.col(1)`` for the control column. In LTR these return 0/1
    respectively; in RTL they return 1/0, which combined with ``anchor=self.anchor_label``
    gives a proper mirrored layout.

    For ``pack(side=...)``, use ``self.side("left")`` / ``self.side("right")``.
    """

    title_key: ClassVar[str] = ""

    def __init__(self, parent: ttk.Widget, ctx: AppContext) -> None:
        super().__init__(parent, padding=TAB_PADDING)
        self.ctx = ctx
        self._rtl = is_rtl(ctx.settings.language or "en")
        # Make column 0 (the label column in LTR) be the one that *doesn't*
        # absorb extra width — controls expand. Inverted in RTL.
        self.build()

    @abstractmethod
    def build(self) -> None:
        """Construct widgets. Subclasses must implement."""

    # ------------------------------------------------------------------
    # RTL helpers (no-ops in LTR, mirroring in RTL)
    # ------------------------------------------------------------------

    @property
    def is_rtl(self) -> bool:
        return self._rtl

    def col(self, n: int) -> int:
        """Return ``n`` as-is (LTR) or its mirror (RTL)."""
        if not self._rtl:
            return n
        # 2-column layouts only: 0↔1
        return 1 - n

    def side(self, s: str) -> str:
        """Mirror ``"left"`` / ``"right"`` in RTL."""
        if not self._rtl:
            return s
        if s == "left":
            return "right"
        if s == "right":
            return "left"
        return s

    @property
    def anchor_label(self) -> str:
        """Anchor for label-style text: east in RTL, west in LTR."""
        return "e" if self._rtl else "w"

    @property
    def sticky_label(self) -> str:
        """``sticky=`` value for the label column."""
        return "e" if self._rtl else "w"

    @property
    def label_padx(self) -> tuple[int, int]:
        """``padx=`` for the label column: a gap on the side of the fields."""
        return (LABEL_GAP, 0) if self._rtl else (0, LABEL_GAP)

    @property
    def justify(self) -> str:
        """``justify=`` for text inside fields: the side where reading starts."""
        return "right" if self._rtl else "left"

    # ------------------------------------------------------------------
    # Shortcuts
    # ------------------------------------------------------------------

    @property
    def settings(self) -> Settings:
        return self.ctx.settings

    @property
    def t(self) -> Callable[..., str]:
        return self.ctx.t

    @property
    def clicker(self) -> AutoClicker:
        return self.ctx.clicker

    def commit(self) -> None:
        self.ctx.commit()

    def apply_int_setting(self, var: tk.IntVar, name: str, push: Callable[[int], None]) -> int:
        """Clamp a typed number to the shared bounds, then update widget, engine and disk.

        A spinbox's ``to=`` only limits its arrows; typed text is clamped here
        so the engine and the saved file always agree with ``Settings.load``.
        Unparsable text reverts to the current setting.
        """
        try:
            value = SETTING_BOUNDS[name].clamp(int(var.get()))
        except (tk.TclError, ValueError, OverflowError):  # "inf", "1e400" overflow int()
            value = getattr(self.settings, name)
        var.set(value)
        push(value)
        setattr(self.settings, name, value)
        self.commit()
        return value
