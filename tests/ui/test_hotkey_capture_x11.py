"""Hotkey capture against the real backends on X11, end to end.

The rest of the suite uses the fake pynput and key values typed by hand. This
test runs the real chain in a subprocess without the fake: XTest key presses,
the Tk capture dialog, the combo string, then the real pynput listener of
``HotkeyManager``. It checks what the unit tests cannot: that the combo the
dialog writes is one the real listener recognizes.

It types on the display, so it is a ``gui`` test (opt-in, only under
``xvfb-run``, see conftest), and ``linux_only`` (X11, XTest). A second part
switches the virtual display to the Swiss French layout; the test restores
the layout afterwards, even if the subprocess was killed.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

pytestmark = [pytest.mark.gui, pytest.mark.linux_only]

SUBPROCESS_TIMEOUT_S = 120

SCRIPT = r"""
import json
import subprocess
import threading
import tkinter as tk

from Xlib import X, XK, display
from Xlib.ext import xtest

from pyautoclick.core.hotkeys import HotkeyManager
from pyautoclick.ui.widgets.capture_dialog import capture_hotkey_dialog

WAIT_MS = 5000
WAIT_S = WAIT_MS / 1000
# Xvfb resets its keymap when its last client leaves: this connection holds it.
holder = display.Display()
lookup = holder
root = tk.Tk()
root.geometry("200x80+0+0")
results = {}


def keycode(name):
    code = lookup.keysym_to_keycode(XK.string_to_keysym(name))
    if not code:
        raise SystemExit(f"no keycode for {name}")
    return code


def send(name, down):
    xtest.fake_input(holder, X.KeyPress if down else X.KeyRelease, keycode(name))
    holder.sync()


def tap(*names):
    for name in names:
        send(name, True)
    for name in reversed(names):
        send(name, False)


def capture(*names, then=None):
    result = tk.StringVar(root, "")
    capture_hotkey_dialog(
        root,
        lambda combo: result.set(combo or "<cancelled>"),
        title="t",
        prompt="p",
        in_progress_tpl="{x}",
        unknown_tpl="{x}",
    )
    win = root.winfo_children()[-1]
    win.wait_visibility()
    win.focus_force()
    root.update()  # Tk's update syncs with the server: the focus is set before XTest
    tap(*names)
    if then:
        tap(*then)
    timer = root.after(WAIT_MS, lambda: result.set("<timeout>"))
    if not result.get():
        root.wait_variable(result)
    root.after_cancel(timer)
    return result.get()


class Hotkeys:
    def __init__(self, combos, watch=None):
        self.counts = dict.fromkeys(combos, 0)
        self.sentinel = threading.Event()
        self.watched = threading.Event()
        specs = [
            {"combo": c, "mode": "toggle", "on_press": lambda c=c: self._fire(c)} for c in combos
        ]
        specs.append({"combo": "<f12>", "mode": "toggle", "on_press": self.sentinel.set})
        if watch:
            specs.append({"combo": watch, "mode": "toggle", "on_press": self.watched.set})
        self.manager = HotkeyManager()
        self.invalid = self.manager.configure(specs)
        self.manager.listener.wait()
        # The record context starts a moment after wait(): probe until it sees keys.
        for _ in range(50):
            if self.flush(timeout=0.1):
                break
        else:
            raise SystemExit("the pynput listener never saw F12")

    def _fire(self, combo):
        self.counts[combo] += 1

    def flush(self, timeout=WAIT_S):
        # XRecord delivers in order: once F12 is seen, every earlier key was.
        self.sentinel.clear()
        tap("F12")
        return self.sentinel.wait(timeout)


try:
    shifted = capture("Shift_L", "1")
    panic = capture("Control_L", "Shift_L", "x")
    results["us"] = {"shift_1": shifted, "panic": panic}
    hk = Hotkeys([shifted, panic], watch="1")
    tap("Shift_L", "1")
    for name, down in (("Shift_L", True), ("1", True), ("Shift_L", False), ("1", False)):
        send(name, down)
    # Xvfb's autorepeat: a held key repeats as presses only, here at the
    # unshifted level ("1") once Shift is up. Wait for the first repeat.
    for name, down in (("Shift_L", True), ("1", True), ("Shift_L", False)):
        send(name, down)
    results["us"]["repeat_seen"] = hk.watched.wait(WAIT_S)
    send("1", False)
    tap("Shift_L")
    tap("Control_L", "Shift_L", "x")
    hk.flush()
    results["us"].update(invalid=hk.invalid, counts=hk.counts)
    hk.manager.stop()

    try:
        subprocess.run(["setxkbmap", "-layout", "ch", "-variant", "fr"], check=True)
    except (FileNotFoundError, subprocess.CalledProcessError):
        results["ch"] = "setxkbmap unavailable"
    else:
        lookup = display.Display()
        plus = capture("Shift_L", "1")
        eacute = capture("eacute")
        altgr = capture("ISO_Level3_Shift", "e", then=["F12"])
        results["ch"] = {"shift_1": plus, "eacute": eacute, "altgr_e": altgr}
        hk = Hotkeys([plus, eacute])
        tap("Shift_L", "1")
        tap("eacute")
        hk.flush()
        results["ch"].update(invalid=hk.invalid, counts=hk.counts)
        hk.manager.stop()
finally:
    root.destroy()
print(json.dumps(results))
"""


def _layout_restore_command() -> list[str] | None:
    """setxkbmap arguments that bring back the current layout (None without setxkbmap)."""
    try:
        query = subprocess.run(
            ["setxkbmap", "-query"], capture_output=True, text=True, check=True, timeout=10
        )
    except (FileNotFoundError, subprocess.CalledProcessError):
        return None
    fields = {
        k.strip(): v.strip()
        for k, v in (line.split(":", 1) for line in query.stdout.splitlines() if ":" in line)
    }
    command = ["setxkbmap", "-layout", fields.get("layout", "us")]
    return [*command, "-variant", fields["variant"]] if fields.get("variant") else command


def test_captured_combos_fire_on_the_real_listener() -> None:
    if not os.environ.get("DISPLAY"):
        pytest.fail("gui tests need the X display of xvfb-run", pytrace=False)
    restore = _layout_restore_command()
    try:
        result = subprocess.run(
            [sys.executable, "-c", SCRIPT],
            capture_output=True,
            text=True,
            timeout=SUBPROCESS_TIMEOUT_S,
            check=False,
        )
    finally:
        if restore:
            subprocess.run(restore, check=False, timeout=10)
    assert result.returncode == 0, f"the capture scenario crashed:\n{result.stderr}"
    out = json.loads(result.stdout.strip().splitlines()[-1])

    us = out["us"]
    assert us["shift_1"] == "<shift>+!", "Shift+1 on a US layout is captured as pynput sees it"
    assert us["panic"] == "<ctrl>+<shift>+x", "the default emergency stop is captured unchanged"
    assert us["invalid"] == [], "every captured combo parses with the real pynput"
    assert us["repeat_seen"], "the held 1 must repeat (Xvfb autorepeat)"
    assert us["counts"]["<shift>+!"] == 3, (
        "Shift+1 fires once per press (three), never on Shift alone, even after key repeats"
    )
    assert us["counts"]["<ctrl>+<shift>+x"] == 1, "the emergency stop fires on the real listener"

    ch = out["ch"]
    if ch == "setxkbmap unavailable":
        pytest.skip("setxkbmap missing: the Swiss layout part did not run")
    assert ch["shift_1"] == "<shift>++", "Swiss Shift+1 types +"
    assert ch["eacute"] == "é", "a named Latin-1 keysym is captured as its character"
    assert ch["altgr_e"] == "<f12>", "AltGr+e is refused (pynput reads e, not €)"
    assert ch["invalid"] == [], "<shift>++ and é parse with the real pynput"
    assert ch["counts"] == {"<shift>++": 1, "é": 1}, "both fire on the real listener"
