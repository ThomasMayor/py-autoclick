"""UI geometry, sizing and timing constants.

All magic numbers used by the UI layer live here so they can be tuned in one
place. Importing from this module is preferred over inlining numeric values.
"""

from __future__ import annotations

# ---- Window ----
# Width budget is the tab row in the longest-translation languages. With the
# About tab (7 tabs) Italian needs 830px and Russian 824px on Linux sv-ttk
# fonts; the minimum leaves 852px after NOTEBOOK_PADX, the default 912px,
# headroom for wider Windows/macOS fonts.
WINDOW_GEOMETRY = "940x460"
WINDOW_MIN_SIZE = (880, 400)

# ---- Generic spacing ----
TAB_PADDING = 20  # ttk.Frame padding inside each tab
ROW_PADY = 8  # vertical spacing between form rows
SECTION_PADY = 12  # extra vertical space before a new section
LABEL_GAP = 8  # between a label column and its fields
NOTEBOOK_PADX = 14
NOTEBOOK_PADY_TOP = 14
NOTEBOOK_STYLE = "TNotebook"
RTL_NOTEBOOK_STYLE = "Rtl.TNotebook"  # tabs aligned on the right edge
STATUS_BAR_PADDING = (14, 8)

# ---- Tooltip ----
TOOLTIP_DELAY_MS = 400
TOOLTIP_OFFSET = (20, 4)
TOOLTIP_PADX = 6
TOOLTIP_PADY = 3

# ---- Status bar ----
STATUS_BAR_LABEL_GAP = 20
STATUS_BAR_HOTKEY_GAP = 12
THEME_BUTTON_WIDTH = 3

# ---- Capture-hotkey dialog ----
CAPTURE_DIALOG_GEOMETRY = "340x130"
CAPTURE_DIALOG_PADDING = (10, 10)
# The dialog closes once the recorded key is up. A release followed by a press
# within the grace period is X11 auto-repeat of a held key.
CAPTURE_RELEASE_GRACE_MS = 50
# Some releases never arrive (macOS with Command). Longer than usual repeat delays.
CAPTURE_RELEASE_TIMEOUT_MS = 2500

# ---- Activity indicators ----
TITLE_ACTIVE_FORMAT = "● {status} — {app}"  # window title while clicking
# Wayland only: start an armed auto mode after this delay even if the pointer
# still seems to be over the window (XWayland stops tracking it outside).
ARMED_START_FALLBACK_MS = 3000
TRANSIENT_STATUS_MS = 3500  # e.g. "Capturing in 3s…", covers POSITION_CAPTURE_DELAY_MS

# ---- Numeric fields ----
# Value ranges come from pyautoclick.core.limits; only the UI-specific parts live here.
CPS_SLIDER_MAX = 50  # the spinbox next to it reaches limits.CPS.hi
CPS_SPINBOX_WIDTH = 5
AUTO_INTERVAL_STEP_MS = 10
AUTO_PRESS_STEP_MS = 5
AUTO_JITTER_STEP_MS = 5
AUTO_LIMIT_STEP = 10
HOLD_JITTER_STEP_MS = 5

# ---- Positions tab ----
POSITIONS_LISTBOX_HEIGHT = 4
POSITION_CAPTURE_DELAY_MS = 3000

# ---- About tab ----
ABOUT_TITLE_FONT = ("", 16, "bold")
ABOUT_HEADING_FONT = ("", 11, "bold")
ABOUT_LINE_PADY = 2
ABOUT_ITEM_GAP = 18  # horizontal space between items sharing a row
ABOUT_SEPARATOR_PADY = 8
# Initial wrap width, before the tab's first <Configure> gives the real one
ABOUT_INITIAL_WRAP = WINDOW_MIN_SIZE[0] - 2 * (NOTEBOOK_PADX + TAB_PADDING)

# ---- Hyperlinks ----
LINK_STYLE = "Link.TLabel"
LINK_FOCUS_STYLE = "Focus.Link.TLabel"
LINK_CURSOR = "hand2"
LINK_REOPEN_GUARD_MS = 1000  # ignores key auto-repeat and double activation

# ---- Rendering / refresh ----
TICK_INTERVAL_MS = 100  # status bar + cursor refresh cadence
TOPMOST_FLASH_MS = 150  # bring-to-front "topmost" pulse duration

# ---- Misc ----
THEME_DARK_GLYPH = "☀"  # shown in dark mode -> button toggles to light
THEME_LIGHT_GLYPH = "☾"  # shown in light mode -> button toggles to dark
HOTKEY_CLEAR_GLYPH = "✕"
