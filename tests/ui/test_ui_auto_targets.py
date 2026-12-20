"""Turning position cycling off, or emptying the list, while auto mode runs.

The clicks would then go where the pointer is: on the control just clicked.
Auto mode must be stopped before anything slow happens (the settings save
ends with an ``fsync``). ``gui`` tests (opt-in, only under ``xvfb-run``, see
conftest).
"""

from __future__ import annotations

import os

import pytest

pytestmark = pytest.mark.gui

POSITIONS = [[5, 5], [9, 9]]


@pytest.fixture
def cycling_app(make_app):
    """Auto mode cycling through positions, pointer over the window."""
    app = make_app({"language": "en", "auto_use_positions": True, "auto_positions": POSITIONS})
    app._pointer_over_window = lambda: True
    app.request_auto(True)
    assert app.clicker.auto_running.is_set(), "precondition: positions mode starts at once"
    return app


@pytest.fixture
def clicking_at_pointer_during_saves(monkeypatch):
    """For each save reaching the disk: could the engine click at the pointer
    at that moment? Returns ``watch(app)``, which gives the list filled."""
    seen: list[bool] = []
    apps = []
    real_fsync = os.fsync

    def fsync(fd: int) -> None:
        clicker = apps[0].clicker
        cycling = clicker._use_positions and bool(clicker._positions)
        seen.append(clicker.auto_running.is_set() and not cycling)
        real_fsync(fd)

    def watch(app) -> list[bool]:
        apps.append(app)
        monkeypatch.setattr("os.fsync", fsync)
        return seen

    return watch


class TestStopComesBeforeTheSave:
    def test_unticking_position_cycling(self, cycling_app, clicking_at_pointer_during_saves):
        app = cycling_app
        auto = app.tabs["AutoTab"]
        during_saves = clicking_at_pointer_during_saves(app)

        auto.use_positions_var.set(False)
        auto._on_use_positions_change()

        assert during_saves == [False], "one save, made once auto mode no longer clicks"
        assert app.clicker.auto_running.is_set() is False, "no click on our own window"
        assert app._armed is not None, "the start waits for the pointer to leave"
        assert app.clicker._use_positions is False, "the engine no longer cycles"

    def test_clearing_the_positions(self, cycling_app, clicking_at_pointer_during_saves):
        app = cycling_app
        during_saves = clicking_at_pointer_during_saves(app)

        app.tabs["PositionsTab"]._clear()

        assert during_saves == [False], "one save, made once auto mode no longer clicks"
        assert app._armed is not None, "the start waits for the pointer to leave"
        assert app.clicker.positions == [], "the engine list is emptied"

    def test_removing_the_last_position(self, make_app, clicking_at_pointer_during_saves):
        app = make_app({"language": "en", "auto_use_positions": True, "auto_positions": [[5, 5]]})
        app._pointer_over_window = lambda: True
        app.request_auto(True)
        positions = app.tabs["PositionsTab"]
        positions.pos_listbox.selection_set(0)
        during_saves = clicking_at_pointer_during_saves(app)

        positions._remove()

        assert during_saves == [False], "one save, made once auto mode no longer clicks"
        assert app._armed is not None, "the start waits for the pointer to leave"


def _auto_running_when_called(app, setter: str) -> list[bool]:
    """Fills with whether auto mode was running at each call of an engine setter."""
    running: list[bool] = []
    real = getattr(app.clicker, setter)

    def probe(*args) -> None:
        running.append(app.clicker.auto_running.is_set())
        real(*args)

    setattr(app.clicker, setter, probe)
    return running


class TestStopComesBeforeTheEngineIsTold:
    """Told first, the engine would click at the pointer until the stop."""

    def test_unticking_position_cycling(self, cycling_app):
        app = cycling_app
        auto = app.tabs["AutoTab"]
        running = _auto_running_when_called(app, "set_use_positions")

        auto.use_positions_var.set(False)
        auto._on_use_positions_change()

        assert running == [False], "auto mode is stopped before the engine stops cycling"

    def test_clearing_the_positions(self, cycling_app):
        app = cycling_app
        running = _auto_running_when_called(app, "set_positions")

        app.tabs["PositionsTab"]._clear()

        assert running == [False], "auto mode is stopped before the engine list is emptied"

    def test_ticking_position_cycling_does_not_stop_a_running_auto_mode(self, make_app):
        app = make_app({"language": "en", "auto_positions": POSITIONS})
        app._pointer_over_window = lambda: False
        app.request_auto(True)
        auto = app.tabs["AutoTab"]
        running = _auto_running_when_called(app, "set_use_positions")

        auto.use_positions_var.set(True)
        auto._on_use_positions_change()

        assert running == [True], "clicks that get targets need no stop"
        assert app.clicker.auto_running.is_set(), "auto mode goes on"


class TestPositionsStayInStep:
    """Settings, engine, list and file after each button of the Positions tab."""

    def test_remove_keeps_the_others_and_goes_on_cycling(self, cycling_app, saved_config):
        app = cycling_app
        positions = app.tabs["PositionsTab"]
        positions.pos_listbox.selection_set(0)

        positions._remove()

        assert app.clicker.positions == [(9, 9)], "the engine keeps the other position"
        assert app.settings.auto_positions == [(9, 9)], "the settings too"
        assert saved_config()["auto_positions"] == [[9, 9]], "and the file"
        assert positions.pos_listbox.size() == 1, "the list shows one row"
        assert app.clicker.auto_running.is_set(), "positions remain: auto mode goes on"

    def test_remove_restarts_the_cycle_at_the_first_position(self, make_app):
        app = make_app({"language": "en", "auto_positions": [[5, 5], [9, 9], [13, 13]]})
        positions = app.tabs["PositionsTab"]
        positions.pos_listbox.selection_set(2)
        app.clicker._pos_idx = 2

        positions._remove()

        assert app.clicker.positions == [(5, 5), (9, 9)], "precondition: the row is removed"
        assert app.clicker._pos_idx == 0, "the next click goes to the first position"

    def test_added_position_restarts_the_cycle_at_the_first_position(self, make_app):
        app = make_app({"language": "en", "auto_positions": [[5, 5], [9, 9]]})
        app.clicker.controller.position = (40, 60)
        app.clicker._pos_idx = 1

        app.tabs["PositionsTab"]._capture_position()

        assert app.clicker.positions == [(5, 5), (9, 9), (40, 60)], "precondition: it is added"
        assert app.clicker._pos_idx == 0, "the next click goes to the first position"

    def test_captured_position_is_added_everywhere(self, make_app, saved_config):
        app = make_app({"language": "en", "auto_positions": [[5, 5]]})
        app.clicker.controller.position = (40, 60)
        positions = app.tabs["PositionsTab"]

        positions._capture_position()

        assert app.clicker.positions == [(5, 5), (40, 60)], "appended in the engine"
        assert app.settings.auto_positions == [(5, 5), (40, 60)], "in the settings"
        assert saved_config()["auto_positions"] == [[5, 5], [40, 60]], "and in the file"
        assert positions.pos_listbox.size() == 2, "the list shows both rows"

    def test_ticking_position_cycling_reaches_engine_and_file(self, make_app, saved_config):
        app = make_app({"language": "en", "auto_positions": POSITIONS})
        auto = app.tabs["AutoTab"]

        auto.use_positions_var.set(True)
        auto._on_use_positions_change()

        assert app.clicker._use_positions is True, "the engine cycles"
        assert app.settings.auto_use_positions is True, "the setting follows"
        assert saved_config()["auto_use_positions"] is True, "and it is saved"
