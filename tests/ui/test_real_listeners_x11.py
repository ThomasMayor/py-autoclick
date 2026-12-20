"""Stops that depend on thread timing, against the real pynput on X11.

The fake pynput has no threads: it cannot show a listener that falls behind a
slow window, nor the keysyms X11 really sends. These tests run the real app
with the real listeners in subprocesses and drive it with XTest input:

- hold mode stops when the trigger is released, even over the app's own
  controls at a high click rate;
- the emergency stop acts while the window is busy, even behind another
  shortcut;
- a key released under another name (Alt as Meta or Tab as ISO_Left_Tab while
  Shift is held, Shift as ISO_Next_Group with the layout-switch options) does
  not stay pressed;
- a hold-to-click shortcut held across a language change still stops;
- SIGINT, SIGTERM and SIGHUP release the button the engine holds;
- a second launch during the first one's start-up brings it forward.

They send real input to the display, so they are ``gui`` tests (opt-in, only
under ``xvfb-run``, see conftest) and ``linux_only`` (X11, XTest).
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import pytest

pytestmark = [pytest.mark.gui, pytest.mark.linux_only]

# python-xlib comes with pynput on Linux only.
display = pytest.importorskip("Xlib.display")

SUBPROCESS_TIMEOUT_S = 120
WAIT_S = 20.0
POLL_S = 0.05

APP_SCRIPT = r"""
import json
import os
import subprocess
import threading
import time
import tkinter as tk
from pathlib import Path

from Xlib import X, XK, display
from Xlib.ext import xtest

config_dir = Path(os.environ["XDG_CONFIG_HOME"]) / "autoclicker"
config_dir.mkdir(parents=True)
(config_dir / "config.json").write_text(
    json.dumps({"language": "en", "cps": 200, "trigger": "button8", "notify_enabled": False})
)

from pyautoclick.ui.app import App

WAIT_S = 20.0
BUSY_WAIT_S = 3.0
server = display.Display()
screen = server.screen()
OUTSIDE = (screen.width_in_pixels - 5, screen.height_in_pixels - 5)
results = {}
root = tk.Tk()
app = App(root)
root.geometry("+0+0")
clicker = app.clicker
sentinel = threading.Event()


def run_for(ms):
    root.after(ms, root.quit)
    root.mainloop()


def wait_until(condition, what, timeout=WAIT_S):
    # The app's threads post to the Tk thread: wait with the main loop running.
    deadline = time.monotonic() + timeout
    seen = []

    def poll():
        # The answer is what this poll saw: asked again after the loop, the
        # condition may already have changed on another thread.
        if condition():
            seen.append(True)
        if seen or time.monotonic() > deadline:
            root.quit()
        else:
            root.after(10, poll)

    root.after(0, poll)
    root.mainloop()
    return bool(seen)


def must(condition, what):
    if not wait_until(condition, what):
        raise SystemExit(f"timeout: {what}")


def wait_with_tk_blocked(condition, timeout):
    pause = threading.Event()
    deadline = time.monotonic() + timeout
    while not condition() and time.monotonic() < deadline:
        pause.wait(0.01)
    return condition()


def key(name, down):
    code = server.keysym_to_keycode(XK.string_to_keysym(name))
    xtest.fake_input(server, X.KeyPress if down else X.KeyRelease, code)
    server.sync()


def tap(*names):
    for name in names:
        key(name, True)
    for name in reversed(names):
        key(name, False)


def button(number, down):
    xtest.fake_input(server, X.ButtonPress if down else X.ButtonRelease, number)
    server.sync()


def move(x, y):
    xtest.fake_input(server, X.MotionNotify, x=x, y=y)
    server.sync()


def hotkeys(toggle="", momentary=""):
    app.hotkey_manager.configure(
        [
            {"combo": toggle, "mode": "toggle", "on_press": app._hk_toggle_auto},
            {
                "combo": momentary,
                "mode": "momentary",
                "on_press": app._hk_momentary_press,
                "on_release": app._hk_momentary_release,
            },
            {"combo": "<ctrl>+<shift>+x", "mode": "toggle", "on_press": app._hk_panic},
            {"combo": "<f12>", "mode": "toggle", "on_press": sentinel.set},
        ]
    )
    app.hotkey_manager.listener.wait()
    # The record context starts a moment after wait(): probe until it sees keys.
    for _ in range(100):
        sentinel.clear()
        tap("F12")
        if wait_until(sentinel.is_set, "F12", timeout=0.2):
            return
    raise SystemExit("the keyboard listener never saw F12")


def flush():
    # XRecord delivers in order: once F12 is seen, every earlier key was handled.
    sentinel.clear()
    tap("F12")
    must(sentinel.is_set, "the sentinel key")
    # An idle app polls its queue every 100 ms; Tk runs timers in due order, so
    # a task posted before this point has run when this wait ends.
    run_for(250)


def mouse_listener_ready():
    side = app.tabs["TestTab"].button_var
    for _ in range(100):
        button(9, True)
        button(9, False)
        if wait_until(lambda: "9" in side.get(), "button 9", timeout=0.2):
            return
    raise SystemExit("the mouse listener never saw button 9")


try:
    root.update()
    move(*OUTSIDE)
    mouse_listener_ready()

    # 1. Hold at 200 clicks per second over a control whose command is slow.
    theme = app.status_bar.theme_btn
    move(theme.winfo_rootx() + theme.winfo_width() // 2, theme.winfo_rooty() + theme.winfo_height() // 2)
    run_for(100)
    button(8, True)
    must(clicker.holding.is_set, "hold mode start")
    run_for(500)
    button(8, False)
    results["hold_stops_over_own_control"] = wait_until(
        lambda: not clicker.holding.is_set(), "hold stop", timeout=BUSY_WAIT_S
    )
    move(*OUTSIDE)
    clicker.panic_stop()
    run_for(300)

    # 2. Window busy; the toggle shortcut is pressed first, then the emergency stop.
    hotkeys(toggle="<ctrl>+<shift>+e")
    button(8, True)
    must(clicker.holding.is_set, "hold mode start outside the window")

    def busy():
        tap("Control_L", "Shift_L", "e")
        tap("Control_L", "Shift_L", "x")
        results["panic_acts_while_the_window_is_busy"] = wait_with_tk_blocked(
            lambda: not clicker.holding.is_set(), BUSY_WAIT_S
        )

    root.after(0, busy)
    run_for(50)
    button(8, False)
    flush()
    app.request_auto(False)

    # 3. Alt down, Shift down, Alt up (reported as Meta_L), Shift up.
    hotkeys(toggle="<alt>+k")
    key("Alt_L", True)
    key("Shift_L", True)
    key("Alt_L", False)
    key("Shift_L", False)
    flush()
    results["keys_left_pressed_after_alt_shift"] = sorted(map(str, app.hotkey_manager.pressed))
    tap("k")
    flush()
    results["k_alone_fires_alt_k"] = clicker.auto_running.is_set()
    app.request_auto(False)

    hotkeys(toggle="<shift>+<alt>+k")
    key("Shift_L", True)
    key("Alt_L", True)
    tap("k")
    key("Alt_L", False)
    key("Shift_L", False)
    flush()
    results["shift_then_alt_then_k_fires"] = clicker.auto_running.is_set()
    app.request_auto(False)

    # Tab down, Shift down, Tab up (reported as ISO_Left_Tab), Shift up.
    hotkeys(toggle="<ctrl>+<tab>")
    key("Tab", True)
    key("Shift_L", True)
    key("Tab", False)
    key("Shift_L", False)
    flush()
    results["keys_left_pressed_after_tab_shift"] = sorted(map(str, app.hotkey_manager.pressed))
    tap("Control_L")
    flush()
    results["ctrl_alone_fires_ctrl_tab"] = clicker.auto_running.is_set()
    app.request_auto(False)

    hotkeys(toggle="<shift>+<tab>")
    tap("Shift_L", "Tab")
    flush()
    results["shift_tab_fires"] = clicker.auto_running.is_set()
    app.request_auto(False)

    # 4. Hold-to-click shortcut held across a language change.
    hotkeys(momentary="<ctrl>+<f7>")
    key("Control_L", True)
    key("F7", True)
    must(clicker.auto_running.is_set, "hold-to-click start")
    app._change_language("fr")
    run_for(100)
    key("F7", False)
    key("Control_L", False)
    results["hold_to_click_stops_after_a_language_change"] = wait_until(
        lambda: not clicker.auto_running.is_set(), "hold-to-click stop", timeout=BUSY_WAIT_S
    )

    # 5. A hold-to-click key that types a character, held while Shift is tapped:
    # the binding is released, then pressed again by the key repeat.
    hotkeys(momentary="h")
    key("h", True)
    must(clicker.auto_running.is_set, "hold-to-click start on h")
    resumed = []
    for _ in range(8):
        stops_before = clicker.auto_generation
        tap("Shift_L")
        # The Shift release ends the hold (the generation moves), then the
        # repeat of h starts it again: wait for both, in that order.
        must(lambda: clicker.auto_generation != stops_before, "the release of the hold")
        resumed.append(wait_until(clicker.auto_running.is_set, "resume", timeout=BUSY_WAIT_S))
    key("h", False)
    results["hold_to_click_resumes_after_each_shift_tap"] = resumed
    must(lambda: not clicker.auto_running.is_set(), "hold-to-click stop on h")

    # 6. Layout-switch option: every Shift release is reported as ISO_Next_Group.
    try:
        subprocess.run(
            ["setxkbmap", "-layout", "us,fr", "-option", "grp:alt_shift_toggle"], check=True
        )
    except (FileNotFoundError, subprocess.CalledProcessError):
        results["layout_switch_option"] = "setxkbmap unavailable"
    else:
        server = display.Display()  # a fresh connection reads the new keymap
        hotkeys(toggle="<ctrl>+<shift>+e")
        tap("Shift_L")
        flush()
        tap("Control_L", "e")
        flush()
        without_shift = clicker.auto_running.is_set()
        app.request_auto(False)
        tap("Control_L", "Shift_L", "e")
        flush()
        with_shift = clicker.auto_running.is_set()
        app.request_auto(False)
        # The switch itself, Shift first: Alt is pressed as ISO_Next_Group, the
        # name Shift is then released under.
        for name, down in (("Shift_L", True), ("Alt_L", True), ("Shift_L", False), ("Alt_L", False)):
            key(name, down)
        flush()
        tap("Control_L", "e")
        flush()
        after_the_switch = clicker.auto_running.is_set()
        app.request_auto(False)
        # "Both Shift keys together enable Caps Lock": Shift is released as Caps_Lock.
        subprocess.run(
            ["setxkbmap", "-layout", "us", "-option", "", "-option", "shift:both_capslock"],
            check=True,
        )
        server = display.Display()
        hotkeys(toggle="<ctrl>+<shift>+e")
        tap("Shift_L")
        flush()
        tap("Control_L", "e")
        flush()
        results["layout_switch_option"] = {
            "ctrl_e_without_shift_fires": without_shift,
            "ctrl_shift_e_fires": with_shift,
            "ctrl_e_after_the_switch_fires": after_the_switch,
            "ctrl_e_after_shift_released_as_caps_lock_fires": clicker.auto_running.is_set(),
        }
        app.request_auto(False)
finally:
    for name in ("F7", "h", "Tab", "Control_L", "Shift_L", "Alt_L"):
        key(name, False)
    button(8, False)
    app._on_close()
print(json.dumps(results))
"""


@pytest.fixture(scope="module", autouse=True)
def x_server():
    """One X connection for the whole module: Xvfb resets (keymap included, and
    refusing clients meanwhile) each time its last client leaves."""
    if not os.environ.get("DISPLAY"):
        pytest.fail("gui tests need the X display of xvfb-run", pytrace=False)
    from Xlib import display

    server = display.Display()
    yield server
    server.close()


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
    # An empty -option first: setxkbmap adds options to the current ones.
    command = ["setxkbmap", "-option", "", "-layout", fields.get("layout", "us")]
    if fields.get("variant"):
        command += ["-variant", fields["variant"]]
    for option in filter(None, fields.get("options", "").split(",")):
        command += ["-option", option]
    return command


def test_stops_reach_the_engine_whatever_the_window_does(tmp_path: Path) -> None:
    restore = _layout_restore_command()
    try:
        result = subprocess.run(
            [sys.executable, "-c", APP_SCRIPT],
            env={**os.environ, "XDG_CONFIG_HOME": str(tmp_path / "config")},
            capture_output=True,
            text=True,
            timeout=SUBPROCESS_TIMEOUT_S,
            check=False,
        )
    finally:
        if restore:
            subprocess.run(restore, check=False, timeout=10)

    assert result.returncode == 0, f"the scenario crashed:\n{result.stderr}"
    out = json.loads(result.stdout.strip().splitlines()[-1])
    assert out["hold_stops_over_own_control"], (
        "releasing the trigger must stop hold mode, even while its clicks keep the window busy"
    )
    assert out["panic_acts_while_the_window_is_busy"], (
        "the emergency stop must not wait behind the toggle shortcut"
    )
    assert out["keys_left_pressed_after_alt_shift"] == [], "Alt released as Meta is released"
    assert out["k_alone_fires_alt_k"] is False, "k alone must not fire <alt>+k"
    assert out["shift_then_alt_then_k_fires"], "Shift, Alt, k fires <shift>+<alt>+k"
    assert out["keys_left_pressed_after_tab_shift"] == [], (
        "Tab released as ISO_Left_Tab is released"
    )
    assert out["ctrl_alone_fires_ctrl_tab"] is False, "Ctrl alone must not fire <ctrl>+<tab>"
    assert out["shift_tab_fires"], "Shift+Tab fires <shift>+<tab>, as the capture dialog records it"
    assert out["hold_to_click_stops_after_a_language_change"], (
        "releasing the hold-to-click shortcut must stop auto mode after a language change"
    )
    assert out["hold_to_click_resumes_after_each_shift_tap"] == [True] * 8, (
        "a hold-to-click key still held must go on clicking after a modifier tap"
    )
    switching = out["layout_switch_option"]
    if switching == "setxkbmap unavailable":
        pytest.skip("setxkbmap missing: the layout-switch part did not run")
    assert switching["ctrl_e_without_shift_fires"] is False, (
        "Shift released as ISO_Next_Group must not stay pressed: Ctrl+E is not Ctrl+Shift+E"
    )
    assert switching["ctrl_shift_e_fires"], "the default shortcut still works on such a layout"
    assert switching["ctrl_e_after_the_switch_fires"] is False, (
        "Shift, Alt, Shift up, Alt up: Shift released under the name Alt was pressed with "
        "must not stay pressed"
    )
    assert switching["ctrl_e_after_shift_released_as_caps_lock_fires"] is False, (
        "shift:both_capslock: Shift released as Caps_Lock must not stay pressed"
    )


def _wait(condition, timeout: float = WAIT_S) -> bool:
    pause = threading.Event()
    deadline = time.monotonic() + timeout
    while not condition() and time.monotonic() < deadline:
        pause.wait(POLL_S)
    return bool(condition())


@pytest.mark.parametrize("signal_name", ["SIGINT", "SIGTERM", "SIGHUP"])
def test_signal_releases_the_button_held_by_auto_mode(
    tmp_path: Path, signal_name: str, x_server
) -> None:
    """SIGHUP is what a closed terminal sends; the default action would kill
    the app during a click and leave the button down in the X server."""
    from Xlib import XK, X
    from Xlib.ext import xtest

    config_dir = tmp_path / "config" / "autoclicker"
    config_dir.mkdir(parents=True)
    (config_dir / "config.json").write_text(
        json.dumps(
            {
                "language": "en",
                "notify_enabled": False,
                "auto_press_ms": 60_000,
                "hotkey_auto_momentary": "<f7>",
            }
        )
    )
    server = x_server
    screen = server.screen()
    f7 = server.keysym_to_keycode(XK.string_to_keysym("F7"))

    def left_button_down() -> bool:
        return bool(screen.root.query_pointer().mask & X.Button1Mask)

    xtest.fake_input(
        server, X.MotionNotify, x=screen.width_in_pixels - 5, y=screen.height_in_pixels - 5
    )
    server.sync()
    app = subprocess.Popen(
        [sys.executable, "-m", "pyautoclick"],
        env={**os.environ, "XDG_CONFIG_HOME": str(tmp_path / "config")},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        # Held, not tapped: key repeat reaches the listener whenever it becomes ready.
        xtest.fake_input(server, X.KeyPress, f7)
        server.sync()
        held = _wait(left_button_down)
        app.send_signal(getattr(signal, signal_name))
        try:
            exit_code = app.wait(timeout=WAIT_S)
        except subprocess.TimeoutExpired:
            exit_code = None
        released = _wait(lambda: not left_button_down(), timeout=5)
    finally:
        if app.poll() is None:
            app.kill()
            app.wait()
        xtest.fake_input(server, X.KeyRelease, f7)
        xtest.fake_input(server, X.ButtonRelease, 1)
        server.sync()

    assert held, "precondition: auto mode holds the left button during its long click"
    assert exit_code == 0, f"{signal_name} must shut the app down cleanly"
    assert released, f"{signal_name} must not leave the left button down"


def test_second_launch_during_start_up_brings_the_first_forward(tmp_path: Path) -> None:
    """The first instance holds the lock before its focus server listens: the
    second launch used to give up at once and show "already running"."""
    # A short path: the focus channel is a Unix socket in the config directory,
    # and such a path is limited to about 100 bytes (pytest's tmp_path can be longer).
    with tempfile.TemporaryDirectory(prefix="pac", dir="/tmp") as short:
        config_dir = Path(short) / "autoclicker"
        config_dir.mkdir()
        (config_dir / "config.json").write_text(
            json.dumps({"language": "en", "notify_enabled": False})
        )
        env = {**os.environ, "XDG_CONFIG_HOME": short}
        command = [sys.executable, "-m", "pyautoclick"]
        quiet = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
        server = display.Display()

        def focus() -> int:
            # A window, or the constant that stands for "follows the pointer".
            holder = server.get_input_focus().focus
            return holder if isinstance(holder, int) else holder.id

        focus_before = focus()
        first = subprocess.Popen(command, env=env, **quiet)
        started = [first]
        try:
            locked = _wait((config_dir / "app.lock").exists)
            second = subprocess.Popen(command, env=env, **quiet)
            started.append(second)
            try:
                second_exit = second.wait(timeout=WAIT_S)
            except subprocess.TimeoutExpired:
                second_exit = None
            first_alive = first.poll() is None
            focus_taken = _wait(lambda: focus() != focus_before)
        finally:
            server.close()
            for process in reversed(started):
                if process.poll() is None:
                    process.terminate()
                process.wait(timeout=WAIT_S)
        log = (config_dir / "pyautoclick.log").read_text(encoding="utf-8")

    assert locked, "precondition: the first instance took the lock"
    assert second_exit == 0, f"the second launch must end by itself, without a dialog:\n{log}"
    assert first_alive, "the first instance keeps running"
    assert "focus request delivered" in log, "the second launch reached the first"
    assert focus_taken, "the first window takes the focus when the second launch asks"
    assert "unreachable" not in log, "a starting instance is not a zombie"
