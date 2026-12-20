"""Theme application + listbox theming + bring-to-front helper."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from pyautoclick.ui.colors import (
    ACCENT_BLUE,
    DARK_BG,
    DARK_FG,
    LIGHT_BG,
    LIGHT_FG,
    LINK_FG_DARK,
    LINK_FG_LIGHT,
    SELECTION_FG,
)
from pyautoclick.ui.constants import (
    LINK_FOCUS_STYLE,
    LINK_STYLE,
    RTL_NOTEBOOK_STYLE,
    TOPMOST_FLASH_MS,
)


def apply_theme(name: str) -> None:
    """Apply a theme to the global ttk style. Falls back to ``clam`` if sv-ttk absent."""
    dark = name == "dark"
    try:
        import sv_ttk

        sv_ttk.set_theme("dark" if dark else "light")
    except ImportError:
        dark = False  # clam only has a light palette
        try:
            style = ttk.Style()
            if "clam" in style.theme_names():
                style.theme_use("clam")
        except tk.TclError:
            pass
    _style_links(dark)
    ttk.Style().configure(RTL_NOTEBOOK_STYLE, tabposition="ne")


def _style_links(dark: bool) -> None:
    """Link colors for the active palette; focus inverts them so it stays visible."""
    link_fg = LINK_FG_DARK if dark else LINK_FG_LIGHT
    background = DARK_BG if dark else LIGHT_BG
    try:
        style = ttk.Style()
        style.configure(LINK_STYLE, foreground=link_fg)
        style.configure(LINK_FOCUS_STYLE, foreground=background, background=link_fg)
    except tk.TclError:
        pass


def keep_foreground(label: ttk.Label, color: str) -> None:
    """Give a label a text colour of its own that survives theme changes.

    On Tk 9, sv-ttk's palette pass rewrites the ``foreground`` of every widget
    at each theme change (the first one included); the widget gets the event
    after that pass.
    """

    def apply(_event: tk.Event | None = None) -> None:
        label.configure(foreground=color)

    apply()
    label.bind("<<ThemeChanged>>", apply, add="+")


def theme_listbox(lb: tk.Listbox, theme_name: str) -> None:
    """Align a tk.Listbox (non-ttk) on the active ttk theme colors.

    The selection colors are fixed: sv-ttk has no style to read them from (once
    a theme is applied, the lookup of a missing option answers the window
    background, which made the selected row invisible). sv-ttk also recolors
    plain Tk widgets after each theme change: call this again on the
    ``<<ThemeChanged>>`` of a ttk ancestor.
    """
    style = ttk.Style()
    is_dark = theme_name == "dark"
    fb_bg = DARK_BG if is_dark else LIGHT_BG
    fb_fg = DARK_FG if is_dark else LIGHT_FG
    bg = style.lookup("TEntry", "fieldbackground") or style.lookup("TFrame", "background") or fb_bg
    fg = style.lookup("TEntry", "foreground") or style.lookup("TLabel", "foreground") or fb_fg
    lb.configure(
        background=bg,
        foreground=fg,
        selectbackground=ACCENT_BLUE,
        selectforeground=SELECTION_FG,
        highlightbackground=bg,
        highlightcolor=ACCENT_BLUE,
    )


def bring_to_front(root: tk.Tk) -> None:
    """Raise + focus + brief topmost flash. Safe if root is destroyed."""
    try:
        root.deiconify()
        root.lift()
        root.attributes("-topmost", True)
        root.after(TOPMOST_FLASH_MS, lambda: root.attributes("-topmost", False))
        root.focus_force()
    except tk.TclError:
        pass
