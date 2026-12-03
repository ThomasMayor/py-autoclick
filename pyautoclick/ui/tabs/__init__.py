"""Tab registry. Order here = order in the notebook."""

from pyautoclick.ui.tabs.about import AboutTab
from pyautoclick.ui.tabs.auto import AutoTab
from pyautoclick.ui.tabs.hold import HoldTab
from pyautoclick.ui.tabs.hotkeys import HotkeysTab
from pyautoclick.ui.tabs.positions import PositionsTab
from pyautoclick.ui.tabs.settings import SettingsTab
from pyautoclick.ui.tabs.test import TestTab

ALL_TABS = [HoldTab, AutoTab, PositionsTab, HotkeysTab, SettingsTab, TestTab, AboutTab]

__all__ = [
    "ALL_TABS",
    "AboutTab",
    "AutoTab",
    "HoldTab",
    "HotkeysTab",
    "PositionsTab",
    "SettingsTab",
    "TestTab",
]
