"""Colours of the widgets ttk does not theme (the Positions list).

sv-ttk recolours plain Tk widgets after each theme change, and its style
answers change once the first theme is applied: a colour read from the style
at build time went wrong after a language change or a second theme toggle.
``gui`` tests (opt-in, only under ``xvfb-run``, see conftest).
"""

from __future__ import annotations

import pytest

from pyautoclick.core.platform_capabilities import PlatformCapabilities
from pyautoclick.ui.colors import (
    ACCENT_BLUE,
    ERROR_RED,
    MUTED_GRAY,
    SELECTION_FG,
    WARNING_AMBER,
)

pytestmark = pytest.mark.gui


def _colours(app) -> dict[str, str]:
    listbox = app.tabs["PositionsTab"].pos_listbox
    options = ("background", "foreground", "selectbackground", "selectforeground")
    return {option: str(listbox.cget(option)).lower() for option in options}


def _selection_is_visible(colours: dict[str, str]) -> bool:
    return (
        colours["selectbackground"] == ACCENT_BLUE
        and colours["selectforeground"] == SELECTION_FG
        and colours["background"] not in (ACCENT_BLUE, colours["foreground"])
    )


@pytest.mark.parametrize("theme", ["dark", "light"])
class TestSelectedPositionStaysVisible:
    def test_at_start(self, make_app, run_tk, theme):
        app = make_app({"language": "en", "theme": theme, "auto_positions": [[1, 2], [3, 4]]})

        run_tk(app, 50)

        assert _selection_is_visible(_colours(app)), f"selection colours at start: {_colours(app)}"

    def test_after_a_language_change(self, make_app, run_tk, theme):
        app = make_app({"language": "en", "theme": theme, "auto_positions": [[1, 2], [3, 4]]})
        run_tk(app, 50)

        app._change_language("fr")
        run_tk(app, 50)

        assert _selection_is_visible(_colours(app)), (
            f"selection colours after a language change: {_colours(app)}"
        )

    def test_after_any_number_of_theme_toggles(self, make_app, run_tk, theme):
        app = make_app({"language": "en", "theme": theme, "auto_positions": [[1, 2], [3, 4]]})
        run_tk(app, 50)
        seen = []

        for _ in range(5):
            app._toggle_theme()
            run_tk(app, 50)
            seen.append(_colours(app))

        wrong = [
            (n + 1, colours) for n, colours in enumerate(seen) if not _selection_is_visible(colours)
        ]
        assert wrong == [], "selection colours after each theme toggle"
        assert seen[0]["background"] != seen[1]["background"], "the list follows the theme"

    def test_both_selection_colours_are_set_again_at_each_toggle(self, make_app, run_tk, theme):
        """Whatever the list had: sv-ttk, or anything else, may have recoloured it."""
        app = make_app({"language": "en", "theme": theme, "auto_positions": [[1, 2], [3, 4]]})
        run_tk(app, 50)
        listbox = app.tabs["PositionsTab"].pos_listbox
        listbox.configure(selectbackground="#123456", selectforeground="#654321")

        app._toggle_theme()
        run_tk(app, 50)

        assert _selection_is_visible(_colours(app)), f"selection colours: {_colours(app)}"

    def test_with_the_positions_tab_open(self, make_app, run_tk, theme):
        """A list that is on screen gets the theme change event itself."""
        app = make_app({"language": "en", "theme": theme, "auto_positions": [[1, 2], [3, 4]]})
        app.root.deiconify()
        app.notebook.select(app.tabs["PositionsTab"])
        run_tk(app, 50)

        app._toggle_theme()
        run_tk(app, 50)
        once = _colours(app)
        app._toggle_theme()
        run_tk(app, 50)

        assert _selection_is_visible(once), f"selection colours after one toggle: {once}"
        assert _selection_is_visible(_colours(app)), (
            f"selection colours after two toggles: {_colours(app)}"
        )

    def test_after_a_toggle_then_a_language_change(self, make_app, run_tk, theme):
        app = make_app({"language": "en", "theme": theme, "auto_positions": [[1, 2], [3, 4]]})
        run_tk(app, 50)

        app._toggle_theme()
        run_tk(app, 50)
        app._change_language("he")
        run_tk(app, 50)

        assert _selection_is_visible(_colours(app)), (
            f"selection colours after a toggle and a language change: {_colours(app)}"
        )


def _descendants(widget):
    for child in widget.winfo_children():
        yield child
        yield from _descendants(child)


def _coloured_texts(app) -> dict[str, str]:
    """Foreground of each label the code gives a colour of its own."""
    shortcuts = app.tabs["HotkeysTab"]
    labels = [w for w in shortcuts.winfo_children() if w.winfo_class() == "TLabel"]
    banner = next(w for w in labels if str(w.cget("text")).startswith("⚠"))
    error = next(w for w in labels if str(w.cget("textvariable")) == str(shortcuts.error_var))
    intro = {
        name: next(w for w in app.tabs[name].winfo_children() if w.winfo_class() == "TLabel")
        for name in ("PositionsTab", "TestTab")
    }
    runtime = next(w for w in _descendants(app.tabs["AboutTab"]) if "Python" in str(w.cget("text")))
    found = {
        "platform warning": banner,
        "shortcut error": error,
        "status bar shortcuts": app.status_bar._hotkeys_label,
        "positions intro": intro["PositionsTab"],
        "test intro": intro["TestTab"],
        "runtime line": runtime,
    }
    return {name: str(widget.cget("foreground")) for name, widget in found.items()}


EXPECTED_TEXT_COLOURS = {
    "platform warning": WARNING_AMBER,
    "shortcut error": ERROR_RED,
    "status bar shortcuts": MUTED_GRAY,
    "positions intro": MUTED_GRAY,
    "test intro": MUTED_GRAY,
    "runtime line": MUTED_GRAY,
}


@pytest.mark.parametrize("theme", ["dark", "light"])
class TestTextsKeepTheirOwnColour:
    """On Tk 9, sv-ttk's palette pass gave the warning, the error and the gray
    texts the plain text colour at start and after each theme toggle."""

    @pytest.fixture
    def app(self, make_app, run_tk, theme):
        wayland = PlatformCapabilities(
            "linux", "wayland", False, False, ["wayland_hotkeys_blocked"]
        )
        app = make_app({"language": "en", "theme": theme}, capabilities=wayland)
        run_tk(app, 50)
        return app

    def test_at_start(self, app):
        assert _coloured_texts(app) == EXPECTED_TEXT_COLOURS, "once the first theme is applied"

    def test_after_theme_toggles(self, app, run_tk):
        seen = []
        for _ in range(3):
            app._toggle_theme()
            run_tk(app, 50)
            seen.append(_coloured_texts(app))

        assert seen == [EXPECTED_TEXT_COLOURS] * 3, "after each theme toggle"

    def test_after_a_language_change_alone(self, app, run_tk):
        app._change_language("de")
        run_tk(app, 50)

        assert _coloured_texts(app) == EXPECTED_TEXT_COLOURS, "labels built with no theme change"

    def test_after_a_language_change_and_a_toggle(self, app, run_tk):
        app._change_language("de")
        run_tk(app, 50)
        app._toggle_theme()
        run_tk(app, 50)

        assert _coloured_texts(app) == EXPECTED_TEXT_COLOURS, "the rebuilt labels keep them too"
