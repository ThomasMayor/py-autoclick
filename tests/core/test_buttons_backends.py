"""Button keys against the *real* pynput backends.

The rest of the suite runs on the fake pynput from conftest, whose Button
namespace has every member. These tests run in a subprocess without the fake,
so a key the real backend lacks fails here instead of crashing the app at
start-up (``Button.button8`` does not exist on Windows or macOS).

Nothing is clicked and no listener is started on the real display.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

from pyautoclick.core.buttons import ACTION_KEYS, TRIGGER_KEYS

SUBPROCESS_TIMEOUT_S = 60


def _run(code: str, **env: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", code],
        env={**os.environ, **env},
        capture_output=True,
        text=True,
        timeout=SUBPROCESS_TIMEOUT_S,
        check=False,
    )


RESOLVE = """
import json
from pyautoclick.core.buttons import ACTION_BUTTONS, ACTION_KEYS, TRIGGER_BUTTONS
actions = {k: str(ACTION_BUTTONS[k]) for k in ACTION_KEYS}
triggers = {k: str(TRIGGER_BUTTONS[k]) for k in TRIGGER_BUTTONS.available()}
print(json.dumps({"actions": actions, "triggers": triggers}))
"""


def test_engine_starts_with_a_minimal_button_vocabulary() -> None:
    """pynput's dummy backend has darwin's members: left, middle, right only."""
    code = """
from pyautoclick.core.buttons import TRIGGER_BUTTONS, effective_trigger
from pyautoclick.core.clicker import AutoClicker
c = AutoClicker()
key = effective_trigger("button8", "left", "left")
c.set_trigger(TRIGGER_BUTTONS[key])
# The dummy backend's listener thread dies at once (its run loop is not
# implemented) and prints a traceback. Wait for it: a daemon thread still
# writing to stderr at interpreter shutdown aborts the process on Python 3.11.
# Thread.join, not the listener's own join(), which then waits on a queue.
import threading
threading.Thread.join(c._mouse_listener, 10)
print(key, TRIGGER_BUTTONS.available())
"""
    result = _run(code, PYNPUT_BACKEND="dummy")

    assert result.returncode == 0, f"AutoClicker must start:\n{result.stderr}"
    assert result.stdout.split()[0] == "middle", "a missing side button falls back to middle"
    assert "button8" not in result.stdout, "unavailable side buttons must be hidden"


def test_every_key_resolves_on_the_real_backend() -> None:
    result = _run(RESOLVE)
    no_display = "DisplayNameError" in result.stderr or "failed to acquire X connection" in (
        result.stderr
    )
    if result.returncode != 0 and sys.platform.startswith("linux") and no_display:
        pytest.skip("no X display for the real xorg backend (run under xvfb-run)")

    assert result.returncode == 0, f"key resolution crashed:\n{result.stderr}"
    resolved = json.loads(result.stdout)
    assert sorted(resolved["actions"]) == sorted(ACTION_KEYS), "every action must resolve"
    triggers = list(resolved["triggers"])
    assert set(triggers) <= set(TRIGGER_KEYS), "only known trigger keys"
    assert {"middle", "right"} <= set(triggers), "every backend has middle and right"
    if sys.platform != "darwin":
        assert {"button8", "button9"} <= set(triggers), "side buttons exist on X11 and Windows"
