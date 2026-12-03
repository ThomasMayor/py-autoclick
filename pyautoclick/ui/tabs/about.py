"""About tab: app version, license, project link, author and runtime info.

Several items share a row because the minimum window height leaves little
room: with the bio wrapped at full width the tab fits 880x400 in every
locale. The runtime line is packed first, against the bottom edge: the
packer serves widgets in packing order, so it keeps its space even when a
longer translation or a larger system font runs out of height.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from tkinter import ttk
from typing import Any

from pyautoclick import __version__
from pyautoclick.core.platform_capabilities import runtime_summary
from pyautoclick.project_info import (
    AUTHOR_EMAIL,
    AUTHOR_GITHUB_URL,
    AUTHOR_LINKEDIN_URL,
    AUTHOR_NAME,
    PROJECT_URL,
)
from pyautoclick.ui.colors import MUTED_GRAY
from pyautoclick.ui.constants import (
    ABOUT_HEADING_FONT,
    ABOUT_INITIAL_WRAP,
    ABOUT_ITEM_GAP,
    ABOUT_LINE_PADY,
    ABOUT_SEPARATOR_PADY,
    ABOUT_TITLE_FONT,
    TAB_PADDING,
)
from pyautoclick.ui.tabs.base import BaseTab
from pyautoclick.ui.widgets.link_label import LinkLabel

WidgetFactory = Callable[[ttk.Frame], tk.Widget]


def _display_url(url: str) -> str:
    return url.removeprefix("https://").removeprefix("http://").rstrip("/")


class AboutTab(BaseTab):
    title_key = "tab_about"

    def build(self) -> None:
        t = self.t
        self._wrapped: list[ttk.Label] = []

        self._line(runtime_summary(self.ctx.capabilities), side="bottom", foreground=MUTED_GRAY)
        self._line(t("app_title"), font=ABOUT_TITLE_FONT)
        self._line(t("about_description"), wrap=True)
        self._row(
            lambda p: ttk.Label(p, text=t("about_version", x=__version__)),
            lambda p: ttk.Label(p, text=t("about_license")),
            lambda p: LinkLabel(p, _display_url(PROJECT_URL), PROJECT_URL),
        )

        ttk.Separator(self, orient="horizontal").pack(fill="x", pady=ABOUT_SEPARATOR_PADY)

        self._row(
            lambda p: ttk.Label(
                p, text=t("about_developed_by", name=AUTHOR_NAME), font=ABOUT_HEADING_FONT
            ),
            lambda p: LinkLabel(p, AUTHOR_EMAIL, f"mailto:{AUTHOR_EMAIL}"),
            lambda p: LinkLabel(p, "GitHub", AUTHOR_GITHUB_URL),
            lambda p: LinkLabel(p, "LinkedIn", AUTHOR_LINKEDIN_URL),
        )

        self._line(t("about_bio"), wrap=True)

        self.bind("<Configure>", self._rewrap, add="+")

    # -------- Layout helpers --------

    def _line(self, text: str, *, wrap: bool = False, side: str = "top", **style: Any) -> ttk.Label:
        label = ttk.Label(
            self,
            text=text,
            anchor=self.anchor_label,
            justify="right" if self.is_rtl else "left",
            wraplength=ABOUT_INITIAL_WRAP if wrap else 0,
            **style,
        )
        label.pack(
            side=side,
            anchor=self.anchor_label,
            fill="x" if wrap else "none",
            pady=ABOUT_LINE_PADY,
        )
        if wrap:
            self._wrapped.append(label)
        return label

    def _row(self, *factories: WidgetFactory) -> None:
        """Lay widgets out on one line, in reading order (mirrored in RTL)."""
        row = ttk.Frame(self)
        row.pack(anchor=self.anchor_label, pady=ABOUT_LINE_PADY)
        trailing_gap = (ABOUT_ITEM_GAP, 0) if self.is_rtl else (0, ABOUT_ITEM_GAP)
        last = len(factories) - 1
        for i, make in enumerate(factories):
            make(row).pack(side=self.side("left"), padx=trailing_gap if i < last else 0)

    def _rewrap(self, event: tk.Event) -> None:
        width = max(1, event.width - 2 * TAB_PADDING)
        for label in self._wrapped:
            label.configure(wraplength=width)
