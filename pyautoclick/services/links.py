"""Open web and mail links in the user's default application.

Uses :mod:`webbrowser`, except in a PyInstaller-frozen app on Linux, where a
browser started with the bundle's ``LD_LIBRARY_PATH`` may fail to start
(see :mod:`pyautoclick.services.frozen_env`). There we call ``xdg-open``
ourselves with the original library path restored.

Only ``http``, ``https`` and ``mailto`` URLs are opened; anything else is
refused, so a value starting with ``-`` can never reach ``xdg-open`` as an
option.
"""

from __future__ import annotations

import logging
import shutil
import subprocess
import webbrowser
from urllib.parse import urlsplit

from pyautoclick.services.frozen_env import child_environ, is_frozen_linux

logger = logging.getLogger(__name__)

ALLOWED_SCHEMES = frozenset({"http", "https", "mailto"})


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


def _open_with_xdg(url: str) -> bool:
    if not shutil.which("xdg-open"):
        return False
    try:
        subprocess.Popen(
            ["xdg-open", url],
            env=child_environ(),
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
    if is_frozen_linux():
        return _open_with_xdg(url)
    try:
        opened = webbrowser.open(url, new=2)
    except (webbrowser.Error, OSError, ValueError):
        logger.warning("webbrowser failed to open %s", url, exc_info=True)
        return False
    if not opened:
        logger.warning("no browser available to open %s", url)
    return opened
