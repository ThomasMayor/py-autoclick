"""Open web and mail links in the user's default application.

Uses :mod:`webbrowser`, except in a PyInstaller-frozen app on Linux: the
bootloader prepends its bundle directory to ``LD_LIBRARY_PATH`` (keeping the
original in ``LD_LIBRARY_PATH_ORIG``), and a browser launched with that
environment may load our bundled libraries and fail to start. There we call
``xdg-open`` ourselves with the original library path restored, as the
PyInstaller documentation recommends.

Only ``http``, ``https`` and ``mailto`` URLs are opened; anything else is
refused, so a value starting with ``-`` can never reach ``xdg-open`` as an
option.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
import webbrowser
from collections.abc import Mapping
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

ALLOWED_SCHEMES = frozenset({"http", "https", "mailto"})
_LIB_PATH = "LD_LIBRARY_PATH"
_LIB_PATH_ORIG = f"{_LIB_PATH}_ORIG"


def _has_unsafe_char(url: str) -> bool:
    return any(c.isspace() or ord(c) < 0x20 or c == "\x7f" for c in url)


def is_openable(url: str) -> bool:
    """Return whether ``url`` is a well-formed http(s) or mailto link.

    Whitespace and control characters are refused anywhere in the URL: a NUL
    byte would make ``subprocess`` raise, and a real link never needs them.
    """
    if not isinstance(url, str) or not url or _has_unsafe_char(url):
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    if parts.scheme not in ALLOWED_SCHEMES:
        return False
    if parts.scheme == "mailto":
        local, at, domain = parts.path.partition("@")
        return bool(local and at and domain)
    return bool(parts.netloc)


def system_environ(environ: Mapping[str, str]) -> dict[str, str]:
    """Copy of ``environ`` with PyInstaller's ``LD_LIBRARY_PATH`` change undone."""
    env = dict(environ)
    original = env.get(_LIB_PATH_ORIG)
    if original is not None:
        env[_LIB_PATH] = original
    else:
        env.pop(_LIB_PATH, None)
    return env


def _open_with_xdg(url: str) -> bool:
    if not shutil.which("xdg-open"):
        return False
    try:
        subprocess.Popen(
            ["xdg-open", url],
            env=system_environ(os.environ),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return True
    except (OSError, ValueError):
        logger.warning("xdg-open launch failed for %s", url, exc_info=True)
        return False


def open_url(url: str) -> bool:
    """Open ``url`` in the default browser or mail client. Never raises.

    Returns ``True`` when a handler was launched. ``False`` means the URL
    was refused or no handler could be started; the reason is logged.
    """
    if not is_openable(url):
        logger.warning("refusing to open non-http(s)/mailto URL %r", url)
        return False
    if sys.platform.startswith("linux") and getattr(sys, "frozen", False):
        return _open_with_xdg(url)
    try:
        opened = webbrowser.open(url, new=2)
    except (webbrowser.Error, OSError, ValueError):
        logger.warning("webbrowser failed to open %s", url, exc_info=True)
        return False
    if not opened:
        logger.warning("no browser available to open %s", url)
    return opened
