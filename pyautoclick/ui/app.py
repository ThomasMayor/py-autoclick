"""Main App orchestrator.

Owns: Tk root, AutoClicker, HotkeyManager, Settings, language. Composes
the UI from StatusBar + Notebook + tabs. Provides AppContext to all
children for two-way wiring (callbacks + shared state).

State ownership: the engine owns runtime state (auto running, holding),
``Settings`` owns configuration, and widgets only mirror them (``_tick``).
Auto mode is started and stopped only through :meth:`App.request_auto`.

Threads: the pynput listeners and the engine loops never call Tk. From another
thread a Tk call waits for the main loop, and a waiting listener processes no
further input: the trigger release or the emergency stop would be late. Those
threads stop the engine directly, then :meth:`App.post` what the window must
show; the Tk thread polls that queue.
"""

from __future__ import annotations

import gc
import logging
import queue
import time
import tkinter as tk
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from tkinter import ttk
from types import TracebackType

from pyautoclick.core.buttons import ACTION_BUTTONS, TRIGGER_BUTTONS, effective_trigger
from pyautoclick.core.clicker import AutoClicker
from pyautoclick.core.hotkeys import HotkeyManager, parse_combo
from pyautoclick.core.platform_capabilities import PlatformCapabilities, detect
from pyautoclick.core.single_instance import cleanup_socket
from pyautoclick.i18n import LANGUAGES, detect_system_language, is_rtl, t
from pyautoclick.persistence.settings import Settings
from pyautoclick.services.notifications import notify
from pyautoclick.ui.constants import (
    ARMED_START_FALLBACK_MS,
    NOTEBOOK_PADX,
    NOTEBOOK_PADY_TOP,
    NOTEBOOK_STYLE,
    RTL_NOTEBOOK_STYLE,
    TICK_INTERVAL_MS,
    TITLE_ACTIVE_FORMAT,
    TRANSIENT_STATUS_MS,
    UI_QUEUE_IDLE_POLL_MS,
    UI_QUEUE_POLL_MS,
    WINDOW_GEOMETRY,
    WINDOW_MIN_SIZE,
)
from pyautoclick.ui.context import (
    AppContext,
    LifecycleContext,
    ServicesContext,
    StateContext,
)
from pyautoclick.ui.status_bar import StatusBar
from pyautoclick.ui.tabs import ALL_TABS
from pyautoclick.ui.tabs.auto import AutoTab
from pyautoclick.ui.tabs.base import BaseTab
from pyautoclick.ui.tabs.hotkeys import HotkeysTab
from pyautoclick.ui.tabs.positions import PositionsTab
from pyautoclick.ui.tabs.test import TestTab
from pyautoclick.ui.theme import apply_theme, theme_listbox

logger = logging.getLogger(__name__)


class App:
    def __init__(self, root: tk.Tk, *, capabilities: PlatformCapabilities | None = None):
        self.root = root
        self.capabilities = capabilities or detect()
        self.settings = Settings.load()
        self._save_failing = False

        # Detect language at first launch
        if not self.settings.language or self.settings.language not in LANGUAGES:
            self.settings.language = detect_system_language()
        self.lang = self.settings.language

        self._fix_trigger_collision()

        # Persist cleaned settings + detected language. Not fatal: the app
        # works from memory and each later change retries the save.
        self._commit()

        apply_theme(self.settings.theme)

        self.clicker = AutoClicker(
            on_button_seen=self._on_button_seen,
            on_auto_stopped=self._on_auto_stopped,
        )
        self._sync_clicker_from_settings()

        self.hotkey_manager = HotkeyManager()
        self.notebook: ttk.Notebook | None = None
        self.status_bar: StatusBar | None = None
        self.tabs: dict[str, BaseTab] = {}
        # Auto mode requested while the pointer is over this window: started by
        # _tick once it leaves, so the first click cannot land on our own controls.
        self._armed: _ArmedStart | None = None
        self._auto_error = False
        self._title = ""
        self._last_callback_error = ""
        self._transient_status: tuple[str, float] | None = None  # (text, expiry monotonic)
        self._invalid_combos: list[str] = []
        self._closed = False
        self._ui_queue: queue.SimpleQueue[Callable[[], None]] = queue.SimpleQueue()
        # Only the latest mouse event is shown: at 200 clicks per second the
        # listener must not queue one window update per event.
        self._button_events: deque[tuple] = deque(maxlen=1)

        root.geometry(WINDOW_GEOMETRY)
        root.minsize(*WINDOW_MIN_SIZE)
        root.report_callback_exception = self._report_callback_exception

        self._build_ui()
        self._refresh_hotkeys()

        root.protocol("WM_DELETE_WINDOW", self._on_close)
        # In-window fallback when global hotkeys are unavailable (Wayland, no permission).
        root.bind("<Escape>", lambda _e: self._panic())
        self._tick()
        self._poll_ui_queue()

    def _fix_trigger_collision(self) -> None:
        """On a backend without the stored trigger (macOS has no side buttons),
        the substitute can equal the auto action; the auto action yields."""
        s = self.settings
        if effective_trigger(s.trigger, s.action, s.auto_action) == s.auto_action:
            logger.warning(
                "trigger substitute equals auto action %r; auto action reset to 'left'",
                s.auto_action,
            )
            s.auto_action = "left"

    # -------- Settings -> clicker push --------

    def _sync_clicker_from_settings(self) -> None:
        s = self.settings
        c = self.clicker
        c.set_hold_enabled(s.hold_enabled)
        c.set_trigger(TRIGGER_BUTTONS[effective_trigger(s.trigger, s.action, s.auto_action)])
        c.set_click_btn(ACTION_BUTTONS[s.action])
        c.set_cps(s.cps)
        c.set_hold_jitter_ms(s.hold_jitter_ms)
        c.set_auto_btn(ACTION_BUTTONS[s.auto_action])
        c.set_auto_interval_ms(s.auto_interval_ms)
        c.set_auto_press_ms(s.auto_press_ms)
        c.set_auto_jitter_ms(s.auto_jitter_ms)
        c.set_auto_click_limit(s.auto_click_limit)
        c.set_use_positions(s.auto_use_positions)
        c.set_positions([tuple(p) for p in s.auto_positions])

    # -------- Translation helper --------

    def _t(self, key: str, **kwargs) -> str:
        return t(key, self.lang, **kwargs)

    # -------- AppContext factory --------

    def _make_context(self) -> AppContext:
        return AppContext(
            state=StateContext(
                settings=self.settings,
                clicker=self.clicker,
                commit=self._commit,
            ),
            services=ServicesContext(
                t=self._t,
                notify=self._maybe_notify,
                set_status=self._set_status,
            ),
            lifecycle=LifecycleContext(
                get_theme=lambda: self.settings.theme,
                toggle_theme=self._toggle_theme,
                change_language=self._change_language,
                refresh_hotkeys=self._refresh_hotkeys,
                set_capturing=self.hotkey_manager.set_suspended,
                request_auto=self.request_auto,
                targets_changed=self._auto_targets_changed,
                capabilities=self.capabilities,
            ),
        )

    def _commit(self) -> None:
        """Persist settings; never raises (read-only or full config dir).

        The change stays applied in memory. A failure is logged once until a
        save succeeds again: a dragged slider would otherwise log per pixel.
        """
        try:
            self.settings.save()
        except (OSError, ValueError):
            if not self._save_failing:
                logger.exception("could not save settings; changes are kept in memory only")
            self._save_failing = True
        else:
            self._save_failing = False

    def _set_status(self, text: str) -> None:
        """Show a transient message; the tick shows it while nothing is active."""
        self._transient_status = (text, time.monotonic() + TRANSIENT_STATUS_MS / 1000)
        if self.status_bar:
            self.status_bar.set_status(text)

    def _maybe_notify(self, title: str, message: str) -> None:
        if self.settings.notify_enabled:
            notify(title, message)

    # -------- UI build / rebuild --------

    def _build_ui(self) -> None:
        self._set_title(self._t("app_title"))
        ctx = self._make_context()

        self.status_bar = StatusBar(self.root, ctx)
        self.status_bar.pack(side="bottom", fill="x")

        rtl = is_rtl(self.lang)
        self.notebook = ttk.Notebook(self.root, style=RTL_NOTEBOOK_STYLE if rtl else NOTEBOOK_STYLE)
        self.notebook.pack(
            fill="both", expand=True, padx=NOTEBOOK_PADX, pady=(NOTEBOOK_PADY_TOP, 0)
        )

        self.tabs = {}
        for TabCls in ALL_TABS:
            tab = TabCls(self.notebook, ctx)
            position = 0 if rtl and self.tabs else "end"
            self.notebook.insert(position, tab, text=ctx.t(TabCls.title_key))
            self.tabs[TabCls.__name__] = tab

    def _rebuild_ui(self) -> None:
        # By name: the tab order depends on the writing direction.
        opened = self.notebook.select() if self.notebook else ""
        current = next((name for name, tab in self.tabs.items() if str(tab) == opened), None)
        for w in list(self.root.winfo_children()):
            w.destroy()
        self._build_ui()
        if current is not None:
            self.notebook.select(self.tabs[current])
        self._show_hotkeys()
        # The old tabs' Tk variables are now cyclic garbage. Collect them here:
        # finalized on an engine thread, Variable.__del__ would wait for this
        # (Tk) thread, possibly while that thread holds the engine lock.
        gc.collect()

    # -------- Theme --------

    def _toggle_theme(self) -> None:
        new = "light" if self.settings.theme == "dark" else "dark"
        self.settings.theme = new
        apply_theme(new)
        # Re-align non-ttk widgets (Listbox in PositionsTab)
        positions_tab = self.tabs.get("PositionsTab")
        if isinstance(positions_tab, PositionsTab):
            theme_listbox(positions_tab.pos_listbox, new)
        if self.status_bar:
            self.status_bar.update_theme_icon()
        self._commit()

    # -------- Language --------

    def _change_language(self, lang: str) -> None:
        if lang not in LANGUAGES or lang == self.lang:
            return
        self.lang = lang
        self.settings.language = lang
        self._rebuild_ui()
        self._commit()

    # -------- Hotkeys --------

    def _refresh_hotkeys(self) -> None:
        s = self.settings
        specs = [
            {"combo": s.hotkey_auto_toggle, "mode": "toggle", "on_press": self._hk_toggle_auto},
            {
                "combo": s.hotkey_auto_momentary,
                "mode": "momentary",
                "on_press": self._hk_momentary_press,
                "on_release": self._hk_momentary_release,
            },
            {
                "combo": s.hotkey_panic,
                "mode": "toggle",
                "on_press": self._hk_panic,
                "always": True,
            },
        ]
        self._invalid_combos = self.hotkey_manager.configure(specs)
        self._show_hotkeys()

    def _show_hotkeys(self) -> None:
        """Fill the labels that list the shortcuts. A UI rebuild calls only this:
        restarting the keyboard listener would forget the keys held."""
        s = self.settings
        invalid = self._invalid_combos
        problems = [self._t("invalid_combos", x=", ".join(invalid))] if invalid else []
        # The status bar lists only the shortcuts that will actually fire, each
        # once: a settings file may give one combination to two actions (the
        # dialog refuses it, a file edited by hand or saved by 0.5.2 does not).
        active: list[str] = []
        seen: list[frozenset[object]] = []
        for combo in (s.hotkey_auto_toggle, s.hotkey_auto_momentary, s.hotkey_panic):
            keys = parse_combo(combo.strip()) if combo else None
            if keys is None:
                continue
            if keys in seen:
                problems.append(self._t("combo_in_use", x=combo.strip()))
            else:
                seen.append(keys)
                active.append(combo)
        hk_tab = self.tabs.get("HotkeysTab")
        if isinstance(hk_tab, HotkeysTab):
            hk_tab.set_error("\n".join(problems))
        if self.status_bar:
            self.status_bar.set_hotkeys(active)

    # -------- Auto mode: single entry point --------

    def request_auto(self, on: bool, *, notify: bool = True, generation: int | None = None) -> None:
        """Start or stop auto mode from any UI control or hotkey (main thread).

        ``generation`` is the engine generation read when a shortcut asked for
        the start; a stop since then (panic, key released) cancels the start.
        """
        if not on:
            self._armed = None
            self.clicker.set_auto(False)
            self._mirror_auto_state()
            return
        if self.clicker.auto_running.is_set():
            return
        self._auto_error = False
        if generation is None:
            generation = self.clicker.auto_generation
        if self._pointer_over_window() and not self._clicks_go_to_positions():
            self._armed = _ArmedStart(generation, notify, time.monotonic())
        else:
            self._start_auto(generation, notify=notify)
        self._mirror_auto_state()

    def _start_auto(self, generation: int, *, notify: bool) -> None:
        self._armed = None
        # A number still being typed counts: the rate on screen is the one used.
        for tab in self.tabs.values():
            tab.apply_typed_values()
        # A stop or panic since the request (even from a listener thread) wins.
        self.clicker.set_auto(True, expected_generation=generation)
        if notify and self.clicker.auto_running.is_set():
            self._maybe_notify(self._t("app_title"), self._t("notif_auto_started"))

    def _auto_targets_changed(self) -> None:
        """Positions turned off or emptied while running: clicks would now go
        where the pointer is, i.e. on our own window. Restart through the
        armed logic so they wait until the pointer leaves."""
        if self.clicker.auto_running.is_set() and not self._clicks_go_to_positions():
            self.request_auto(False)
            self.request_auto(True, notify=False)

    def _armed_start_due(self) -> bool:
        armed = self._armed
        if armed is None:
            return False
        if not self._pointer_over_window():
            return True
        # XWayland stops tracking the pointer once it is over a native Wayland
        # window, so "still over our window" may never change there.
        waited_ms = (time.monotonic() - armed.since) * 1000
        return (
            self.capabilities.display_server == "wayland" and waited_ms >= ARMED_START_FALLBACK_MS
        )

    def _pointer_over_window(self) -> bool:
        x, y = self.root.winfo_pointerxy()
        # The raw Tcl call: tkinter's winfo_containing raises on combobox popdowns.
        return bool(self.root.tk.call("winfo", "containing", x, y))

    def _clicks_go_to_positions(self) -> bool:
        """Read from Settings: a tab changes them, calls ``targets_changed``,
        and only then hands the change to the engine."""
        return self.settings.auto_use_positions and bool(self.settings.auto_positions)

    def _mirror_auto_state(self) -> None:
        auto_tab = self.tabs.get("AutoTab")
        if isinstance(auto_tab, AutoTab):
            shown = self.clicker.auto_running.is_set() or self._armed is not None
            if auto_tab.auto_var.get() != shown:
                auto_tab.auto_var.set(shown)

    # -------- Other threads -> Tk thread --------

    def post(self, task: Callable[[], None]) -> None:
        """Have the Tk thread run ``task`` soon. Thread-safe; never waits."""
        self._ui_queue.put(task)

    def _poll_ui_queue(self) -> None:
        busy = True
        try:
            busy = self._drain_ui_queue() or self._is_active()
        finally:
            if not self._closed:
                delay = UI_QUEUE_POLL_MS if busy else UI_QUEUE_IDLE_POLL_MS
                self.root.after(delay, self._poll_ui_queue)

    def _drain_ui_queue(self) -> bool:
        """Run the posted tasks; return whether there was anything to do."""
        ran = False
        while not self._closed:
            try:
                task = self._ui_queue.get_nowait()
            except queue.Empty:
                break
            ran = True
            task()
        if self._closed:
            return ran
        try:
            event = self._button_events.popleft()
        except IndexError:
            return ran
        self._dispatch_button_seen(*event)
        return True

    # -------- Hotkeys (called on the keyboard listener thread) --------
    # Stops act on the engine right here; starts need the pointer position,
    # which only the Tk thread can read. Each stop posts a follow-up
    # (_after_listener_stop).

    def _hk_toggle_auto(self) -> None:
        if self.clicker.auto_running.is_set():
            self.clicker.set_auto(False)
            self.post(lambda: self._after_listener_stop(notify_key="notif_auto_stopped"))
        else:
            generation = self.clicker.auto_generation
            self.post(lambda: self._toggle_auto_from_hotkey(generation))

    def _after_listener_stop(self, *, panic: bool = False, notify_key: str | None = None) -> None:
        """Finish on the Tk thread a stop a listener thread made.

        Whatever the Tk thread started in between is stopped too (an armed
        start, a restart by ``_auto_targets_changed``). Nothing else is: a
        stop bumps the engine generation, and a second one here would cancel
        the start a shortcut requested after the first (its task comes later
        in the queue): a hold-to-click key released and pressed again, even
        several times before this runs, must click again.
        """
        self._armed = None
        if self.clicker.auto_running.is_set():
            if panic:
                self.clicker.panic_stop()
            else:
                self.clicker.set_auto(False)
        self._mirror_auto_state()
        if notify_key:
            self._maybe_notify(self._t("app_title"), self._t(notify_key))

    def _toggle_auto_from_hotkey(self, generation: int | None = None) -> None:
        if self.clicker.auto_running.is_set():
            self.request_auto(False)
            self._maybe_notify(self._t("app_title"), self._t("notif_auto_stopped"))
        elif self._armed is not None:
            self.request_auto(False)
        else:
            self.request_auto(True, generation=generation)

    def _hk_momentary_press(self) -> None:
        generation = self.clicker.auto_generation
        self.post(lambda: self.request_auto(True, notify=False, generation=generation))

    def _hk_momentary_release(self) -> None:
        self.clicker.set_auto(False)
        self.post(self._after_listener_stop)

    def _hk_panic(self) -> None:
        # panic_stop() also invalidates any armed or posted start (generation check).
        was_active = self._is_active()
        self._armed = None
        self.clicker.panic_stop()
        notify_key = "notif_panic" if was_active else None
        self.post(lambda: self._after_listener_stop(panic=True, notify_key=notify_key))

    def _is_active(self) -> bool:
        return (
            self._armed is not None
            or self.clicker.auto_running.is_set()
            or self.clicker.holding.is_set()
        )

    def _panic(self) -> None:
        was_active = self._is_active()
        self._armed = None
        self.clicker.panic_stop()
        self._mirror_auto_state()
        if was_active:
            self._maybe_notify(self._t("app_title"), self._t("notif_panic"))

    # -------- Engine -> UI callbacks --------

    def _on_button_seen(self, x, y, button, pressed):
        self._button_events.append((x, y, button, pressed))

    def _dispatch_button_seen(self, x, y, button, pressed):
        test_tab = self.tabs.get("TestTab")
        if isinstance(test_tab, TestTab):
            test_tab.update_event(x, y, button, pressed)

    def _on_auto_stopped(self, reason: str) -> None:
        def update() -> None:
            self._mirror_auto_state()
            if reason == "limit":
                self._maybe_notify(
                    self._t("app_title"), self._t("notif_limit", n=self.settings.auto_click_limit)
                )
            elif reason == "error":
                self._auto_error = True
                self._maybe_notify(self._t("app_title"), self._t("status_auto_error"))

        self.post(update)

    # -------- Tick --------

    def _tick(self) -> None:
        try:
            self._refresh_state()
        finally:
            self.root.after(TICK_INTERVAL_MS, self._tick)

    def _refresh_state(self) -> None:
        armed = self._armed
        if armed is not None and self._armed_start_due():
            self._start_auto(armed.generation, notify=armed.notify)
        self._mirror_auto_state()
        if not self.status_bar:
            return
        active = True
        if self.clicker.auto_running.is_set():
            extra = ""
            limit = self.clicker.auto_click_limit
            if limit > 0:
                extra = f" ({self.clicker.auto_session_count}/{limit})"
            status = self._t("status_auto") + extra
        elif self._armed is not None:
            status = self._t("status_auto_armed")
        elif self.clicker.holding.is_set():
            status = self._t("status_clicking")
        else:
            active = False
            transient = self._transient_status
            if transient is not None and time.monotonic() < transient[1]:
                status = transient[0]
            elif self._auto_error:
                status = self._t("status_auto_error")
            elif not self.clicker.hold_enabled.is_set():
                status = self._t("status_hold_disabled")
            else:
                status = self._t("status_waiting")
        self.status_bar.set_status(status)
        self.status_bar.set_count(self.clicker.click_count)
        app_title = self._t("app_title")
        self._set_title(
            TITLE_ACTIVE_FORMAT.format(status=status, app=app_title) if active else app_title
        )

        # Cursor in test tab
        try:
            x, y = self.clicker.controller.position
        except (OSError, ValueError):
            pass
        else:
            test_tab = self.tabs.get("TestTab")
            if isinstance(test_tab, TestTab):
                test_tab.update_cursor(int(x), int(y))

    def _set_title(self, title: str) -> None:
        # The title is the activity indicator visible in the taskbar/window list.
        if title != self._title:
            self._title = title
            self.root.title(title)

    def _report_callback_exception(
        self, exc_type: type[BaseException], exc: BaseException, tb: TracebackType | None
    ) -> None:
        # _tick reschedules itself even when it fails: log a repeating error once.
        key = f"{exc_type.__name__}: {exc}"
        if key == self._last_callback_error:
            return
        self._last_callback_error = key
        logger.error("unhandled exception in a Tk callback", exc_info=(exc_type, exc, tb))

    # -------- Shutdown --------

    def _on_close(self) -> None:
        if self._closed:  # two signals at once, or a signal while the window closes
            return
        self._closed = True
        logger.info("shutdown requested, closing app")
        # Each step runs even if an earlier one raised: the clicker shutdown is
        # what releases a held mouse button.
        try:
            # Closing confirms a number still being typed, as leaving its field does.
            for tab in self.tabs.values():
                tab.apply_typed_values()
            self.hotkey_manager.stop()
        finally:
            try:
                self.clicker.shutdown()
            finally:
                try:
                    cleanup_socket()
                finally:
                    self.root.destroy()


@dataclass(frozen=True)
class _ArmedStart:
    """A requested auto start waiting for the pointer to leave the window."""

    generation: int  # engine generation at request time; a later stop cancels
    notify: bool
    since: float  # time.monotonic()
