"""Run the real app in one state on the private display and save one screenshot.

Started by ``generate.py``, never by hand: the app's engine emits real clicks,
so this process refuses to run on a display that ``generate.py`` did not mark
with its one-time token.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import time
import tkinter as tk
from collections.abc import Callable, Iterator
from pathlib import Path
from tkinter import font as tkfont
from tkinter import ttk
from typing import Any

import catalog
from PIL import Image
from Xlib import X, display
from Xlib.ext import xtest

TOKEN_ENV = "PYAUTOCLICK_SHOWCASE_TOKEN"
TOKEN_PROPERTY = "_PYAUTOCLICK_SHOWCASE_TOKEN"
SANDBOX_ENV = "PYAUTOCLICK_SHOWCASE_SANDBOX"

POLL_MS = 10
TIMEOUT_S = 60.0
SETTLE_S = 0.4
STABLE_FRAMES = 5

PARKED_POINTER = (1456, 980)
TARGET_AREA = (1040, 60, 840, 760)  # x, y, width, height
SIDE_BUTTON = 9
TEST_PRESS_AT = (1342, 518)
TEST_CURSOR_AT = (1388, 547)


class SceneError(RuntimeError):
    """The app did not reach the expected state; no screenshot is saved."""


def require_private_display(server: display.Display) -> None:
    token = os.environ.get(TOKEN_ENV)
    prop = server.screen().root.get_full_property(
        server.intern_atom(TOKEN_PROPERTY), X.AnyPropertyType
    )
    marked = prop.value if prop else None
    if isinstance(marked, bytes):
        marked = marked.decode("ascii")
    if not token or marked != token:
        raise SystemExit("refusing to run: this is not the private display of generate.py")


class Stage:
    """The app under capture, plus a second X connection acting as mouse and camera."""

    def __init__(self, scene: catalog.Scene, language: str, theme: str) -> None:
        self.server = display.Display()
        require_private_display(self.server)
        self.scene = scene
        self._write_config(scene.settings(language, theme))
        self.target = self._create_click_target()
        self.move_pointer(*PARKED_POINTER)

        from pyautoclick.ui.app import App

        self.root = tk.Tk(className="PyAutoClick")
        if self.root.tk.eval("::tk::pkgconfig get fontsystem") != "xft":
            raise SceneError("this Python's Tk has no Xft: text would use bitmap fonts")
        self.app = App(self.root)
        x, y = catalog.WINDOW_ORIGIN
        self.root.geometry(f"+{x}+{y}")
        self.tab = self.app.tabs[scene.tab]
        self.app.notebook.select(self.tab)
        self.run_for(SETTLE_S)

    def _write_config(self, settings: dict[str, Any]) -> None:
        import pyautoclick
        from pyautoclick import paths

        repo = Path(__file__).resolve().parents[2]
        if Path(pyautoclick.__file__).resolve().parent != repo / "pyautoclick":
            raise SceneError(f"wrong pyautoclick imported: {pyautoclick.__file__}")
        if not paths.CONFIG_DIR.is_relative_to(os.environ[SANDBOX_ENV]):
            raise SceneError(f"config dir outside the sandbox: {paths.CONFIG_DIR}")
        paths.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        paths.CONFIG_FILE.write_text(json.dumps(settings), encoding="utf-8")

    def _create_click_target(self) -> Any:
        screen = self.server.screen()
        window = screen.root.create_window(
            *TARGET_AREA,
            0,
            screen.root_depth,
            X.InputOutput,
            background_pixel=screen.white_pixel,
            override_redirect=True,
            event_mask=X.ButtonPressMask,
        )
        window.map()
        self.server.sync()
        return window

    # -------- Event loop --------

    # The real mainloop, not update(): the app's threads call root.after, which
    # tkinter only accepts from another thread while the mainloop runs.

    def run_for(self, seconds: float) -> None:
        self.root.after(round(seconds * 1000), self.root.quit)
        self.root.mainloop()

    def run_until(self, condition: Callable[[], bool], what: str) -> None:
        end = time.monotonic() + TIMEOUT_S

        def poll() -> None:
            if condition() or time.monotonic() > end:
                self.root.quit()
            else:
                self.root.after(POLL_MS, poll)

        poll_id = self.root.after(0, poll)
        self.root.mainloop()
        self.root.after_cancel(poll_id)
        if not condition():
            raise SceneError(f"timeout: {what}")

    # -------- Virtual mouse --------

    def move_pointer(self, x: int, y: int) -> None:
        xtest.fake_input(self.server, X.MotionNotify, x=x, y=y)
        self.server.sync()

    def mouse_button(self, number: int, *, down: bool) -> None:
        xtest.fake_input(self.server, X.ButtonPress if down else X.ButtonRelease, number)
        self.server.sync()

    def clicks_received(self) -> int:
        self.server.sync()
        events = [self.server.next_event() for _ in range(self.server.pending_events())]
        return sum(event.type == X.ButtonPress for event in events)

    # -------- Camera --------

    def photograph(self) -> Image.Image:
        """The window's client area as shown on screen, dialogs and lists included."""
        self.root.update_idletasks()  # Tk redraws changed texts only when idle
        self.root.winfo_pointerxy()  # round trip: the server has drawn everything Tk sent
        root = self.root
        size = (root.winfo_width(), root.winfo_height())
        raw = self.server.screen().root.get_image(
            root.winfo_rootx(), root.winfo_rooty(), *size, X.ZPixmap, 0xFFFFFFFF
        )
        return Image.frombytes("RGB", size, raw.data, "raw", "BGRX")

    def photograph_when_stable(self) -> Image.Image:
        """Wait for a compositing window manager to finish its opening animation."""
        previous, same = self.photograph(), 0
        end = time.monotonic() + TIMEOUT_S
        while same < STABLE_FRAMES:
            if time.monotonic() > end:
                raise SceneError("the screen never became stable")
            self.run_for(0.1)
            current = self.photograph()
            same = same + 1 if current.tobytes() == previous.tobytes() else 0
            previous = current
        return previous

    def close(self) -> None:
        self.app._on_close()
        self.server.close()


# ---------------------------------------------------------------------------
# Scene actions: what a user would do before looking at the window
# ---------------------------------------------------------------------------


def _plain(stage: Stage) -> Image.Image:
    return stage.photograph_when_stable()


def _open_capture_dialog(stage: Stage) -> Image.Image:
    from pyautoclick.ui.widgets.hotkey_entry import HotkeyEntry

    momentary = [w for w in stage.tab.winfo_children() if isinstance(w, HotkeyEntry)][1]
    capture = next(w for w in momentary.winfo_children() if isinstance(w, ttk.Button))
    capture.invoke()
    stage.run_for(SETTLE_S)
    dialog = next(w for w in stage.root.winfo_children() if isinstance(w, tk.Toplevel))
    _require_inside(stage.root, dialog)
    image = stage.photograph_when_stable()
    dialog.destroy()
    return image


def _require_inside(root: tk.Tk, dialog: tk.Toplevel) -> None:
    left, top = dialog.winfo_rootx() - root.winfo_rootx(), dialog.winfo_rooty() - root.winfo_rooty()
    right, bottom = left + dialog.winfo_width(), top + dialog.winfo_height()
    if left < 0 or top <= 0 or right > root.winfo_width() or bottom > root.winfo_height():
        raise SceneError(f"the dialog overflows the window: {(left, top, right, bottom)}")


def _press_side_button(stage: Stage) -> Image.Image:
    tab = stage.tab
    stage.move_pointer(*TEST_PRESS_AT)
    end = time.monotonic() + TIMEOUT_S
    while True:
        stage.mouse_button(SIDE_BUTTON, down=True)
        stage.run_for(SETTLE_S)
        if str(SIDE_BUTTON) in tab.button_var.get():
            break
        # pynput's record context starts a moment after its thread: press again.
        stage.mouse_button(SIDE_BUTTON, down=False)
        if time.monotonic() > end:
            raise SceneError("the app never saw the side button")
    stage.move_pointer(*TEST_CURSOR_AT)
    stage.run_until(lambda: tab.cursor_var.get() == str(TEST_CURSOR_AT), "cursor position")
    if tab.pos_var.get() != str(TEST_PRESS_AT):
        raise SceneError(f"unexpected click position: {tab.pos_var.get()}")
    image = stage.photograph_when_stable()
    stage.mouse_button(SIDE_BUTTON, down=False)
    return image


def _run_auto_mode(stage: Stage) -> Image.Image:
    app = stage.app
    limit = stage.scene.overrides["auto_click_limit"]
    progress = f"({catalog.RUNNING_CLICKS}/{limit})"
    total = app._t("label_clicks", n=catalog.RUNNING_CLICKS)

    next(w for w in stage.tab.winfo_children() if isinstance(w, ttk.Checkbutton)).invoke()
    # Only this thread redraws the window: what the bar shows now is what is captured.
    stage.run_until(
        lambda: (
            progress in app.status_bar.status_var.get() and app.status_bar.count_var.get() == total
        ),
        f"{catalog.RUNNING_CLICKS} auto clicks",
    )
    image = stage.photograph()
    app.request_auto(False)
    stage.run_for(SETTLE_S)
    received, counted = stage.clicks_received(), app.clicker.click_count
    if received != counted:
        raise SceneError(f"the app counted {counted} clicks, the target received {received}")
    return image


ACTIONS: dict[str, Callable[[Stage], Image.Image]] = {
    "hotkey-capture": _open_capture_dialog,
    "test": _press_side_button,
    "auto-running": _run_auto_mode,
}


# ---------------------------------------------------------------------------
# Checks
# ---------------------------------------------------------------------------


def _visible_widgets(widget: tk.Misc) -> Iterator[tk.Misc]:
    for child in widget.winfo_children():
        if child.winfo_viewable():
            yield child
            yield from _visible_widgets(child)


def clipped_labels(root: tk.Tk) -> list[str]:
    """Texts given less room than they ask for."""
    kinds = (ttk.Label, ttk.Button, ttk.Checkbutton)
    return [
        str(w.cget("text"))
        for w in _visible_widgets(root)
        if isinstance(w, kinds)
        and (w.winfo_reqwidth() > w.winfo_width() or w.winfo_reqheight() > w.winfo_height())
    ]


def runtime_facts(root: tk.Tk) -> dict[str, str]:
    import sv_ttk

    return {
        "python": sys.version.split()[0],
        "tk": str(root.tk.eval("info patchlevel")),
        "font": str(tkfont.Font(root=root, name="SunValleyBodyFont", exists=True).actual("family")),
        "theme": sv_ttk.get_theme(root),
        "dpi": f"{root.winfo_fpixels('1i'):.0f}",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scene", choices=[s.key for s in catalog.SCENES])
    parser.add_argument("language")
    parser.add_argument("theme", choices=catalog.THEMES)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()

    # A KeyboardInterrupt raised in a Tk callback goes to the app's error handler
    # and the scene would carry on: SIGINT ends the process instead.
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    stage = Stage(catalog.scene_by_key(args.scene), args.language, args.theme)
    try:
        facts = runtime_facts(stage.root)
        clipped = clipped_labels(stage.root)
        image = ACTIONS.get(args.scene, _plain)(stage)
    finally:
        stage.close()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    image.save(args.output, optimize=True)
    print(json.dumps({"size": image.size, "facts": facts, "clipped": clipped}))


if __name__ == "__main__":
    main()
