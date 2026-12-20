"""Status bar at the bottom of the main window."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable, Sequence
from tkinter import font as tkfont
from tkinter import ttk

from pyautoclick.i18n import is_rtl
from pyautoclick.ui.colors import MUTED_GRAY
from pyautoclick.ui.constants import (
    STATUS_BAR_HOTKEY_GAP,
    STATUS_BAR_LABEL_GAP,
    STATUS_BAR_PADDING,
    STATUS_ELLIPSIS,
    STATUS_FONT,
    STATUS_MIN_WIDTH,
    STATUS_SHORTCUT_SEPARATOR,
    THEME_BUTTON_WIDTH,
    THEME_DARK_GLYPH,
    THEME_LIGHT_GLYPH,
)
from pyautoclick.ui.context import AppContext
from pyautoclick.ui.theme import keep_foreground
from pyautoclick.ui.widgets.tooltip import Tooltip


def _flip(side: str, rtl: bool) -> str:
    if not rtl:
        return side
    return {"left": "right", "right": "left"}.get(side, side)


def shorten(
    text: str, available: int, measure: Callable[[str], int], *, keep_end: bool = False
) -> str:
    """``text``, or the longest part of it that fits ``available`` pixels with
    ``STATUS_ELLIPSIS`` where it was cut: its beginning, or its end with
    ``keep_end``. ``measure`` gives the width of a string.

    Never empty for a non-empty text: when nothing fits, the ellipsis alone
    still says that there is something to read.
    """
    if not text or measure(text) <= available:
        return text

    def cut(kept: int) -> str:
        if keep_end:
            return STATUS_ELLIPSIS + text[len(text) - kept :].lstrip()
        return text[:kept].rstrip() + STATUS_ELLIPSIS

    fitting, too_long = 0, len(text)
    while too_long - fitting > 1:
        middle = (fitting + too_long) // 2
        if measure(cut(middle)) <= available:
            fitting = middle
        else:
            too_long = middle
    return cut(fitting)


def list_shortcuts(
    combos: Sequence[str],
    available: int,
    measure: Callable[[str], int],
    label: Callable[[str], str],
) -> str:
    """The text listing ``combos``, whole if it fits ``available`` pixels.

    Otherwise one ellipsis stands for the first combos, left out one by one:
    the last one, the emergency stop, is the one to keep in sight. If even it
    does not fit beside the label, it is shown alone, cut at its start.
    ``label`` wraps the list in the translated "Shortcuts: …".
    """
    if not combos:
        return ""
    for first in range(len(combos)):
        listed = combos[first:] if first == 0 else (STATUS_ELLIPSIS, *combos[first:])
        text = label(STATUS_SHORTCUT_SEPARATOR.join(listed))
        if measure(text) <= available:
            return text
    return shorten(combos[-1], available, measure, keep_end=True)


class StatusBar(ttk.Frame):
    """Status (left) | Click count | Active hotkeys | Theme button (right).

    When the bar is too narrow for everything, the status text gives way
    first: it is shortened, down to ``STATUS_MIN_WIDTH``. Only then, with long
    custom shortcuts, does the list of shortcuts lose its first entries; the
    last one, the emergency stop, stays. A tooltip shows a shortened text
    whole. The click counter is never cut.
    """

    def __init__(self, parent, ctx: AppContext):
        super().__init__(parent, padding=STATUS_BAR_PADDING)
        self.ctx = ctx
        self._rtl = is_rtl(ctx.settings.language or "en")

        self.status_var = tk.StringVar(value=ctx.t("status_waiting"))  # the whole text
        self.count_var = tk.StringVar(value=ctx.t("label_clicks", n=0))
        self.hotkey_status_var = tk.StringVar(value="")  # the whole list
        self._combos: tuple[str, ...] = ()
        self._status_font = tkfont.Font(root=self, font=STATUS_FONT)
        self._style = ttk.Style(self)
        # (whole status, whole shortcuts, room) last laid out
        self._fitted: tuple[str, str, int | None] | None = None

        # In RTL: status & count are anchored to the right edge, theme & hotkeys
        # to the left edge — i.e. all sides flipped. The packer serves widgets
        # in packing order: the theme button and the shortcuts come first.
        self.theme_btn = ttk.Button(self, width=THEME_BUTTON_WIDTH, command=ctx.toggle_theme)
        self.theme_btn.pack(side=_flip("right", self._rtl))
        justify = "right" if self._rtl else "left"
        Tooltip(self.theme_btn, ctx.t("theme_tip"), justify=justify)
        self.update_theme_icon()

        self._hotkeys_label = ttk.Label(self)
        keep_foreground(self._hotkeys_label, MUTED_GRAY)
        self._hotkeys_label.pack(
            side=_flip("right", self._rtl),
            padx=(STATUS_BAR_HOTKEY_GAP, 0) if self._rtl else (0, STATUS_BAR_HOTKEY_GAP),
        )
        self._hotkeys_tip = Tooltip(self._hotkeys_label, "", justify=justify)

        self._status_label = ttk.Label(self, text=self.status_var.get(), font=self._status_font)
        self._status_label.pack(side=_flip("left", self._rtl))
        self._status_tip = Tooltip(self._status_label, "", justify=justify)
        self._count_label = ttk.Label(self, textvariable=self.count_var)
        self._count_label.pack(side=_flip("left", self._rtl), padx=STATUS_BAR_LABEL_GAP)

        self.bind("<Configure>", lambda _e: self._fit(), add="+")

    def update_theme_icon(self) -> None:
        is_dark = self.ctx.get_theme() == "dark"
        self.theme_btn.config(text=THEME_DARK_GLYPH if is_dark else THEME_LIGHT_GLYPH)

    def set_status(self, text: str) -> None:
        self.status_var.set(text)
        self._fit()

    def set_count(self, n: int) -> None:
        self.count_var.set(self.ctx.t("label_clicks", n=n))
        self._fit()

    def set_hotkeys(self, combos: list[str]) -> None:
        self._combos = tuple(combos)
        whole = STATUS_SHORTCUT_SEPARATOR.join(combos)
        self.hotkey_status_var.set(self._shortcuts_label(whole) if combos else "")
        self._fit()

    def _shortcuts_label(self, listed: str) -> str:
        return self.ctx.t("label_hotkeys", x=listed)

    def _shortcuts_width(self, text: str) -> int:
        font = self._style.lookup("TLabel", "font") or "TkDefaultFont"
        return int(self.tk.call("font", "measure", font, "-displayof", self, text))

    def _fit(self) -> None:
        """Show the status and the shortcuts in the room the other parts leave."""
        status, shortcuts = self.status_var.get(), self.hotkey_status_var.get()
        room = self._room_for_texts()
        if (status, shortcuts, room) == self._fitted:
            return
        self._fitted = (status, shortcuts, room)
        shown_status, listed = status, shortcuts
        if room is not None:
            kept_for_status = min(self._status_font.measure(status), STATUS_MIN_WIDTH)
            listed = list_shortcuts(
                self._combos, room - kept_for_status, self._shortcuts_width, self._shortcuts_label
            )
            shown_status = shorten(
                status, room - self._shortcuts_width(listed), self._status_font.measure
            )
        self._hotkeys_label.configure(text=listed)
        self._hotkeys_tip.text = shortcuts if listed != shortcuts else ""
        self._status_label.configure(text=shown_status)
        self._status_tip.text = status if shown_status != status else ""

    def _room_for_texts(self) -> int | None:
        """Pixels left for the status and shortcuts texts together: the bar
        minus the theme button, the counter and the gaps. ``None`` until the
        bar has been laid out."""
        if not self.winfo_ismapped():
            return None
        around = (
            2 * STATUS_BAR_PADDING[0]
            + self.theme_btn.winfo_reqwidth()
            + STATUS_BAR_HOTKEY_GAP
            + self._count_label.winfo_reqwidth()
            + 2 * STATUS_BAR_LABEL_GAP
        )
        status_frame = self._status_label.winfo_reqwidth() - self._status_font.measure(
            str(self._status_label.cget("text"))
        )
        shortcuts_frame = self._hotkeys_label.winfo_reqwidth() - self._shortcuts_width(
            str(self._hotkeys_label.cget("text"))
        )
        return self.winfo_width() - around - status_frame - shortcuts_frame
