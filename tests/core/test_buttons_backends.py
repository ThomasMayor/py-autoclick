"""Button keys against the *real* pynput backends.

The rest of the suite runs on the fake pynput from conftest, whose Button
namespace has every member. These tests run in a subprocess without the fake,
so a key the real backend lacks fails here instead of crashing the app at
start-up (``Button.button8`` does not exist on Windows or macOS).

Nothing is clicked and no listener is started on the real display.
"""

from __future__ import annotations

import ast
import importlib.machinery
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from pyautoclick.core.buttons import ACTION_KEYS, TRIGGER_KEYS

SUBPROCESS_TIMEOUT_S = 60
REPO = Path(__file__).resolve().parents[2]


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


@pytest.mark.integration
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


@pytest.mark.integration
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


@pytest.mark.integration
def test_hotkey_module_imports_with_the_real_backend() -> None:
    result = _run("import pyautoclick.core.hotkeys")
    no_display = "DisplayNameError" in result.stderr or "failed to acquire X connection" in (
        result.stderr
    )
    if result.returncode != 0 and sys.platform.startswith("linux") and no_display:
        pytest.skip("no X display for the real xorg backend (run under xvfb-run)")

    assert result.returncode == 0, f"the hotkey module must import:\n{result.stderr}"


def _class_members(source: Path, class_name: str) -> set[str]:
    tree = ast.parse(source.read_text(encoding="utf-8"))
    cls = next(n for n in ast.walk(tree) if isinstance(n, ast.ClassDef) and n.name == class_name)
    targets = [t for node in cls.body if isinstance(node, ast.Assign) for t in node.targets]
    return {t.id for t in targets if isinstance(t, ast.Name)}


def _names_used(member_of: str) -> dict[str, list[str]]:
    """``{name: [files]}`` for every ``<member_of>.<name>`` written in the package."""
    used: dict[str, list[str]] = {}
    for path in sorted((REPO / "pyautoclick").rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Attribute):
                continue
            owner = node.value
            owner_name = (
                owner.attr if isinstance(owner, ast.Attribute) else getattr(owner, "id", "")
            )
            if owner_name == member_of:
                used.setdefault(node.attr, []).append(path.name)
    return used


@pytest.mark.parametrize("backend", ["_darwin", "_win32", "_xorg", "_uinput"])
def test_every_key_name_in_the_code_exists_on_each_backend(backend: str) -> None:
    """pynput's backends do not share one ``Key`` enum (darwin has no ``pause``
    or ``print_screen``). Read from pynput's sources: no backend but the
    running one can be imported here, and its ``dummy`` backend has every name."""
    spec = importlib.machinery.PathFinder.find_spec("pynput")
    assert spec is not None and spec.origin, "the real pynput must be installed"
    members = _class_members(Path(spec.origin).parent / "keyboard" / f"{backend}.py", "Key")
    used = _names_used("Key")

    missing = {name: files for name, files in used.items() if name not in members}

    assert "alt" in used, "the scan must see the names the hotkey module uses"
    assert missing == {}, f"Key members missing from pynput's {backend} backend"
