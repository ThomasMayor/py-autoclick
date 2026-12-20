"""Clickable, keyboard-focusable hyperlink label."""

from __future__ import annotations

import threading
import time
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk
from typing import Any

from pyautoclick.services.links import open_url
from pyautoclick.ui.constants import (
    LINK_CURSOR,
    LINK_FOCUS_STYLE,
    LINK_REOPEN_GUARD_MS,
    LINK_STYLE,
)
from pyautoclick.ui.widgets.tooltip import Tooltip


class LinkLabel(ttk.Label):
    """Underlined label that opens ``url`` on click, Enter or Space.

    Colors come from the ``LINK_STYLE`` / ``LINK_FOCUS_STYLE`` ttk styles,
    which :func:`pyautoclick.ui.theme.apply_theme` re-colors on every theme
    switch; the focus style inverts the colors because a ttk.Label has no
    focus ring of its own. A click opens on release, only if the pointer is
    still over the link. Activations closer than ``LINK_REOPEN_GUARD_MS`` are
    ignored so a held key's auto-repeat opens one tab, not dozens.

    The URL is opened on a worker thread: :mod:`webbrowser` blocks until the
    browser exits for some handlers (e.g. a ``BROWSER`` command), which
    would freeze the Tk main loop. The worker never touches Tk widgets.
    """

    def __init__(self, parent: tk.Misc, text: str, url: str, **kwargs: Any) -> None:
        super().__init__(
            parent,
            text=text,
            style=LINK_STYLE,
            cursor=LINK_CURSOR,
            takefocus=True,
            **kwargs,
        )
        self.url = url
        self._last_open = float("-inf")
        base_font = ttk.Style().lookup("TLabel", "font") or "TkDefaultFont"
        self._font = tkfont.Font(root=self, font=base_font)
        self._font.configure(underline=True)
        self.configure(font=self._font)
        self.bind("<ButtonRelease-1>", self._on_release, add="+")
        self.bind("<<ThemeChanged>>", self._use_style_colors, add="+")
        for sequence in ("<KeyPress-Return>", "<KeyPress-KP_Enter>", "<KeyPress-space>"):
            self.bind(sequence, self._on_key, add="+")
        self.bind("<FocusIn>", lambda _e: self.configure(style=LINK_FOCUS_STYLE), add="+")
        self.bind("<FocusOut>", lambda _e: self.configure(style=LINK_STYLE), add="+")
        Tooltip(self, url)

    def _use_style_colors(self, _event: tk.Event) -> None:
        """Drop the widget colors set by sv-ttk's ``tk_setPalette``: they would
        win over the link styles. Each theme change sets them again, on the
        main window, before this widget gets the event."""
        self.configure(foreground="", background="")

    def _on_release(self, event: tk.Event) -> None:
        if 0 <= event.x < self.winfo_width() and 0 <= event.y < self.winfo_height():
            self._open()

    def _on_key(self, _event: tk.Event) -> str:
        self._open()
        return "break"

    def _open(self) -> None:
        now = time.monotonic()
        if (now - self._last_open) * 1000 < LINK_REOPEN_GUARD_MS:
            return
        self._last_open = now
        threading.Thread(target=open_url, args=(self.url,), name="open-link", daemon=True).start()
