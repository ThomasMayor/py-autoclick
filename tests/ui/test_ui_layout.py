"""Nothing is cut at the minimum window size, in any of the locales.

``gui`` tests (opt-in, only under ``xvfb-run``, see conftest). Sizes are those
of the fonts of the test machine; ``WINDOW_MIN_SIZE`` keeps a margin for the
wider fonts of other systems, which these tests cannot measure.
"""

from __future__ import annotations

import json
import tkinter as tk
from itertools import pairwise
from pathlib import Path
from tkinter import ttk

import pytest

import pyautoclick.i18n
from pyautoclick.core.limits import AUTO_CLICK_LIMIT
from pyautoclick.core.platform_capabilities import PlatformCapabilities
from pyautoclick.i18n import LANGUAGES
from pyautoclick.ui.constants import (
    STATUS_ELLIPSIS,
    TOOLTIP_DELAY_MS,
    TOOLTIP_PADX,
    TOOLTIP_WRAP,
    WINDOW_GEOMETRY,
    WINDOW_MIN_SIZE,
)
from pyautoclick.ui.status_bar import StatusBar
from pyautoclick.ui.widgets.tooltip import Tooltip

pytestmark = pytest.mark.gui

STATUS_KEYS = (
    "status_waiting",
    "status_clicking",
    "status_auto",
    "status_auto_armed",
    "status_auto_error",
    "status_hold_disabled",
    "status_capture",
)
LIMIT_COUNTER = f" ({AUTO_CLICK_LIMIT.hi}/{AUTO_CLICK_LIMIT.hi})"
LOCALES_DIR = Path(pyautoclick.i18n.__file__).parent / "locales"


def _at_minimum_size(app) -> None:
    width, height = WINDOW_MIN_SIZE
    app.root.deiconify()
    app.root.geometry(f"{width}x{height}+0+0")
    app.root.update()


def _bar_parts(bar) -> dict[str, object]:
    labels = [w for w in bar.winfo_children() if w is not bar.theme_btn]
    (counter,) = (w for w in labels if str(w.cget("textvariable")) == str(bar.count_var))
    (status,) = (w for w in labels if str(w.cget("font")))  # the only one with a font of its own
    (shortcuts,) = (w for w in labels if w not in (counter, status))
    return {
        "shortcuts": shortcuts,
        "counter": counter,
        "theme button": bar.theme_btn,
        "status": status,
    }


def _shown(widget) -> str:
    return str(widget.cget("text"))


def _descendants(widget):
    for child in widget.winfo_children():
        yield child
        yield from _descendants(child)


def _tooltips_shown_on(app, run_tk, widgets) -> list[tk.Label]:
    """Labels of the tooltips ``widgets`` show when the pointer rests on them."""
    widgets = list(widgets)
    # The real pointer out of the way: a tooltip opening under it would send
    # a <Leave> to the widget below, which hides that widget's tooltip.
    app.root.event_generate("<Motion>", warp=True, x=1900, y=1000)
    app.root.update()
    for widget in widgets:
        widget.event_generate("<Enter>")
    run_tk(app, TOOLTIP_DELAY_MS + 200)
    return [
        label
        for widget in widgets
        for top in widget.winfo_children()
        if top.winfo_class() == "Toplevel"
        for label in top.winfo_children()
    ]


def _tooltip_shown_on(app, run_tk, widget) -> list[str]:
    """Texts of the tooltips ``widget`` shows when the pointer rests on it."""
    return [_shown(label) for label in _tooltips_shown_on(app, run_tk, [widget])]


def _cut_or_overlapping(bar) -> list[str]:
    """Parts of the status bar that are not whole, and neighbours that overlap."""
    parts = _bar_parts(bar)
    problems = []
    for name, widget in parts.items():
        left, right = widget.winfo_x(), widget.winfo_x() + widget.winfo_width()
        if widget.winfo_width() < widget.winfo_reqwidth():
            problems.append(f"{name} cut: {widget.winfo_width()} of {widget.winfo_reqwidth()} px")
        if left < 0 or right > bar.winfo_width() or not widget.winfo_ismapped():
            problems.append(f"{name} outside the bar")
    in_order = sorted(parts.items(), key=lambda item: item[1].winfo_x())
    for (name, widget), (next_name, next_widget) in pairwise(in_order):
        if widget.winfo_x() + widget.winfo_width() > next_widget.winfo_x():
            problems.append(f"{name} overlaps {next_name}")
    return problems


class TestStatusBarAtMinimumWidth:
    @pytest.mark.parametrize("lang", LANGUAGES)
    def test_shortcuts_and_counter_stay_whole_for_every_status(self, make_app, lang):
        app = make_app({"language": lang})
        _at_minimum_size(app)
        bar = app.status_bar
        bar.set_count(12_345_678)
        problems = {}

        for key in STATUS_KEYS:
            bar.set_status(app._t(key) + (LIMIT_COUNTER if key == "status_auto" else ""))
            app.root.update_idletasks()
            if found := _cut_or_overlapping(bar):
                problems[key] = found

        assert "<ctrl>+<shift>+x" in bar.hotkey_status_var.get(), "the emergency stop is listed"
        assert _shown(_bar_parts(bar)["shortcuts"]) == bar.hotkey_status_var.get(), (
            f"{lang}: the default shortcuts are all listed"
        )
        assert problems == {}, f"{lang}: only the status text may be shortened"

    @pytest.mark.parametrize("lang", ["en", "fr", "ru", "ja", "ar"])
    def test_status_text_is_shortened_not_dropped(self, make_app, lang):
        app = make_app({"language": lang})
        _at_minimum_size(app)
        bar = app.status_bar
        status = _bar_parts(bar)["status"]
        whole = app._t("status_auto_error")
        bar.set_count(12_345_678)

        bar.set_status(whole)
        app.root.update_idletasks()
        shown = str(status.cget("text"))

        assert bar.status_var.get() == whole, "the whole text stays available"
        assert shown == whole or shown.endswith(STATUS_ELLIPSIS), "a cut text ends with an ellipsis"
        assert whole.startswith(shown.removesuffix(STATUS_ELLIPSIS)), "and is the beginning of it"
        assert len(shown) > len(STATUS_ELLIPSIS), "something of the status is still shown"

    def test_armed_start_keeps_the_emergency_stop_readable(self, make_app):
        """The state the review reported, through the real tick."""
        app = make_app({"language": "fr"})
        _at_minimum_size(app)
        app._pointer_over_window = lambda: True

        app.request_auto(True)
        app._refresh_state()
        app.root.update_idletasks()

        assert app.status_bar.status_var.get() == app._t("status_auto_armed"), (
            "precondition: the start is armed"
        )
        assert _cut_or_overlapping(app.status_bar) == [], "the shortcuts stay whole"

    def test_whole_status_comes_back_when_the_window_is_widened(self, make_app):
        app = make_app({"language": "fr"})
        _at_minimum_size(app)
        bar = app.status_bar
        status = _bar_parts(bar)["status"]
        whole = app._t("status_auto_armed")
        bar.set_status(whole)
        app.root.update_idletasks()
        at_minimum = str(status.cget("text"))

        app.root.geometry(f"{WINDOW_MIN_SIZE[0] + 400}x{WINDOW_MIN_SIZE[1]}+0+0")
        app.root.update()
        bar.set_status(whole)
        app.root.update_idletasks()

        assert at_minimum != whole, "precondition: the text did not fit the minimum width"
        assert str(status.cget("text")) == whole, "with room, the status is shown whole"

    def test_shortened_status_can_be_read_in_its_tooltip(self, make_app, run_tk):
        app = make_app({"language": "fr"})
        _at_minimum_size(app)
        app._pointer_over_window = lambda: True
        app.request_auto(True)
        app._refresh_state()
        status = _bar_parts(app.status_bar)["status"]
        whole = app._t("status_auto_armed")

        tips = _tooltip_shown_on(app, run_tk, status)

        assert _shown(status) != whole, "precondition: the status is shortened"
        assert tips == [whole], "hovering the shortened status shows it whole"

    def test_whole_status_has_no_tooltip(self, make_app, run_tk):
        app = make_app({"language": "en"})
        _at_minimum_size(app)
        status = _bar_parts(app.status_bar)["status"]

        tips = _tooltip_shown_on(app, run_tk, status)

        assert _shown(status) == app._t("status_waiting"), "precondition: the status is whole"
        assert tips == [], "a tooltip would only repeat what the bar already shows"


LONG_SHORTCUTS = {
    "three modifiers": ("<ctrl>+<alt>+<shift>+<f6>", "<ctrl>+<alt>+<shift>+<f7>"),
    "long key names": ("<ctrl>+<alt>+<shift>+<page_down>", "<ctrl>+<alt>+<shift>+<page_up>"),
}
LONG_STOP = "<ctrl>+<alt>+<shift>+<backspace>"
DEFAULT_WIDTH = int(WINDOW_GEOMETRY.split("x")[0])


class TestStatusBarWithLongShortcuts:
    """Three shortcuts of four keys each do not fit beside the counter, even
    in the default window: the first ones go, the emergency stop stays."""

    @pytest.mark.parametrize("lang", LANGUAGES)
    @pytest.mark.parametrize("shortcuts", sorted(LONG_SHORTCUTS))
    def test_counter_emergency_stop_and_start_of_status_stay(self, make_app, lang, shortcuts):
        toggle, hold = LONG_SHORTCUTS[shortcuts]
        app = make_app(
            {
                "language": lang,
                "hotkey_auto_toggle": toggle,
                "hotkey_auto_momentary": hold,
                "hotkey_panic": LONG_STOP,
            }
        )
        app.root.deiconify()
        bar = app.status_bar
        parts = _bar_parts(bar)
        bar.set_count(12_345_678)
        problems = {}

        for width in (WINDOW_MIN_SIZE[0], DEFAULT_WIDTH):
            app.root.geometry(f"{width}x{WINDOW_MIN_SIZE[1]}+0+0")
            app.root.update()
            for key in STATUS_KEYS:
                whole = app._t(key) + (LIMIT_COUNTER if key == "status_auto" else "")
                bar.set_status(whole)
                app.root.update_idletasks()
                found = _cut_or_overlapping(bar)
                status = _shown(parts["status"])
                if not _shown(parts["shortcuts"]).endswith(LONG_STOP):
                    found.append(f"emergency stop not whole in {_shown(parts['shortcuts'])!r}")
                if status != whole and not (
                    status.endswith(STATUS_ELLIPSIS) and len(status) > len(STATUS_ELLIPSIS)
                ):
                    found.append(f"status reduced to {status!r}")
                if found:
                    problems[f"{width} px, {key}"] = found

        assert problems == {}, f"{lang}, {shortcuts}: counter, emergency stop and status start stay"

    def test_report_of_the_review_at_the_default_size(self, make_app):
        """Three F-key shortcuts with three modifiers, auto mode running."""
        toggle, hold = LONG_SHORTCUTS["three modifiers"]
        stop = "<ctrl>+<alt>+<shift>+<f8>"
        app = make_app(
            {
                "language": "en",
                "hotkey_auto_toggle": toggle,
                "hotkey_auto_momentary": hold,
                "hotkey_panic": stop,
            }
        )
        app.root.deiconify()
        app.root.geometry(f"{WINDOW_GEOMETRY}+0+0")
        app.root.update()
        bar = app.status_bar
        parts = _bar_parts(bar)

        bar.set_count(1234)
        bar.set_status(app._t("status_auto"))
        app.root.update_idletasks()
        status = _shown(parts["status"])

        assert status.startswith("Auto"), f"the status is not reduced to an ellipsis: {status!r}"
        assert _cut_or_overlapping(bar) == [], "the click counter is whole"
        assert _shown(parts["shortcuts"]).endswith(stop), "the emergency stop is listed whole"

    def test_shortcuts_left_out_can_be_read_in_the_tooltip(self, make_app, run_tk):
        toggle, hold = LONG_SHORTCUTS["long key names"]
        app = make_app(
            {
                "language": "en",
                "hotkey_auto_toggle": toggle,
                "hotkey_auto_momentary": hold,
                "hotkey_panic": LONG_STOP,
            }
        )
        _at_minimum_size(app)
        shortcuts = _bar_parts(app.status_bar)["shortcuts"]

        tips = _tooltip_shown_on(app, run_tk, shortcuts)

        assert toggle not in _shown(shortcuts), "precondition: the first shortcut is left out"
        assert tips == [app.status_bar.hotkey_status_var.get()], "the tooltip lists them all"
        assert toggle in tips[0] and LONG_STOP in tips[0], "from the first to the emergency stop"

    def test_whole_list_of_shortcuts_has_no_tooltip(self, make_app, run_tk):
        app = make_app({"language": "en"})
        _at_minimum_size(app)
        shortcuts = _bar_parts(app.status_bar)["shortcuts"]

        tips = _tooltip_shown_on(app, run_tk, shortcuts)

        assert tips == [], "nothing is left out: nothing more to show"


@pytest.fixture
def lone_bar(make_app):
    """``lone_bar(width)``: a status bar in a window of its own, with the app's
    context. The app's tick refreshes only the app's own bar: here each refit
    has one cause."""

    def _make(width: int, **config):
        app = make_app({"language": "en", **config})
        window = tk.Toplevel(app.root)
        window.geometry(f"{width}x60+0+0")
        bar = StatusBar(window, app._make_context())
        bar.pack(side="bottom", fill="x")
        s = app.settings
        bar.set_hotkeys([s.hotkey_auto_toggle, s.hotkey_panic])
        app.root.update()
        return app, window, bar

    return _make


class TestStatusBarRefits:
    """Whatever changes the room: the status, the counter, the shortcuts, the
    width. The status is long enough to be shortened at each step, and the
    window wide enough for it to stay above its minimum width."""

    NARROW = 860
    WIDE = NARROW + 800

    @staticmethod
    def _long_status(app) -> str:
        return app._t("status_auto_armed") + " " + app._t("status_auto_error")

    def test_when_the_window_is_widened(self, lone_bar):
        app, window, bar = lone_bar(self.NARROW)
        status = _bar_parts(bar)["status"]
        whole = self._long_status(app)
        bar.set_status(whole)
        app.root.update_idletasks()
        when_narrow = _shown(status)

        window.geometry(f"{self.WIDE}x60+0+0")
        app.root.update()

        assert when_narrow != whole, "precondition: the text did not fit the narrow window"
        assert _shown(status) == whole, "with room, the status is shown whole at once"

    def test_when_the_window_is_narrowed(self, lone_bar):
        app, window, bar = lone_bar(self.WIDE)
        status = _bar_parts(bar)["status"]
        whole = self._long_status(app)
        bar.set_status(whole)
        app.root.update_idletasks()
        when_wide = _shown(status)

        window.geometry(f"{self.NARROW}x60+0+0")
        app.root.update()

        assert when_wide == whole, "precondition: the text fits the wide window"
        assert _shown(status).endswith(STATUS_ELLIPSIS), "the status gives way at once"
        assert _cut_or_overlapping(bar) == [], "and nothing is cut"

    def test_when_the_counter_grows(self, lone_bar):
        app, _, bar = lone_bar(self.NARROW)
        parts = _bar_parts(bar)
        bar.set_status(self._long_status(app))
        app.root.update_idletasks()
        before = _shown(parts["status"])

        bar.set_count(12_345_678)
        app.root.update_idletasks()

        assert len(_shown(parts["status"])) < len(before), "the status gives the counter its room"
        assert _shown(parts["shortcuts"]) == bar.hotkey_status_var.get(), "the shortcuts stay"
        assert _cut_or_overlapping(bar) == [], "the counter is whole"

    def test_when_the_shortcuts_change(self, lone_bar):
        app, _, bar = lone_bar(self.NARROW)
        parts = _bar_parts(bar)
        bar.set_status(self._long_status(app))
        app.root.update_idletasks()
        before = _shown(parts["status"])

        bar.set_hotkeys(["<ctrl>+<shift>+e", "<ctrl>+<alt>+m", "<ctrl>+<shift>+x"])
        app.root.update_idletasks()
        with_three = (_shown(parts["status"]), _shown(parts["shortcuts"]), _cut_or_overlapping(bar))
        bar.set_hotkeys([])
        app.root.update_idletasks()

        three = app._t("label_hotkeys", x="<ctrl>+<shift>+e | <ctrl>+<alt>+m | <ctrl>+<shift>+x")
        assert len(with_three[0]) < len(before), "the status gives the longer list its room"
        assert with_three[1:] == (three, []), "the three shortcuts are listed whole"
        assert len(_shown(parts["status"])) > len(before), "and takes the room of a list that went"
        assert _shown(parts["shortcuts"]) == "", "no shortcut, no list"


# The Shortcuts tab grows with the warning shown on some platforms.
PLATFORMS = {
    "x11": PlatformCapabilities("linux", "x11", True, True, []),
    "wayland": PlatformCapabilities(
        "linux", "wayland", False, False, ["wayland_hotkeys_blocked", "wayland_mouse_xwayland_only"]
    ),
    "macos": PlatformCapabilities("macos", "macos", True, True, ["macos_accessibility_required"]),
    "unknown": PlatformCapabilities("linux", "unknown", False, False, ["unknown_display_server"]),
}
# Room kept at the minimum size for the taller fonts of other systems.
FONT_MARGIN_PX = 12
LATIN_SCRIPT_LANGUAGES = ["en", "fr", "es", "pt", "de", "it"]


def _tab_row_width(app) -> int:
    """Width the tabs ask for: a notebook with the same tabs and empty panes."""
    probe = ttk.Notebook(app.root, style=str(app.notebook.cget("style")))
    for tab_id in app.notebook.tabs():
        probe.add(ttk.Frame(probe), text=app.notebook.tab(tab_id, "text"))
    probe.update_idletasks()
    width = probe.winfo_reqwidth()
    probe.destroy()
    return width


class TestEveryTabFitsTheMinimumWindow:
    @pytest.mark.parametrize("platform", sorted(PLATFORMS))
    def test_requested_size_of_each_tab_in_each_locale(self, make_app, platform):
        app = make_app({"language": LANGUAGES[0]}, capabilities=PLATFORMS[platform])
        # Without Xft, Tk draws Cyrillic, Chinese, Japanese, Arabic and Hebrew
        # with whatever X core font has the glyphs, far wider than any real
        # font and not the same from one run to the next: only the locales in
        # Latin script are measured there (CI and the binaries have Xft).
        scalable_fonts = app.root.tk.call("::tk::pkgconfig", "get", "fontsystem") != "x11"
        measured = LANGUAGES if scalable_fonts else LATIN_SCRIPT_LANGUAGES
        too_small = []
        checked = messages = 0

        for lang in measured:
            app._change_language(lang)
            # The Shortcuts tab at its tallest: with its longest message.
            app.tabs["HotkeysTab"]._on_capture_unavailable()
            messages += app.tabs["HotkeysTab"].error_var.get() == app._t("capture_unavailable")
            _at_minimum_size(app)
            for name, tab in app.tabs.items():
                app.notebook.select(tab)
                app.root.update()
                needs = (tab.winfo_reqwidth(), tab.winfo_reqheight() + FONT_MARGIN_PX)
                has = (tab.winfo_width(), tab.winfo_height())
                checked += 1
                if needs[0] > has[0] or needs[1] > has[1]:
                    too_small.append(f"{lang} {name}: needs {needs} (margin included), has {has}")
            row = _tab_row_width(app)
            if row > app.notebook.winfo_width():
                too_small.append(f"{lang}: the row of tabs needs {row} px")

        assert checked == len(measured) * 7, "every tab of every measured locale was measured"
        assert messages == len(measured), "each with the message of a failed capture shown"
        assert too_small == [], f"cut at the minimum size {WINDOW_MIN_SIZE}"

    def test_last_control_of_the_auto_tab_is_inside_the_window(self, make_app):
        """The control the review found cut off: the position cycling checkbox."""
        app = make_app({"language": "en"})
        _at_minimum_size(app)
        auto = app.tabs["AutoTab"]
        app.notebook.select(auto)
        app.root.update()
        last = max(auto.winfo_children(), key=lambda w: w.winfo_y())

        bottom = last.winfo_y() + last.winfo_height()

        assert str(last.cget("text")) == app._t("use_positions"), "the last control is the checkbox"
        assert bottom <= auto.winfo_height(), "it is entirely inside the tab"

    def test_window_cannot_be_made_smaller_than_the_minimum(self, make_app):
        app = make_app({"language": "en"})
        app.root.deiconify()

        app.root.geometry("300x200+0+0")
        app.root.update()

        assert (app.root.winfo_width(), app.root.winfo_height()) == WINDOW_MIN_SIZE, (
            "the window manager is told the minimum size"
        )

    def test_default_size_is_at_least_the_minimum(self):
        width, height = (int(n) for n in WINDOW_GEOMETRY.split("x"))

        assert width >= WINDOW_MIN_SIZE[0], "default width"
        assert height >= WINDOW_MIN_SIZE[1], "default height"


def _tooltip_texts(app) -> dict[str, str]:
    """Every text a tooltip can show: the ``*_tip`` keys and, in the status
    bar, the status texts."""
    keys = json.loads((LOCALES_DIR / "en.json").read_text(encoding="utf-8"))
    texts = {key: app._t(key) for key in keys if key.endswith("_tip")}
    texts.update({key: app._t(key) for key in STATUS_KEYS})
    texts["status_auto"] += LIMIT_COUNTER
    return texts


def _shown_tooltip_width(app, text: str) -> int:
    tooltip = Tooltip(app.root, text)
    tooltip._show()
    app.root.update_idletasks()
    width = tooltip.tip.winfo_reqwidth()
    tooltip._hide()
    return width


class TestTooltips:
    @pytest.mark.parametrize("lang", LANGUAGES)
    def test_no_tooltip_is_wider_than_the_minimum_window(self, make_app, lang):
        app = make_app({"language": lang})
        texts = _tooltip_texts(app)

        widths = {key: _shown_tooltip_width(app, text) for key, text in texts.items()}

        too_wide = {key: width for key, width in widths.items() if width > WINDOW_MIN_SIZE[0]}
        assert len(texts) > 15, "the tooltip texts of the locale were found"
        assert too_wide == {}, f"{lang}: tooltips wider than the minimum window"

    def test_long_line_wraps(self, make_app):
        app = make_app({"language": "en"})
        one_line = "A tooltip nobody broke into lines by hand. " * 12

        width = _shown_tooltip_width(app, one_line)

        assert width <= TOOLTIP_WRAP + 2 * (TOOLTIP_PADX + 1), "wrapped at the wrap width"
        assert width > TOOLTIP_WRAP // 2, "and still using that width"

    @pytest.mark.parametrize(("lang", "side"), [("en", "left"), ("fr", "left"), ("he", "right")])
    def test_lines_start_on_the_reading_side(self, make_app, run_tk, lang, side):
        app = make_app({"language": lang})
        app.root.deiconify()
        app.root.update()
        checkbox = next(
            w for w in app.tabs["HoldTab"].winfo_children() if w.winfo_class() == "TCheckbutton"
        )

        checkbox.event_generate("<Enter>")
        run_tk(app, TOOLTIP_DELAY_MS + 200)
        labels = [w for top in checkbox.winfo_children() for w in top.winfo_children()]

        assert [str(w.cget("text")) for w in labels] == [app._t("hold_enable_tip")], (
            "the tooltip of the checkbox is shown"
        )
        assert str(labels[0].cget("justify")) == side, f"{lang}: lines aligned on the {side}"

    @pytest.mark.parametrize(("lang", "side"), [("en", "left"), ("ar", "right"), ("he", "right")])
    def test_every_tooltip_of_the_tabs_starts_on_the_reading_side(
        self, make_app, run_tk, lang, side
    ):
        app = make_app({"language": lang})
        app.root.deiconify()
        app.root.update()
        widgets = [w for tab in app.tabs.values() for w in _descendants(tab)]
        one_per_tab = (
            "hold_enable_tip",
            "cps_tip",
            "interval_tip",
            "limit_tip",
            "use_positions_tip",
            "btn_add_delayed_tip",
            "hk_panic_tip",
        )

        labels = _tooltips_shown_on(app, run_tk, widgets)

        # The About tab shows addresses: one line each, left to right in any language.
        sides = {
            _shown(label): str(label.cget("justify"))
            for label in labels
            if not _shown(label).startswith("https://")
        }
        assert {app._t(key) for key in one_per_tab} <= set(sides), (
            "the tooltips of the tabs are shown"
        )
        assert {text for text, where in sides.items() if where != side} == set(), (
            f"{lang}: every translated tooltip has its lines aligned on the {side}"
        )

    @pytest.mark.parametrize(("lang", "side"), [("en", "left"), ("he", "right")])
    def test_every_tooltip_of_the_status_bar_starts_on_the_reading_side(
        self, lone_bar, run_tk, lang, side
    ):
        app, _, bar = lone_bar(WINDOW_MIN_SIZE[0], language=lang)
        bar.set_hotkeys(["<ctrl>+<alt>+<shift>+<page_down>"] * 3)
        bar.set_status(app._t("status_auto_armed") + " " + app._t("status_auto_error"))
        app.root.update_idletasks()

        labels = _tooltips_shown_on(app, run_tk, bar.winfo_children())

        sides = {_shown(label): str(label.cget("justify")) for label in labels}
        assert set(sides) == {
            app._t("theme_tip"),
            bar.status_var.get(),
            bar.hotkey_status_var.get(),
        }, "the theme button, the shortened status and the shortened list have a tooltip"
        assert set(sides.values()) == {side}, f"{lang}: lines aligned on the {side}"


class TestTestTabFollowsTheReadingDirection:
    @pytest.mark.parametrize(("lang", "corner"), [("en", "nw"), ("he", "ne"), ("ar", "ne")])
    def test_box_title_and_rows_start_on_the_reading_side(self, make_app, lang, corner):
        app = make_app({"language": lang})
        _at_minimum_size(app)
        tab = app.tabs["TestTab"]
        app.notebook.select(tab)
        app.root.update()
        box = next(w for w in tab.winfo_children() if w.winfo_class() == "TLabelframe")
        rows = box.grid_slaves()

        gap_left = min(w.winfo_x() for w in rows)
        gap_right = box.winfo_width() - max(w.winfo_x() + w.winfo_width() for w in rows)

        assert len(rows) == 8, "four labels and four values"
        assert str(box.cget("labelanchor")) == corner, f"{lang}: side of the box title"
        if corner == "ne":
            assert gap_right < gap_left, f"{lang}: the rows are against the right edge of the box"
        else:
            assert gap_left < gap_right, f"{lang}: the rows are against the left edge of the box"
