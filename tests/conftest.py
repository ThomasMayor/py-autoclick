"""Shared pytest fixtures + fake pynput injection for headless test runs.

Why the fake pynput?
--------------------
Pynput's xorg backend tries to acquire an X display at import time. On
machines without a display server (headless CI, containers, CLI tools
running over SSH), ``import pynput`` raises ``ImportError`` immediately.

Production code already keeps pynput out of import-time paths through the
``_ButtonMap`` lazy proxy in ``core/buttons.py`` and the ``core/timing.py``
extraction. But tests for ``core/clicker`` and ``core/hotkeys`` need to
exercise code that does ``from pynput import mouse`` / ``from pynput import
keyboard`` at module load.

The fake is **always** injected, whether or not the real pynput could load
(see CLAUDE.md pitfall #13): tests then behave the same with and without a
display. What the fake does not emulate is checked elsewhere:

- the real Button vocabulary of each backend: ``tests/core/test_buttons_backends.py``
  (subprocesses without the fake);
- listener threads and the key names X11 really sends:
  ``tests/ui/test_real_listeners_x11.py`` and ``tests/ui/test_hotkey_capture_x11.py``
  (real listeners under Xvfb, ``gui`` tests);
- the real input devices, permissions and event delivery on Windows and macOS:
  manual protocol in README "Testing".

What the fake emulates, and what it does not:

- ``mouse.Button``: the xorg names the code uses (left, middle, right,
  button8, button9); equality by name. Other backends' vocabularies are
  simulated in tests/core/test_buttons.py and checked for real in
  tests/core/test_buttons_backends.py.
- ``mouse.Controller``: records calls (MagicMock); never moves the pointer.
- ``mouse.Listener`` / ``keyboard.Listener``: no thread; ``_stopped`` records stop().
  Their ``stop()`` never fails, while the real one can (AttributeError on
  Python 3.14 right after ``start()``): the tests of that case make ``stop``
  raise on the listener instance (tests/core/test_clicker.py, test_hotkeys.py).
- ``keyboard.HotKey.parse``: pynput's grammar (``+`` right after a separator
  is the plus key, a key is one character or a ``<name>``; duplicates are
  rejected), returning lower-case strings. ``<name>`` is not checked against
  pynput's ``Key`` names.
- ``keyboard.Key``: only ``alt`` and ``shift``; ``keyboard.KeyCode.from_vk``: equal to the
  parsed ``<name>`` for Tab, Print and Pause (X11 keysyms), else a bare code.
  Only those three named keys and the bare codes carry a key code (``vk``):
  the real ``canonical()`` gives one to every named key but the modifiers
  (``<f7>``, ``<esc>``...), which are plain strings here.
- ``keyboard.Listener.canonical``: lower-cases and folds left/right modifiers
  (``<ctrl_l>`` -> ``<ctrl>``), like the real one, so a missing call is caught.
  Modifiers come back as ``keyboard.Key`` and one-character keys with a
  ``char`` attribute (``str`` subclasses here), other keys as plain strings,
  as the real one returns ``Key``, ``KeyCode(char=...)`` or ``KeyCode(vk=...)``.
  The real backends report a character at its shift level (``!`` for Shift+1
  on X11): tests pass those characters explicitly.
"""

from __future__ import annotations

import functools
import json
import os
import sys
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from unittest.mock import MagicMock, patch

import pytest

# ---------------------------------------------------------------------------
# Fake pynput injection (always)
# ---------------------------------------------------------------------------


def _install_fake_pynput() -> None:
    """Populate sys.modules with a minimal fake pynput package."""

    class _Btn:
        """Stand-in for ``pynput.mouse.Button``: comparable, hashable."""

        def __init__(self, name: str) -> None:
            self.name = name

        def __repr__(self) -> str:
            return f"Button.{self.name}"

        def __eq__(self, other: object) -> bool:
            return isinstance(other, _Btn) and self.name == other.name

        def __hash__(self) -> int:
            return hash(("FakeButton", self.name))

    class _ButtonNamespace:
        button8 = _Btn("button8")
        button9 = _Btn("button9")
        middle = _Btn("middle")
        right = _Btn("right")
        left = _Btn("left")

    class _Controller:
        """Mock ``pynput.mouse.Controller``."""

        def __init__(self) -> None:
            self.position: tuple[int, int] = (0, 0)
            self.click = MagicMock()
            self.press = MagicMock()
            self.release = MagicMock()

    class _MouseListener:
        """Mock ``pynput.mouse.Listener`` — does NOT spawn a real thread."""

        def __init__(self, on_click=None, **_kw) -> None:
            self.on_click = on_click
            self.daemon = False
            self._started = False
            self._stopped = False

        def start(self) -> None:
            self._started = True

        def stop(self) -> None:
            self._stopped = True

        def canonical(self, key):
            return key

    class _Key(str):
        """Stand-in for ``pynput.keyboard.Key``: what ``canonical()`` returns for a modifier.

        ``alt`` and ``shift`` are the only members: a name missing here raises, as a name
        missing from a real backend would (darwin has no ``pause``).
        tests/core/test_buttons_backends.py checks the names against every backend.
        """

    _Key.alt = _Key("<alt>")
    _Key.shift = _Key("<shift>")

    class _VkKey:
        """A key known by its code only: ``KeyCode.from_vk`` for an unnamed key."""

        char = None

        def __init__(self, vk: int) -> None:
            self.vk = vk

        def __repr__(self) -> str:
            return f"<{self.vk}>"

        def __eq__(self, other: object) -> bool:
            return isinstance(other, _VkKey) and self.vk == other.vk

        def __hash__(self) -> int:
            return hash(("FakeVk", self.vk))

    # X11 keysyms of the keys the fake names: the real ``HotKey.parse("<tab>")``
    # and ``canonical(Key.tab)`` both give ``KeyCode.from_vk`` of that keysym.
    # Like the real one, such a key carries its key code (``vk``).
    class _NamedVkKey(str):
        vk: int

    def _named(name: str, vk: int) -> _NamedVkKey:
        key = _NamedVkKey(name)
        key.vk = vk
        return key

    named_vks = {
        vk: _named(name, vk)
        for vk, name in {0xFF09: "<tab>", 0xFF61: "<print_screen>", 0xFF13: "<pause>"}.items()
    }

    class _KeyCode:
        @staticmethod
        def from_vk(vk: int):
            return named_vks.get(vk) or _VkKey(vk)

    class _CharKey(str):
        """Stand-in for ``KeyCode.from_char``: what ``canonical()`` returns for a character."""

        @property
        def char(self) -> str:
            return str(self)

    modifiers = {"<alt>", "<alt_gr>", "<cmd>", "<ctrl>", "<shift>"}

    class _HotKey:
        """Mock ``pynput.keyboard.HotKey`` — only ``parse`` is needed in tests."""

        @staticmethod
        def parse(combo: str):
            # Same splitting and validation as pynput's HotKey.parse, with
            # placeholder strings instead of Key/KeyCode objects.
            parts: list[str] = []
            start = 0
            for i, c in enumerate(combo):
                if c == "+" and i != start:
                    parts.append(combo[start:i])
                    start = i + 1
            if start == len(combo):
                raise ValueError(f"unparseable: {combo!r}")
            parts.append(combo[start:])
            keys = []
            for part in parts:
                if len(part) != 1 and not (len(part) > 2 and part[0] == "<" and part[-1] == ">"):
                    raise ValueError(f"unparseable: {part!r}")
                keys.append(part.lower())
            if len(keys) != len(set(keys)):
                raise ValueError(f"duplicate key: {combo!r}")
            return keys

    class _KeyboardListener:
        def __init__(self, on_press=None, on_release=None, **_kw) -> None:
            self.on_press = on_press
            self.on_release = on_release
            self._started = False
            self._stopped = False

        def start(self) -> None:
            self._started = True

        def stop(self) -> None:
            self._stopped = True

        def canonical(self, key):
            if not isinstance(key, str) or isinstance(key, _NamedVkKey):
                return key
            key = key.lower()
            for side in ("_l>", "_r>"):
                if key.endswith(side):
                    key = key[: -len(side)] + ">"
            if key in modifiers:
                return _Key(key)
            return _CharKey(key) if len(key) == 1 else key

    fake_mouse = ModuleType("pynput.mouse")
    fake_mouse.Button = _ButtonNamespace
    fake_mouse.Controller = _Controller
    fake_mouse.Listener = _MouseListener

    fake_keyboard = ModuleType("pynput.keyboard")
    fake_keyboard.HotKey = _HotKey
    fake_keyboard.Key = _Key
    fake_keyboard.KeyCode = _KeyCode
    fake_keyboard.Listener = _KeyboardListener

    fake_pynput = ModuleType("pynput")
    fake_pynput.mouse = fake_mouse
    fake_pynput.keyboard = fake_keyboard

    sys.modules["pynput"] = fake_pynput
    sys.modules["pynput.mouse"] = fake_mouse
    sys.modules["pynput.keyboard"] = fake_keyboard


# ALWAYS inject the fake pynput, regardless of whether the real one is
# installable. Rationale (learned the hard way — see CLAUDE.md §6 pitfall #13):
# - The real ``HotKey.parse("a")`` returns ``frozenset({KeyCode('a')})``,
#   not ``frozenset({"a"})``. Tests that push string keys via ``_on_press("a")``
#   produce hash mismatches and never fire callbacks under the real backend.
# - The real ``mouse.Listener.start()`` may abort on platforms without input
#   devices (CI runners on Windows / macOS without Accessibility) → SIGABRT.
# - We test PyAutoClick's logic, not pynput's. Real-backend checks run in
#   subprocesses (tests/core/test_buttons_backends.py).
_install_fake_pynput()


# ---------------------------------------------------------------------------
# gui tests: opt-in only
# ---------------------------------------------------------------------------

GUI_TESTS_ENV = "PYAUTOCLICK_GUI_TESTS"


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Skip ``gui`` tests unless explicitly enabled.

    They open windows, take the keyboard focus and warp the pointer: on a
    developer's real display they would act on the desktop session. Enable
    them only on a private virtual display:
    ``PYAUTOCLICK_GUI_TESTS=1 xvfb-run -a python3 -m pytest tests/``.
    """
    if os.environ.get(GUI_TESTS_ENV) == "1":
        return
    skip = pytest.mark.skip(reason=f"set {GUI_TESTS_ENV}=1 under xvfb-run to run gui tests")
    for item in items:
        if "gui" in item.keywords:
            item.add_marker(skip)


@functools.cache
def _display_problem() -> str:
    """Why Tk cannot open a window here; empty when it can. Asked once per run."""
    try:
        import tkinter
    except ImportError as exc:
        return f"tkinter cannot be imported: {exc}"
    try:
        root = tkinter.Tk()
    except tkinter.TclError as exc:
        return str(exc)
    root.destroy()
    return ""


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_setup(item: pytest.Item) -> None:
    """Fail an enabled ``gui`` test that has no display, before any fixture can skip it.

    Skipped, the tests of the whole UI layer would leave the run green
    without having run at all.
    """
    if "gui" not in item.keywords or os.environ.get(GUI_TESTS_ENV) != "1":
        return
    problem = _display_problem()
    if problem:
        pytest.fail(
            f"{GUI_TESTS_ENV}=1 but Tk has no usable display ({problem}): run under xvfb-run",
            pytrace=False,
        )


# ---------------------------------------------------------------------------
# tmp_config_dir / write_config fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def tmp_config_dir(tmp_path: Path) -> Iterator[Path]:
    """Patch CONFIG_DIR / CONFIG_FILE to a fresh temp dir for each test."""
    cfg_dir = tmp_path / "autoclicker"
    cfg_dir.mkdir()
    cfg_file = cfg_dir / "config.json"
    lock_file = cfg_dir / "app.lock"
    sock_file = cfg_dir / "app.sock"
    targets = [
        "pyautoclick.persistence.settings.CONFIG_DIR",
        "pyautoclick.persistence.settings.CONFIG_FILE",
        "pyautoclick.core.single_instance.CONFIG_DIR",
        "pyautoclick.core.single_instance.LOCK_FILE",
        "pyautoclick.core.single_instance.SOCKET_FILE",
    ]
    patches = []
    values = {
        "CONFIG_DIR": cfg_dir,
        "CONFIG_FILE": cfg_file,
        "LOCK_FILE": lock_file,
        "SOCKET_FILE": sock_file,
    }
    for tgt in targets:
        name = tgt.rsplit(".", 1)[1]
        patches.append(patch(tgt, values[name]))
    for p in patches:
        p.start()
    try:
        yield cfg_dir
    finally:
        for p in patches:
            p.stop()


@pytest.fixture
def write_config(tmp_config_dir: Path):
    """Helper to drop a JSON config into the temp dir."""
    cfg_file = tmp_config_dir / "config.json"

    def _write(data: dict) -> Path:
        cfg_file.write_text(json.dumps(data))
        return cfg_file

    return _write
