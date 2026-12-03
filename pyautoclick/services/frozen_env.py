"""Environment for system programs launched by a PyInstaller-frozen app.

On Linux, the PyInstaller bootloader prepends its bundle directory to
``LD_LIBRARY_PATH`` (keeping the original in ``LD_LIBRARY_PATH_ORIG``). A
system program started with that environment (a browser through
``xdg-open``, ``notify-send``...) may load our bundled libraries instead of
its own and fail. The PyInstaller documentation recommends restoring the
original value for such child processes.

Outside a frozen Linux build the environment must be inherited untouched:
there, ``LD_LIBRARY_PATH`` belongs to the user.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping

_LIB_PATH = "LD_LIBRARY_PATH"
_LIB_PATH_ORIG = f"{_LIB_PATH}_ORIG"


def is_frozen_linux() -> bool:
    """Return whether we run as a PyInstaller-frozen binary on Linux."""
    return sys.platform.startswith("linux") and bool(getattr(sys, "frozen", False))


def system_environ(environ: Mapping[str, str]) -> dict[str, str]:
    """Copy of ``environ`` with PyInstaller's ``LD_LIBRARY_PATH`` change undone."""
    env = dict(environ)
    original = env.get(_LIB_PATH_ORIG)
    if original is not None:
        env[_LIB_PATH] = original
    else:
        env.pop(_LIB_PATH, None)
    return env


def child_environ() -> dict[str, str] | None:
    """``env=`` value for :class:`subprocess.Popen` when starting a system program.

    The restored environment in a frozen Linux build, ``None`` (inherit the
    current environment unchanged) everywhere else.
    """
    if is_frozen_linux():
        return system_environ(os.environ)
    return None
