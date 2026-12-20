"""Metadata shown in the About tab must match the packaging metadata.

The version and project links live in several files (``__init__.py``,
``pyproject.toml``, ``pyautoclick.spec``); a release that bumps only one of
them would make the About tab lie. These tests fail on any drift.

They also guard what an installer and the PyPI page read from
``pyproject.toml`` and ``README.md``: dependency ranges that start, the
licence as an expression, links that work outside the repository.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import pytest

import pyautoclick
from pyautoclick.project_info import (
    AUTHOR_GITHUB_URL,
    AUTHOR_LINKEDIN_URL,
    AUTHOR_NAME,
    PROJECT_URL,
)
from pyautoclick.services.links import is_openable

ROOT = Path(__file__).resolve().parents[1]
MARKDOWN_LINK_TARGET = re.compile(r"\]\(([^)\s]+)\)")


@pytest.fixture(scope="module")
def pyproject_document() -> dict:
    with (ROOT / "pyproject.toml").open("rb") as f:
        return tomllib.load(f)


@pytest.fixture(scope="module")
def pyproject(pyproject_document) -> dict:
    return pyproject_document["project"]


def _requirement(requirements: list[str], name: str) -> str:
    return next(r for r in requirements if re.match(rf"{re.escape(name)}\b", r))


def _lower_bound(requirement: str) -> tuple[int, ...]:
    match = re.search(r">=\s*([\d.]+)", requirement)
    assert match, f"no lower bound in {requirement!r}"
    return tuple(int(part) for part in match.group(1).split("."))


def test_version_matches_pyproject(pyproject):
    assert pyautoclick.__version__ == pyproject["version"], (
        "pyautoclick.__version__ and pyproject.toml version must be bumped together"
    )


def test_version_matches_macos_bundle():
    spec = (ROOT / "pyautoclick.spec").read_text(encoding="utf-8")
    match = re.search(r'"CFBundleShortVersionString":\s*"([^"]+)"', spec)

    assert match, "CFBundleShortVersionString not found in pyautoclick.spec"
    assert match.group(1) == pyautoclick.__version__, (
        "pyautoclick.spec CFBundleShortVersionString must match __version__"
    )


def test_project_url_matches_pyproject(pyproject):
    assert pyproject["urls"]["Homepage"] == PROJECT_URL, "Homepage URL drifted"


def test_author_matches_pyproject(pyproject):
    assert pyproject["authors"] == [{"name": AUTHOR_NAME}], (
        "the author is published by name only, without an e-mail address"
    )


@pytest.mark.parametrize(
    "url",
    [PROJECT_URL, AUTHOR_GITHUB_URL, AUTHOR_LINKEDIN_URL],
)
def test_about_links_are_openable(url):
    assert is_openable(url), f"About tab link {url!r} would be refused by open_url"


def test_sv_ttk_range_excludes_versions_that_crash_on_tk9(pyproject):
    requirement = _requirement(pyproject["dependencies"], "sv-ttk")

    lower = _lower_bound(requirement)

    assert lower >= (2, 6, 1), (
        "sv-ttk below 2.6.1 requires Tk 8.6 exactly: the app dies at start-up on Tk 9"
    )
    assert "<3" in requirement, "sv-ttk must keep its upper bound"


def test_license_is_an_spdx_expression_with_its_file(pyproject):
    classifiers = [c for c in pyproject["classifiers"] if c.startswith("License ::")]

    assert pyproject["license"] == "GPL-3.0-or-later", (
        "a licence table would copy the whole licence text into the License metadata field"
    )
    assert pyproject["license-files"] == ["LICENSE"], "the licence file must be declared"
    assert (ROOT / "LICENSE").is_file(), "the declared licence file must exist"
    assert classifiers == [], (
        "licence classifiers are not allowed next to a licence expression (PEP 639)"
    )


def test_build_backend_is_bounded_and_reads_licence_expressions(pyproject_document):
    requirement = _requirement(pyproject_document["build-system"]["requires"], "hatchling")

    lower = _lower_bound(requirement)

    assert lower >= (1, 27), "hatchling writes License-Expression metadata from 1.27 on"
    assert "<2" in requirement, "the build backend must have an upper bound"


def test_readme_links_work_outside_the_repository():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")

    targets = MARKDOWN_LINK_TARGET.findall(readme)
    relative = [t for t in targets if not t.startswith(("https://", "#"))]

    assert targets, "no link found in README.md: the pattern no longer matches"
    assert relative == [], (
        f"README.md is also the PyPI page, where relative links are dead: {relative}"
    )
