"""Platform capability detection: OS + display server."""

from __future__ import annotations

import os
from unittest.mock import patch

import pytest

from pyautoclick.core.platform_capabilities import (
    PlatformCapabilities,
    detect,
    log_summary,
    runtime_summary,
)


class TestDetect:
    def test_windows(self):
        with patch("sys.platform", "win32"):
            caps = detect()
        assert caps.os_name == "windows", "win32 is reported as windows"
        assert caps.display_server == "windows", "Windows has one display server"
        assert caps.has_global_hotkeys is True, "global hotkeys work on Windows"
        assert caps.has_global_mouse_events is True, "global mouse events work on Windows"
        assert caps.caveats == [], "Windows has no known limitation"

    def test_macos(self):
        with patch("sys.platform", "darwin"):
            caps = detect()
        assert caps.os_name == "macos", "darwin is reported as macos"
        assert caps.display_server == "macos", "macOS has one display server"
        assert caps.has_global_hotkeys is True, "global hotkeys work on macOS once permitted"
        assert "macos_accessibility_required" in caps.caveats, (
            "the Accessibility permission must be announced"
        )

    def test_linux_x11_via_xdg(self):
        with (
            patch("sys.platform", "linux"),
            patch.dict(
                os.environ,
                {"XDG_SESSION_TYPE": "x11", "DISPLAY": ":0"},
                clear=True,
            ),
        ):
            caps = detect()
        assert caps.os_name == "linux", "linux is reported as linux"
        assert caps.display_server == "x11", "XDG_SESSION_TYPE=x11 means X11"
        assert caps.has_global_hotkeys is True, "global hotkeys work on X11"
        assert caps.caveats == [], "X11 has no known limitation"

    def test_linux_x11_via_display_only(self):
        """If XDG_SESSION_TYPE missing but DISPLAY is set, treat as x11."""
        with patch("sys.platform", "linux"):
            with patch.dict(os.environ, {"DISPLAY": ":0"}, clear=True):
                caps = detect()
        assert caps.display_server == "x11", "DISPLAY alone means X11"

    def test_linux_wayland_via_xdg(self):
        with (
            patch("sys.platform", "linux"),
            patch.dict(
                os.environ,
                {"XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-0"},
                clear=True,
            ),
        ):
            caps = detect()
        assert caps.display_server == "wayland", "XDG_SESSION_TYPE=wayland means Wayland"
        assert caps.has_global_hotkeys is False, (
            "Wayland blocks global keyboard hotkeys for security; "
            "this is the conservative assumption"
        )
        assert "wayland_hotkeys_blocked" in caps.caveats, (
            "the Wayland hotkey limitation must be announced"
        )

    def test_linux_wayland_via_wayland_display_only(self):
        """If XDG missing but WAYLAND_DISPLAY set, treat as wayland."""
        with (
            patch("sys.platform", "linux"),
            patch.dict(
                os.environ,
                {"WAYLAND_DISPLAY": "wayland-0"},
                clear=True,
            ),
        ):
            caps = detect()
        assert caps.display_server == "wayland", "WAYLAND_DISPLAY alone means Wayland"

    def test_linux_unknown_display_server(self):
        """No XDG, no DISPLAY, no WAYLAND_DISPLAY -> conservative unknown."""
        with patch("sys.platform", "linux"), patch.dict(os.environ, {}, clear=True):
            caps = detect()
        assert caps.display_server == "unknown", (
            "no session variable at all: the display server is unknown"
        )
        assert caps.has_global_hotkeys is False, (
            "an unknown display server promises no global hotkeys"
        )
        assert "unknown_display_server" in caps.caveats, (
            "the unknown display server must be announced"
        )

    def test_unknown_os(self):
        with patch("sys.platform", "freebsd"), patch.dict(os.environ, {}, clear=True):
            caps = detect()
        assert caps.os_name == "freebsd", "an unsupported platform keeps its sys.platform name"
        assert caps.display_server == "unknown", (
            "an unsupported platform has no known display server"
        )
        assert caps.has_global_hotkeys is False, (
            "an unsupported platform promises no global hotkeys"
        )
        assert "unknown_os" in caps.caveats, "the unsupported platform must be announced"


class TestLogSummary:
    def test_log_summary_does_not_crash(self, caplog):
        """Sanity: log_summary must produce one INFO line and not raise."""
        import logging

        caps = PlatformCapabilities(
            os_name="linux",
            display_server="x11",
            has_global_hotkeys=True,
            has_global_mouse_events=True,
            caveats=[],
        )
        with caplog.at_level(logging.INFO, logger="pyautoclick.core.platform_capabilities"):
            log_summary(caps)
        assert any("platform:" in r.message for r in caplog.records), (
            "one line starting with 'platform:' must be logged"
        )


def _caps(os_name: str, display_server: str) -> PlatformCapabilities:
    return PlatformCapabilities(
        os_name=os_name,
        display_server=display_server,
        has_global_hotkeys=True,
        has_global_mouse_events=True,
    )


class TestRuntimeSummary:
    @pytest.mark.parametrize(
        ("os_name", "display_server", "expected"),
        [
            ("linux", "x11", "Python 3.12.3 · Linux (X11)"),
            ("linux", "wayland", "Python 3.12.3 · Linux (Wayland)"),
            ("linux", "unknown", "Python 3.12.3 · Linux"),
            ("macos", "macos", "Python 3.12.3 · macOS"),
            ("windows", "windows", "Python 3.12.3 · Windows"),
            ("freebsd", "unknown", "Python 3.12.3 · freebsd"),
        ],
    )
    def test_formats_os_and_display(self, os_name, display_server, expected):
        summary = runtime_summary(_caps(os_name, display_server), python_version="3.12.3")

        assert summary == expected, f"unexpected summary for {os_name}/{display_server}"

    def test_defaults_to_running_interpreter_version(self):
        import platform

        summary = runtime_summary(_caps("linux", "x11"))

        assert summary.startswith(f"Python {platform.python_version()} "), (
            "default must report the running interpreter"
        )

    def test_works_for_detected_capabilities(self):
        summary = runtime_summary(detect())

        assert summary.startswith("Python "), "summary must start with the Python version"
        assert " · " in summary, "summary must separate Python and OS"
