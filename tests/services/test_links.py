"""Link opener: URL allow-list, PyInstaller env restore, per-platform dispatch."""

from __future__ import annotations

import subprocess
import sys
import webbrowser
from unittest.mock import patch

import pytest

from pyautoclick.services.links import is_openable, open_url, system_environ

PROJECT = "https://github.com/ThomasMayor/py-autoclick"


class TestIsOpenable:
    @pytest.mark.parametrize(
        "url",
        [
            PROJECT,
            "http://example.com",
            "https://www.linkedin.com/in/thomasmayor/",
            "mailto:someone@example.com",
            "https://例え.jp/パス",
            "HTTPS://EXAMPLE.COM",
        ],
    )
    def test_accepts_web_and_mail_links(self, url):
        assert is_openable(url) is True, f"{url!r} should be openable"

    @pytest.mark.parametrize(
        "url",
        [
            "",
            "   ",
            " https://example.com",
            "https://example.com\n",
            "example.com",
            "https://",
            "mailto:",
            "mailto:not-an-address",
            "file:///etc/passwd",
            "javascript:alert(1)",
            "ftp://example.com",
            "-https://example.com",
            "--help",
            "https://[::1",
            "https://a.com/\x00",
            "https://exa mple.com",
            "https://exa\nmple.com",
            "https://example.com/\t",
            "https://example.com/\x7f",
            "mailto:@",
            "mailto:@example.com",
            "mailto:someone@",
        ],
    )
    def test_refuses_everything_else(self, url):
        assert is_openable(url) is False, f"{url!r} must be refused"

    @pytest.mark.parametrize("value", [None, 42, ["https://example.com"], {"u": 1}])
    def test_refuses_non_strings(self, value):
        assert is_openable(value) is False, f"{value!r} is not a URL string"  # type: ignore[arg-type]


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


class TestOpenUrl:
    def test_refused_url_reaches_no_handler(self):
        with patch("webbrowser.open") as wb, patch("subprocess.Popen") as popen:
            ok = open_url("file:///etc/passwd")

        assert ok is False, "refused URL must report failure"
        wb.assert_not_called()
        popen.assert_not_called()

    def test_uses_webbrowser_when_not_frozen(self):
        with (
            patch.object(sys, "frozen", False, create=True),
            patch("webbrowser.open", return_value=True) as wb,
        ):
            ok = open_url(PROJECT)

        assert ok is True, "successful launch must report True"
        wb.assert_called_once_with(PROJECT, new=2)

    def test_reports_false_when_no_browser(self):
        with (
            patch.object(sys, "frozen", False, create=True),
            patch("webbrowser.open", return_value=False),
        ):
            assert open_url(PROJECT) is False, "no browser available must report False"

    def test_webbrowser_error_is_swallowed(self):
        with (
            patch.object(sys, "frozen", False, create=True),
            patch("webbrowser.open", side_effect=webbrowser.Error("boom")),
        ):
            assert open_url(PROJECT) is False, "webbrowser.Error must not escape"


class TestOpenUrlFrozenLinux:
    @pytest.fixture(autouse=True)
    def _frozen_linux(self):
        with patch("sys.platform", "linux"), patch.object(sys, "frozen", True, create=True):
            yield

    def test_calls_xdg_open_with_system_environment(self):
        bundled = {"LD_LIBRARY_PATH": "/tmp/_MEI1", "LD_LIBRARY_PATH_ORIG": "/usr/lib"}
        with (
            patch.dict("os.environ", bundled, clear=True),
            patch("shutil.which", return_value="/usr/bin/xdg-open"),
            patch("subprocess.Popen") as popen,
            patch("webbrowser.open") as wb,
        ):
            ok = open_url(PROJECT)

        assert ok is True, "xdg-open launch must report True"
        wb.assert_not_called()
        assert popen.call_args.args[0] == ["xdg-open", PROJECT], "URL must be a single argv item"
        env = popen.call_args.kwargs["env"]
        assert env["LD_LIBRARY_PATH"] == "/usr/lib", "browser must not see the bundle path"
        assert popen.call_args.kwargs["stdout"] is subprocess.DEVNULL, "output must be discarded"

    def test_missing_xdg_open_reports_false(self):
        with (
            patch("shutil.which", return_value=None),
            patch("subprocess.Popen") as popen,
            patch("webbrowser.open") as wb,
        ):
            ok = open_url(PROJECT)

        assert ok is False, "no xdg-open must report False"
        popen.assert_not_called()
        wb.assert_not_called()

    @pytest.mark.parametrize("error", [OSError("boom"), ValueError("embedded null byte")])
    def test_launch_failure_is_swallowed(self, error):
        with (
            patch("shutil.which", return_value="/usr/bin/xdg-open"),
            patch("subprocess.Popen", side_effect=error),
            patch("webbrowser.open") as wb,
        ):
            ok = open_url(PROJECT)

        assert ok is False, f"{type(error).__name__} must not escape"
        wb.assert_not_called()


class TestOpenUrlFrozenElsewhere:
    @pytest.mark.parametrize("platform", ["win32", "darwin"])
    def test_frozen_non_linux_uses_webbrowser(self, platform):
        with (
            patch("sys.platform", platform),
            patch.object(sys, "frozen", True, create=True),
            patch("webbrowser.open", return_value=True) as wb,
            patch("subprocess.Popen") as popen,
        ):
            ok = open_url(PROJECT)

        assert ok is True, "frozen builds outside Linux open links via webbrowser"
        wb.assert_called_once_with(PROJECT, new=2)
        popen.assert_not_called()
