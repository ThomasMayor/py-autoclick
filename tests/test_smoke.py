"""Cross-platform smoke tests.

These tests must pass on every supported OS / Python version. They guarantee
that:
- The package imports cleanly on a fresh CI runner (no display, no config).
- The i18n locale files are all loadable and have key parity with English.
- Settings.load() falls back to defaults when no config exists.
- The test run itself behaves as documented: a run of a few files succeeds
  and writes no report, a run that asks for coverage is held to the 80 % gate
  (and CI asks for it), and ``gui`` tests that were asked for cannot be skipped
  for want of a display.

Crucially they do NOT carry the ``linux_only`` marker, so the Win/macOS CI
runs (which filter that marker out) still have something to execute.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from importlib import resources
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
CI_WORKFLOW = REPO / ".github" / "workflows" / "ci.yml"
NESTED_RUN_TIMEOUT_S = 120


def _nested_pytest(*args: str, cwd: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    """Run pytest on this project in a child process, with the project's own options.

    The child runs from another directory, where reports would be written: the
    project is put on its import path in case it is not installed.
    """
    options = ["--rootdir", str(REPO), "-c", str(REPO / "pyproject.toml"), "-q"]
    import_path = os.pathsep.join(filter(None, [str(REPO), env.get("PYTHONPATH", "")]))
    return subprocess.run(
        [sys.executable, "-m", "pytest", *options, "-p", "no:cacheprovider", *args],
        cwd=cwd,
        env={**env, "PYTHONPATH": import_path},
        capture_output=True,
        text=True,
        timeout=NESTED_RUN_TIMEOUT_S,
        check=False,
    )


def test_package_imports() -> None:
    import pyautoclick
    import pyautoclick.core.buttons
    import pyautoclick.i18n
    import pyautoclick.persistence.settings

    assert pyautoclick.__version__, "the package must expose its version"


def test_languages_list_matches_locale_files() -> None:
    from pyautoclick.i18n import LANGUAGES

    locale_dir = resources.files("pyautoclick.i18n.locales")
    for code in LANGUAGES:
        path = locale_dir.joinpath(f"{code}.json")
        assert path.is_file(), f"missing locale file for {code!r}"


def test_locale_key_parity_with_english() -> None:
    """Every locale must define exactly the same keys as en.json."""
    from pyautoclick.i18n import LANGUAGES

    locale_dir = resources.files("pyautoclick.i18n.locales")
    en = json.loads(locale_dir.joinpath("en.json").read_text(encoding="utf-8"))
    en_keys = set(en.keys()) - {"_meta"}

    for code in LANGUAGES:
        if code == "en":
            continue
        data = json.loads(locale_dir.joinpath(f"{code}.json").read_text(encoding="utf-8"))
        keys = set(data.keys()) - {"_meta"}
        missing = en_keys - keys
        extra = keys - en_keys
        assert not missing, f"{code}: missing keys {sorted(missing)}"
        assert not extra, f"{code}: extra keys {sorted(extra)}"


def test_locale_placeholder_parity_with_english() -> None:
    """Every translation must use exactly the placeholders of en.json.

    Covers plain ``{name}`` fields and ICU plural arguments (``{n, plural, ...}``),
    so dropping a whole plural block is caught too.
    """
    from pyautoclick.i18n import LANGUAGES

    placeholder = re.compile(r"\{(\w+)(?:\}|,\s*plural\b)")
    locale_dir = resources.files("pyautoclick.i18n.locales")
    en = json.loads(locale_dir.joinpath("en.json").read_text(encoding="utf-8"))
    en.pop("_meta", None)

    for code in LANGUAGES:
        data = json.loads(locale_dir.joinpath(f"{code}.json").read_text(encoding="utf-8"))
        for key, template in en.items():
            expected = set(placeholder.findall(template))
            actual = set(placeholder.findall(data[key]))
            assert actual == expected, f"{code}.{key}: placeholders {actual} != {expected}"


def test_translation_basic_lookup() -> None:
    from pyautoclick.i18n import t

    assert t("app_title", "en") == "Auto-clicker", "English text expected for en"
    for lang in ("fr", "es", "ar", "he", "zh"):
        assert t("app_title", lang) not in ("", "app_title"), f"{lang}: a known key gives a text"


def test_translation_plural_dispatch() -> None:
    from pyautoclick.i18n import t

    one = t("label_clicks", "en", n=1)
    many = t("label_clicks", "en", n=42)
    assert "Click" in one and "1" in one, "the singular form names one click"
    assert "Click" in many and "42" in many, "the plural form names 42 clicks"
    assert one != many, "1 and 42 must not render the same text"


def test_rtl_detection() -> None:
    from pyautoclick.i18n import is_rtl

    assert is_rtl("ar") is True, "Arabic is written right to left"
    assert is_rtl("he") is True, "Hebrew is written right to left"
    assert is_rtl("en") is False, "English is written left to right"
    assert is_rtl("fr") is False, "French is written left to right"


def test_settings_default_load(tmp_config_dir) -> None:
    from pyautoclick.persistence.settings import Settings

    s = Settings.load()
    assert s.cps == 15, "default cps must be 15"
    assert s.trigger == "button8", "the default trigger is the first side button"
    assert s.theme == "dark", "the default theme is dark"


def test_jittered_zero_is_identity() -> None:
    from pyautoclick.core.timing import jittered

    assert jittered(100, 0) == 100, "without jitter the value is returned unchanged"
    assert jittered(0, 0) == 0, "zero stays zero"


def test_jittered_clamps_to_zero() -> None:
    from pyautoclick.core.timing import jittered

    # Whatever the random output, never negative
    for _ in range(100):
        assert jittered(5, 50) >= 0, "a wait can never be negative"


@pytest.mark.parametrize("lang", ["en", "fr", "es", "pt", "de", "it", "ru", "zh", "ja", "ar", "he"])
def test_every_language_yields_a_title(lang: str) -> None:
    from pyautoclick.i18n import t

    title = t("app_title", lang)
    tab = t("tab_hold", lang)

    assert title not in ("", "app_title"), f"{lang}: the window title must be a text, not its key"
    assert tab not in ("", "tab_hold"), f"{lang}: the first tab must have a label, not its key"
    assert (tab == "Hold mode") == (lang == "en"), f"{lang}: the tab label must be in {lang}"


def test_language_code_literal_matches_languages() -> None:
    """Settings rejects any language missing from the Literal (CLAUDE.md pitfall #2)."""
    from typing import get_args

    from pyautoclick.i18n import LANGUAGES
    from pyautoclick.persistence.settings import LanguageCode

    assert set(get_args(LanguageCode)) == set(LANGUAGES), "LanguageCode and LANGUAGES diverge"


@pytest.mark.integration
def test_run_of_one_file_succeeds_and_writes_no_report(tmp_path: Path) -> None:
    """The default options must not carry the coverage gate: one file alone
    covers a few percent, and would fail it and leave report files behind."""
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}

    result = _nested_pytest(str(REPO / "tests" / "core" / "test_timing.py"), cwd=tmp_path, env=env)

    assert result.returncode == 0, f"a run of one green file must exit 0:\n{result.stdout}"
    assert " passed" in result.stdout, "the file's tests must have run"
    assert sorted(p.name for p in tmp_path.iterdir()) == [], (
        "no coverage data or report may be written unless asked for"
    )


@pytest.mark.integration
def test_run_that_asks_for_coverage_is_held_to_the_80_percent_gate(tmp_path: Path) -> None:
    """The gate is no longer in the default options: ``fail_under`` must still
    fail a run with ``--cov`` that stays below it (one file covers a few percent)."""
    env = {
        **os.environ,
        "PYTHONDONTWRITEBYTECODE": "1",
        "COVERAGE_FILE": str(tmp_path / "coverage-data"),
    }

    # From the project directory, as CI does: coverage reads its settings there.
    result = _nested_pytest(
        str(REPO / "tests" / "core" / "test_timing.py"), "--cov", cwd=REPO, env=env
    )

    assert " passed" in result.stdout, f"precondition: the file's tests pass:\n{result.stdout}"
    assert "Required test coverage of 80" in result.stdout, (
        f"a run with --cov must be measured against 80 %:\n{result.stdout}"
    )
    assert result.returncode != 0, "and fail when it stays below"


def _pytest_commands_of_ci() -> list[str]:
    lines = (line.strip() for line in CI_WORKFLOW.read_text(encoding="utf-8").splitlines())
    not_a_command = ("#", "- name:", "name:")
    return [
        line
        for line in lines
        if re.search(r"\bpytest\b", line) and not line.startswith(not_a_command)
    ]


def test_ci_asks_for_coverage_on_every_pytest_run() -> None:
    if not CI_WORKFLOW.is_file():
        pytest.skip("this copy of the project has no CI workflow")
    commands = _pytest_commands_of_ci()
    # Not an assert: a scan that finds nothing is not the expected failure.
    if not commands:
        pytest.fail("the scan must find the pytest commands of ci.yml")

    ungated = [c for c in commands if not re.search(r"(^|\s)--cov(=|\s|$)", c)]
    writing_xml = [c for c in commands if "--cov-report=xml" in c.split()]

    assert ungated == [], (
        f"every pytest run of CI must pass --cov, the gate applies to it: {ungated}"
    )
    assert writing_xml, "one run must write coverage.xml, which the Codecov step uploads"


@pytest.mark.integration
@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="only X11 can lack a display")
def test_enabled_gui_tests_fail_without_a_display(tmp_path: Path) -> None:
    """Skipped, the whole UI layer would leave its CI job green without one test run."""
    env = {k: v for k, v in os.environ.items() if k not in ("DISPLAY", "WAYLAND_DISPLAY")}
    env.update(PYAUTOCLICK_GUI_TESTS="1", PYTHONDONTWRITEBYTECODE="1")
    gui_files = sorted(str(p) for p in (REPO / "tests" / "ui").glob("test_wiring_*.py"))

    result = _nested_pytest(*gui_files, cwd=tmp_path, env=env)

    summary = result.stdout.strip().splitlines()[-1]
    assert gui_files, "the scan must find gui test files"
    assert result.returncode == 1, f"the run must fail, not pass with nothing run:\n{summary}"
    assert "error" in summary, f"each gui test must be reported as failing: {summary}"
    assert "skipped" not in summary and "passed" not in summary, (
        f"no gui test may be skipped or pass without a display: {summary}"
    )
    assert "xvfb-run" in result.stdout, "the report must say how to run them"
