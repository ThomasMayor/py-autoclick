"""Child-process environment for the PyInstaller-frozen Linux build."""

from __future__ import annotations

import sys
from unittest.mock import patch

import pytest

from pyautoclick.services.frozen_env import child_environ, is_frozen_linux, system_environ

BUNDLED = {"LD_LIBRARY_PATH": "/tmp/_MEI1", "LD_LIBRARY_PATH_ORIG": "/usr/lib", "HOME": "/home/u"}


class TestSystemEnviron:
    def test_restores_original_library_path(self):
        env = system_environ({"LD_LIBRARY_PATH": "/tmp/_MEI1", "LD_LIBRARY_PATH_ORIG": "/usr/lib"})

        assert env["LD_LIBRARY_PATH"] == "/usr/lib", "original path must be restored"

    def test_drops_bundle_path_when_there_was_no_original(self):
        env = system_environ({"LD_LIBRARY_PATH": "/tmp/_MEI1", "HOME": "/home/u"})

        assert "LD_LIBRARY_PATH" not in env, "bundle path must not leak to system programs"
        assert env["HOME"] == "/home/u", "unrelated variables must be kept"

    def test_restores_empty_original(self):
        env = system_environ({"LD_LIBRARY_PATH": "/tmp/_MEI1", "LD_LIBRARY_PATH_ORIG": ""})

        assert env["LD_LIBRARY_PATH"] == "", "an empty original is still the original"

    def test_does_not_mutate_input(self):
        source = {"LD_LIBRARY_PATH": "/tmp/_MEI1"}

        system_environ(source)

        assert source == {"LD_LIBRARY_PATH": "/tmp/_MEI1"}, "input mapping must stay untouched"


class TestIsFrozenLinux:
    @pytest.mark.parametrize(
        ("platform", "frozen", "expected"),
        [
            ("linux", True, True),
            ("linux", False, False),
            ("win32", True, False),
            ("darwin", True, False),
        ],
    )
    def test_only_frozen_linux(self, platform, frozen, expected):
        with patch("sys.platform", platform), patch.object(sys, "frozen", frozen, create=True):
            assert is_frozen_linux() is expected, f"platform={platform} frozen={frozen}"


class TestChildEnviron:
    def test_frozen_linux_restores_library_path(self):
        with (
            patch("sys.platform", "linux"),
            patch.object(sys, "frozen", True, create=True),
            patch.dict("os.environ", BUNDLED, clear=True),
        ):
            env = child_environ()

        assert env is not None, "frozen Linux must pass an explicit environment"
        assert env["LD_LIBRARY_PATH"] == "/usr/lib", "system programs get the original path"
        assert env["HOME"] == "/home/u", "the rest of the environment is passed through"

    @pytest.mark.parametrize(("platform", "frozen"), [("linux", False), ("win32", True)])
    def test_inherits_environment_elsewhere(self, platform, frozen):
        user_env = {"LD_LIBRARY_PATH": "/opt/user/lib", "HOME": "/home/u"}
        with (
            patch("sys.platform", platform),
            patch.object(sys, "frozen", frozen, create=True),
            patch.dict("os.environ", user_env, clear=True),
        ):
            env = child_environ()

        assert env is None, "outside a frozen Linux build the user's LD_LIBRARY_PATH is kept"
