"""Abstract base class for notebook tabs.

Includes RTL-aware layout helpers. Subclasses should use ``self.col(0)`` /
``self.col(1)`` and ``self.side("left")`` / ``self.side("right")`` instead of
hardcoded values so the layout mirrors automatically for RTL languages.
"""

from __future__ import annotations

import re
import tkinter as tk
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from tkinter import ttk
from typing import ClassVar, Literal

from pyautoclick.core.clicker import AutoClicker
from pyautoclick.core.limits import SETTING_BOUNDS
from pyautoclick.i18n import is_rtl
from pyautoclick.persistence.settings import Settings
from pyautoclick.ui.constants import LABEL_GAP, TAB_PADDING, TYPED_VALUE_APPLY_MS
from pyautoclick.ui.context import AppContext

# What a numeric field accepts: int() alone would also read "1_000", "+5" and
# the digits of other scripts.
_DECIMAL_NUMBER = re.compile(r"-?[0-9]+")

# When a field's text is applied: on a confirmation (arrows, Enter, focus
# change), before a mode starts, or because the typing paused.
_ApplyOn = Literal["confirm", "start", "pause"]


@dataclass(frozen=True)
class _IntField:
    """A spinbox variable bound to the integer setting ``name``."""

    var: tk.IntVar
    name: str
    push: Callable[[int], None]  # engine setter
    applied: Callable[[int], None] | None  # e.g. moves the slider next to the field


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
        self._int_fields: list[_IntField] = []
        self._typed_timer: str | None = None
        # Make column 0 (the label column in LTR) be the one that *doesn't*
        # absorb extra width — controls expand. Inverted in RTL.
        self.build()

    def destroy(self) -> None:
        self._cancel_typed_timer()
        super().destroy()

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

    # ------------------------------------------------------------------
    # Numeric fields
    # ------------------------------------------------------------------

    def bind_int_field(
        self,
        spin: ttk.Spinbox,
        var: tk.IntVar,
        name: str,
        push: Callable[[int], None],
        applied: Callable[[int], None] | None = None,
    ) -> None:
        """Bind a spinbox to the integer setting ``name``.

        Its arrows, Enter and a focus change apply the text at once, and revert
        text that is not a number. A number is also applied when the typing
        pauses and before a mode starts (``apply_typed_values``): started by a
        shortcut, which moves no focus, a mode would otherwise run with the
        former value.
        """
        field = _IntField(var, name, push, applied)
        self._int_fields.append(field)

        def apply(_event: tk.Event | None = None) -> None:
            self.apply_int_setting(field, on="confirm")

        spin.configure(command=apply)
        spin.bind("<FocusOut>", apply)
        spin.bind("<Return>", apply)
        var.trace_add("write", self._on_int_field_edited)

    def apply_typed_values(self) -> None:
        """Apply the numbers typed in this tab's fields, without waiting for a
        pause: a mode is about to start. Text that is not a number is left
        alone: it reverts on Enter or on a focus change, not while the user
        may still be typing."""
        self._cancel_typed_timer()
        for field in self._int_fields:
            self.apply_int_setting(field, on="start")

    def _on_int_field_edited(self, *_trace: str) -> None:
        self._cancel_typed_timer()
        self._typed_timer = self.after(TYPED_VALUE_APPLY_MS, self._on_typing_paused)

    def _on_typing_paused(self) -> None:
        self._typed_timer = None
        if self.clicker.auto_running.is_set():
            # A running auto mode never gets a half-typed number ("2" on the
            # way to "2000"): it waits for Enter, a focus change or the stop.
            self._typed_timer = self.after(TYPED_VALUE_APPLY_MS, self._on_typing_paused)
            return
        for field in self._int_fields:
            self.apply_int_setting(field, on="pause")

    def _cancel_typed_timer(self) -> None:
        if self._typed_timer is not None:
            self.after_cancel(self._typed_timer)
            self._typed_timer = None

    def apply_int_setting(self, field: _IntField, *, on: _ApplyOn) -> None:
        """Clamp the field's number to the shared bounds, then update widget,
        engine and, if the value changed, disk.

        A spinbox's ``to=`` only limits its arrows; typed text is clamped here
        so the engine and the saved file always agree with ``Settings.load``.
        Text that is not a number is reverted on a confirmation only. On a
        pause, a number below the minimum is left alone too: "0" may be the
        first key of "05".
        """
        current = getattr(self.settings, field.name)
        bounds = SETTING_BOUNDS[field.name]
        try:
            # The text itself, read in base ten: through the Tk variable, Tk 8.6
            # takes a leading zero for octal ("0500" would be 320).
            text = str(self.tk.globalgetvar(str(field.var))).strip()
            if not _DECIMAL_NUMBER.fullmatch(text):
                raise ValueError(text)
            typed = int(text)
        except (tk.TclError, ValueError):
            if on != "confirm":
                return
            typed = value = current
        else:
            if on == "pause" and typed < bounds.lo:
                return
            value = bounds.clamp(typed)
        # Unless confirmed, the text is rewritten only if it was clamped: the
        # field shows the value in use, and is otherwise left as typed.
        if on == "confirm" or value != typed:
            field.var.set(value)
        field.push(value)
        setattr(self.settings, field.name, value)
        if value != current:
            self.commit()
        if field.applied is not None:
            field.applied(value)
