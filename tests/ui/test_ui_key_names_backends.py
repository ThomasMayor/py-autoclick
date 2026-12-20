"""Key names of the capture dialog against the *real* pynput backends.

The rest of the suite runs on the fake pynput from conftest, whose
``HotKey.parse`` accepts any ``<name>``. pynput's backends do not share one
``Key`` enum: X11 stops at ``f20``, macOS has no ``insert``, ``num_lock``,
``pause`` or ``print_screen``. The dialog refuses a combination the running
backend cannot parse; these tests check, without the fake, that the parser it
asks is the real one, that only the known gaps are refused, and that the
default shortcuts parse everywhere.

The tests marked ``integration`` start a Python process that imports the real
backend; the others read pynput's sources. Nothing is typed and no listener is
started on the real display.
"""

from __future__ import annotations

import ast
import dataclasses
import importlib.machinery
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from pyautoclick.persistence.settings import Settings
from pyautoclick.ui.widgets.capture_dialog import _KEYSYM_MAP, _MODIFIER_BITS

SUBPROCESS_TIMEOUT_S = 60

F21_TO_F24 = {f"<f{n}>" for n in range(21, 25)}
MACOS_ONLY_GAPS = {"<insert>", "<num_lock>", "<pause>", "<print_screen>"}
# Tokens of the dialog each backend has no key for: refused when recorded there.
KNOWN_GAPS = {
    "_xorg": F21_TO_F24,
    "_uinput": F21_TO_F24,
    "_win32": set(),
    "_darwin": F21_TO_F24 | MACOS_ONLY_GAPS,
}
RUNNING_BACKEND = {"win32": "_win32", "darwin": "_darwin"}.get(sys.platform, "_xorg")

NAMED_TOKENS = sorted(set(_KEYSYM_MAP.values()))
MODIFIER_TOKENS = sorted({token for bits in _MODIFIER_BITS.values() for _mask, token in bits})
DEFAULT_COMBOS = sorted(
    {
        getattr(Settings(), f.name)
        for f in dataclasses.fields(Settings)
        if f.name.startswith("hotkey_") and getattr(Settings(), f.name)
    }
)

PARSE = """
import json
import sys

from pyautoclick.core.hotkeys import parse_combo

values = json.loads(sys.argv[1])
print(json.dumps([parse_combo(value) is not None for value in values]))
"""


def _parsed_by_the_real_backend(values: list) -> list[bool]:
    """Whether each value parses as a combo, in a subprocess without the fake
    pynput. A value the parser raised on fails the test."""
    result = subprocess.run(
        [sys.executable, "-c", PARSE, json.dumps(values)],
        env=dict(os.environ),
        capture_output=True,
        text=True,
        timeout=SUBPROCESS_TIMEOUT_S,
        check=False,
    )
    no_display = "DisplayNameError" in result.stderr or "failed to acquire X connection" in (
        result.stderr
    )
    if result.returncode != 0 and sys.platform.startswith("linux") and no_display:
        pytest.skip("no X display for the real xorg backend (run under xvfb-run)")
    assert result.returncode == 0, f"parsing with the real pynput crashed:\n{result.stderr}"
    return json.loads(result.stdout)


def test_scan_sees_the_tokens_of_the_dialog() -> None:
    assert "<space>" in NAMED_TOKENS and "<f24>" in NAMED_TOKENS, "the dialog's key table is read"
    assert MODIFIER_TOKENS == ["<alt>", "<cmd>", "<ctrl>", "<shift>"], "and its modifier table"
    assert DEFAULT_COMBOS, "the default shortcuts are read from Settings"


@pytest.mark.integration
def test_only_the_known_gaps_are_refused_by_the_real_backend() -> None:
    tokens = NAMED_TOKENS + MODIFIER_TOKENS

    parsed = _parsed_by_the_real_backend(tokens)

    refused = {token for token, ok in zip(tokens, parsed, strict=True) if not ok}

    assert refused <= KNOWN_GAPS[RUNNING_BACKEND], (
        "a key the dialog names is unknown to this backend: it could never be recorded"
    )
    assert not refused & set(MODIFIER_TOKENS), "every modifier of the dialog must parse"


@pytest.mark.integration
def test_real_parser_refuses_what_the_fake_accepts() -> None:
    """``<f99>``, Tk's keysym names and any ``<text>`` are not pynput names on
    any backend."""
    parsed = _parsed_by_the_real_backend(
        [
            "<f99>",
            "<exclam>",
            "<ctrl>+<f99>",
            "<ctrl>+<ctrl>",
            "<ctrl>\n<alt>",
            "<../../etc/passwd>",
        ]
    )

    assert not any(parsed), "the dialog must ask the real parser, which refuses these"


@pytest.mark.integration
def test_real_parser_refuses_unusual_input_without_raising() -> None:
    """The input families of tests/core/test_combo_parser.py, on the real parser."""
    unusual = [
        None,
        "",
        "++",
        5,
        True,
        ["a"],
        ["<ctrl>", "x"],
        {"a": 1},
        "a+a",
        "ab",
        "e\u0301",
        "../../etc/passwd",
        "<ctrl>+$(reboot)",
    ]

    parsed = _parsed_by_the_real_backend(unusual)

    assert parsed == [False] * len(unusual), "each is refused, and none makes the parser raise"


@pytest.mark.integration
def test_real_parser_accepts_one_code_point_per_key() -> None:
    parsed = _parsed_by_the_real_backend(["+", "é", "<ctrl>+ش", "字", "👍", "\ud800"])

    assert all(parsed), f"a key is one character, in any script: {parsed}"


@pytest.mark.integration
def test_default_and_typical_combos_parse_on_the_real_backend() -> None:
    combos = [*DEFAULT_COMBOS, "<shift>+!", "<shift>++", "é", "<ctrl>+<alt>+<f12>", "<cmd>+<space>"]

    parsed = _parsed_by_the_real_backend(combos)

    refused = [combo for combo, ok in zip(combos, parsed, strict=True) if not ok]
    assert refused == [], "combos refused by the real backend"


def _key_members(backend: str) -> set[str]:
    spec = importlib.machinery.PathFinder.find_spec("pynput")
    assert spec is not None and spec.origin, "the real pynput must be installed"
    source = Path(spec.origin).parent / "keyboard" / f"{backend}.py"
    tree = ast.parse(source.read_text(encoding="utf-8"))
    cls = next(n for n in ast.walk(tree) if isinstance(n, ast.ClassDef) and n.name == "Key")
    targets = [t for node in cls.body if isinstance(node, ast.Assign) for t in node.targets]
    return {t.id for t in targets if isinstance(t, ast.Name)}


@pytest.mark.parametrize("backend", sorted(KNOWN_GAPS))
def test_dialog_tokens_missing_from_each_backend_are_the_known_gaps(backend: str) -> None:
    """Read from pynput's sources: only the running backend can be imported."""
    members = _key_members(backend)

    missing = {token for token in NAMED_TOKENS + MODIFIER_TOKENS if token[1:-1] not in members}

    assert missing == KNOWN_GAPS[backend], (
        f"pynput's {backend} backend: the keys the dialog must refuse there have changed"
    )


@pytest.mark.parametrize("backend", sorted(KNOWN_GAPS))
def test_default_shortcuts_use_names_every_backend_has(backend: str) -> None:
    members = _key_members(backend)
    names = {
        part[1:-1]
        for combo in DEFAULT_COMBOS
        for part in combo.split("+")
        if part.startswith("<") and part.endswith(">")
    }

    assert names, "the default shortcuts name at least one key"
    assert names <= members, f"a default shortcut names a key missing from pynput's {backend}"
