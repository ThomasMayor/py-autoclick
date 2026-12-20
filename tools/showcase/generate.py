"""Generate the official screenshots in ``docs/showcase/<version>``.

Each screenshot is the real app, started on a private Xvfb server with a
throwaway home and configuration. Nothing reaches the desktop session: the
child processes get an environment built from scratch, without the session's
display, D-Bus address or directories.

Usage, requirements and limits: see "Regenerating" in ``README.template.md``,
the template of the generated README (its ``@NAME@`` marks are filled in then).
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from importlib.util import find_spec
from pathlib import Path
from types import FrameType
from typing import Any

import catalog

logger = logging.getLogger("showcase")

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
REQUIRED_TOOLS = ("Xvfb", "mutter", "dbus-run-session", "fc-match", "fc-list", "git")
SCENE_TIMEOUT_S = 120
START_TIMEOUT_S = 20
STOP_SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
STOP_POLL_S = 0.1


@dataclass(frozen=True)
class Shot:
    """One screenshot to take, and where it goes under the showcase directory."""

    scene: catalog.Scene
    language: str
    theme: str
    path: str
    sample: catalog.LanguageSample | None = None


def planned_shots() -> list[Shot]:
    shots = [
        Shot(scene, language, theme, f"{language}/{theme}/{scene.filename}")
        for language in catalog.MAIN_LANGUAGES
        for theme in catalog.THEMES
        for scene in catalog.SCENES
    ]
    for sample in catalog.LANGUAGE_SAMPLES:
        scene = catalog.scene_by_key(sample.scene_key)
        shots += [
            Shot(scene, sample.code, theme, f"i18n/{sample.code}/{scene.key}-{theme}.png", sample)
            for theme in catalog.THEMES
        ]
    return shots


# ---------------------------------------------------------------------------
# Interruption
# ---------------------------------------------------------------------------


class Interrupted(BaseException):
    """A stop signal reached the generator. Like KeyboardInterrupt, not an Exception."""

    def __init__(self, signum: int) -> None:
        super().__init__(signal.Signals(signum).name)
        self.signum = signum


@contextmanager
def stop_on_signals() -> Iterator[threading.Event]:
    """Turn the first SIGINT, SIGTERM or SIGHUP into ``Interrupted`` in the main thread.

    A generator killed outright would leave its Xvfb servers, Mutter and scenes
    running: unwinding stops them. The event tells the worker threads to give
    up. Later signals are ignored, so that this cleanup always completes.

    A signal the caller already ignores stays ignored: under ``nohup``, or as a
    background job of a script, the run must survive the hangup or interrupt.
    """
    stop = threading.Event()

    def on_signal(signum: int, _frame: FrameType | None) -> None:
        if not stop.is_set():
            stop.set()
            raise Interrupted(signum)

    previous = {
        sig: signal.signal(sig, on_signal)
        for sig in STOP_SIGNALS
        if signal.getsignal(sig) != signal.SIG_IGN
    }
    try:
        yield stop
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def _give_up_if(stop: threading.Event) -> None:
    if stop.is_set():
        raise RuntimeError("stopped by a signal")


# ---------------------------------------------------------------------------
# Isolation
# ---------------------------------------------------------------------------


def isolated_environment(sandbox: Path, deps: Path | None) -> dict[str, str]:
    """A complete environment: nothing is inherited from the desktop session."""
    for name in ("config", "cache", "data", "runtime"):
        (sandbox / name).mkdir(mode=0o700)
    python_path = [str(REPO)] + ([str(deps)] if deps else [])
    return {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "HOME": str(sandbox),
        "XDG_CONFIG_HOME": str(sandbox / "config"),
        "XDG_CACHE_HOME": str(sandbox / "cache"),
        "XDG_DATA_HOME": str(sandbox / "data"),
        "XDG_RUNTIME_DIR": str(sandbox / "runtime"),
        "XDG_SESSION_TYPE": "x11",
        # Not just unset: D-Bus clients would then look for, or start, a bus.
        "DBUS_SESSION_BUS_ADDRESS": "disabled:",
        "GIO_USE_VFS": "local",
        "PYTHONPATH": os.pathsep.join(python_path),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYAUTOCLICK_SHOWCASE_SANDBOX": str(sandbox),
    }


def _stop_group(process: subprocess.Popen[Any]) -> None:
    """Stop a process started in its own session, with everything it started."""
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(process.pid, sig)
        except ProcessLookupError:
            break
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            continue
    process.wait()


@contextmanager
def private_display(env: dict[str, str]) -> Iterator[Any]:
    """Start Xvfb on a free display number and mark it with a one-time token.

    Adds ``DISPLAY`` and the token to ``env`` and yields an X connection.
    ``scene.py`` refuses any display that does not carry the token.
    """
    from Xlib import Xatom, display

    read_fd, write_fd = os.pipe()
    width, height = catalog.SCREEN_SIZE
    server = subprocess.Popen(
        f"Xvfb -displayfd {write_fd} -screen 0 {width}x{height}x24 "
        "-dpi 96 -nolisten tcp -noreset".split(),
        env=env,
        pass_fds=(write_fd,),
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    os.close(write_fd)
    try:
        with os.fdopen(read_fd) as pipe:
            number = pipe.readline().strip()
        if not number:
            raise RuntimeError("Xvfb did not start")
        env["DISPLAY"] = f":{number}"
        env["PYAUTOCLICK_SHOWCASE_TOKEN"] = token = secrets.token_hex(16)
        connection = display.Display(env["DISPLAY"])
        connection.screen().root.change_property(
            connection.intern_atom("_PYAUTOCLICK_SHOWCASE_TOKEN"),
            Xatom.STRING,
            8,
            token.encode("ascii"),
        )
        connection.sync()
        try:
            yield connection
        finally:
            connection.close()
    finally:
        _stop_group(server)


@contextmanager
def window_manager(
    env: dict[str, str], connection: Any, theme: str, stop: threading.Event
) -> Iterator[None]:
    """Run Mutter on the private display, on its own private D-Bus bus.

    Its window frames follow the GTK theme: a dark desktop for the dark app theme.
    """
    if theme == "dark":
        gtk_settings = Path(env["XDG_CONFIG_HOME"]) / "gtk-3.0" / "settings.ini"
        gtk_settings.parent.mkdir()
        gtk_settings.write_text("[Settings]\ngtk-theme-name=Adwaita-dark\n", encoding="utf-8")
    wm_env = {k: v for k, v in env.items() if k != "DBUS_SESSION_BUS_ADDRESS"}
    process = subprocess.Popen(
        ["dbus-run-session", "--", "mutter", "--x11", "--sm-disable"],
        env=wm_env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    try:
        atom = connection.intern_atom("_NET_SUPPORTING_WM_CHECK")
        end = time.monotonic() + START_TIMEOUT_S
        while connection.screen().root.get_full_property(atom, 0) is None:
            if time.monotonic() > end or process.poll() is not None:
                raise RuntimeError("Mutter did not start")
            _give_up_if(stop)
            time.sleep(STOP_POLL_S)
        yield
    finally:
        _stop_group(process)


# ---------------------------------------------------------------------------
# Capture
# ---------------------------------------------------------------------------


def take(shot: Shot, output: Path, deps: Path | None, stop: threading.Event) -> dict[str, Any]:
    """Run one scene on a fresh display and home; return what it reported."""
    _give_up_if(stop)
    with tempfile.TemporaryDirectory(prefix="pyautoclick-showcase-") as tmp:
        env = isolated_environment(Path(tmp), deps)
        command = [sys.executable, "-s", str(HERE / "scene.py")]
        command += [shot.scene.key, shot.language, shot.theme, str(output)]
        with private_display(env) as connection:
            if shot.scene.needs_window_manager:
                with window_manager(env, connection, shot.theme, stop):
                    return _run_scene(command, env, stop)
            return _run_scene(command, env, stop)


def _run_scene(command: list[str], env: dict[str, str], stop: threading.Event) -> dict[str, Any]:
    """Run the scene in its own session: a terminal's Ctrl+C reaches the generator only."""
    _give_up_if(stop)
    with subprocess.Popen(
        command,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    ) as scene:
        try:
            stdout, stderr = _scene_output(scene, stop)
        finally:
            # Once reaped, its process group id could belong to another process.
            if scene.poll() is None:
                _stop_group(scene)
    if scene.returncode != 0:
        raise RuntimeError(f"scene failed: {' '.join(command[2:])}\n{stderr}")
    report: dict[str, Any] = json.loads(stdout.strip().splitlines()[-1])
    return report


def _scene_output(scene: subprocess.Popen[str], stop: threading.Event) -> tuple[str, str]:
    end = time.monotonic() + SCENE_TIMEOUT_S
    while True:
        try:
            return scene.communicate(timeout=STOP_POLL_S)
        except subprocess.TimeoutExpired:
            _give_up_if(stop)
            if time.monotonic() > end:
                raise


def check_requirements() -> None:
    missing = [tool for tool in REQUIRED_TOOLS if not shutil.which(tool)]
    if missing:
        raise SystemExit(
            f"missing tools: {', '.join(missing)} (see tools/showcase/README.template.md)"
        )
    # find_spec, not import: importing pynput would open the desktop's display.
    absent = [m for m in ("PIL", "Xlib", "pynput", "sv_ttk") if find_spec(m) is None]
    if absent:
        raise SystemExit(f"missing Python packages: {', '.join(absent)} (see --deps)")
    for sample in catalog.LANGUAGE_SAMPLES:
        command = ["fc-list", f":lang={sample.code}", "family"]
        if not subprocess.run(command, capture_output=True, check=True).stdout.strip():
            raise SystemExit(f"no installed font covers {sample.name.en} ({sample.code})")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=REPO / "docs" / "showcase",
        help="directory that receives the version's folder and archive",
    )
    parser.add_argument(
        "--deps",
        type=Path,
        help="extra site-packages holding pynput and sv_ttk, if this interpreter lacks them",
    )
    parser.add_argument(
        "--jobs", type=int, default=min(8, os.cpu_count() or 1), help="screenshots in parallel"
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    deps = args.deps.resolve() if args.deps else None
    if deps:
        sys.path.append(str(deps))
    check_requirements()

    import deliverables

    label = deliverables.version_label()
    folder = args.output / label
    bundle = args.output / f"py-autoclick-showcase-{label}.zip"
    shots = planned_shots()
    try:
        with (
            stop_on_signals() as stop,
            tempfile.TemporaryDirectory(prefix="pyautoclick-showcase-out-") as tmp,
        ):
            staging = Path(tmp)
            with ThreadPoolExecutor(max_workers=args.jobs) as pool:
                results = pool.map(lambda shot: take(shot, staging / shot.path, deps, stop), shots)
                reports = {}
                for shot, report in zip(shots, results, strict=True):
                    reports[shot.path] = report
                    logger.info("%s %s", shot.path, report["size"])
                    if report["clipped"]:
                        logger.warning("    clipped by the app's layout: %s", report["clipped"])
            deliverables.write(staging, shots, reports, label)
            deliverables.install(staging, folder)
            deliverables.archive(folder, bundle)
    except Interrupted as interrupted:
        logger.error("interrupted by %s", interrupted)
        raise SystemExit(128 + interrupted.signum) from None
    logger.info("done: %s and %s", folder, bundle)


if __name__ == "__main__":
    main()
