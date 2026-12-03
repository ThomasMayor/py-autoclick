"""Metadata shown in the About tab must match the packaging metadata.

The version and project links live in several files (``__init__.py``,
``pyproject.toml``, ``pyautoclick.spec``); a release that bumps only one of
them would make the About tab lie. These tests fail on any drift.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

import pyautoclick
from pyautoclick.project_info import (
    AUTHOR_EMAIL,
    AUTHOR_GITHUB_URL,
    AUTHOR_LINKEDIN_URL,
    AUTHOR_NAME,
    PROJECT_URL,
)
from pyautoclick.services.links import is_openable

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def pyproject() -> dict:
    with (ROOT / "pyproject.toml").open("rb") as f:
        return tomllib.load(f)["project"]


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
    authors = [(a.get("name"), a.get("email")) for a in pyproject["authors"]]

    assert (AUTHOR_NAME, AUTHOR_EMAIL) in authors, "author name/email drifted from pyproject"


@pytest.mark.parametrize(
    "url",
    [PROJECT_URL, AUTHOR_GITHUB_URL, AUTHOR_LINKEDIN_URL, f"mailto:{AUTHOR_EMAIL}"],
)
def test_about_links_are_openable(url):
    assert is_openable(url), f"About tab link {url!r} would be refused by open_url"
