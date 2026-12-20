"""Settings dataclass: validators, atomic save, schema migrations.

These tests target the most security/integrity-sensitive module of the app:
the persistence layer must (a) reject malformed user input gracefully,
(b) never corrupt the on-disk config under crash, (c) survive future schema
changes via the migration registry.
"""

from __future__ import annotations

import json
import logging
import os
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

import pytest

from pyautoclick.core import limits
from pyautoclick.persistence.settings import (
    CURRENT_CONFIG_VERSION,
    Settings,
    migrate_to_current,
)

# ----------------------------------------------------------------------
# load() defaults / missing file
# ----------------------------------------------------------------------


def test_load_returns_defaults_when_no_config_file(tmp_config_dir: Path) -> None:
    """A fresh user environment must not crash; defaults must apply."""
    s = Settings.load()
    assert s.cps == 15, "default cps must be 15"
    assert s.trigger == "button8", "default trigger must be button8"
    assert s.theme == "dark", "default theme must be dark"
    assert s.language is None, "language must be None until first detect"
    assert s.config_version == CURRENT_CONFIG_VERSION, "a new config carries the current version"


def test_load_returns_defaults_when_config_is_empty(tmp_config_dir, write_config) -> None:
    """An empty JSON object must yield all defaults, not crash."""
    write_config({})
    s = Settings.load()
    assert s.cps == 15, "empty config must yield default cps"


def test_load_returns_defaults_when_config_is_corrupt(tmp_config_dir: Path) -> None:
    """A truncated/malformed JSON file must NOT crash the app."""
    cfg = tmp_config_dir / "config.json"
    cfg.write_text("{ not valid json")
    s = Settings.load()
    assert s.cps == 15, "corrupt JSON must fallback to defaults"


def test_load_returns_defaults_when_config_is_not_a_mapping(tmp_config_dir, write_config) -> None:
    """A JSON array at root must not be accepted as Settings."""
    cfg = tmp_config_dir / "config.json"
    cfg.write_text(json.dumps([1, 2, 3]))
    s = Settings.load()
    assert s.cps == 15, "non-mapping root must fallback to defaults"


# ----------------------------------------------------------------------
# Field-level validators (the heart of CAC40 input hardening)
# ----------------------------------------------------------------------


@pytest.mark.parametrize("bad_value", ["fast", None, [], {}, True, False, 1.5])
def test_load_rejects_non_int_cps(tmp_config_dir, write_config, bad_value) -> None:
    """Any non-int cps must fall back to default 15."""
    write_config({"cps": bad_value})
    s = Settings.load()
    assert s.cps == 15, f"cps={bad_value!r} should fall back to default"


@pytest.mark.parametrize(("out_of_range", "clamped"), [(-1, 1), (0, 1), (201, 200), (10**30, 200)])
def test_load_clamps_out_of_range_cps(tmp_config_dir, write_config, out_of_range, clamped) -> None:
    """An int outside [1, 200] keeps the user's intent: nearest bound, not the default."""
    write_config({"cps": out_of_range})
    s = Settings.load()
    assert s.cps == clamped, f"cps={out_of_range} must clamp to {clamped}"


@pytest.mark.parametrize(
    ("name", "raw", "expected"),
    [
        ("hold_jitter_ms", 10**9, 10_000),
        ("auto_interval_ms", 900_000, 600_000),
        ("auto_interval_ms", 0, 1),
        ("auto_press_ms", 10**13, 60_000),
        ("auto_jitter_ms", -3, 0),
        ("auto_click_limit", 10**9, 10_000_000),
    ],
)
def test_load_clamps_every_bounded_field(tmp_config_dir, write_config, name, raw, expected) -> None:
    """A slow 15 min interval must not come back as the 100 ms default."""
    write_config({name: raw})
    s = Settings.load()
    assert getattr(s, name) == expected, f"{name}={raw} must clamp to {expected}"


def test_every_value_inside_the_bounds_round_trips(tmp_config_dir) -> None:
    """Any value the UI can produce (clamped to the shared bounds) survives save/load."""
    from pyautoclick.core.limits import SETTING_BOUNDS

    s = Settings()
    for name, bounds in SETTING_BOUNDS.items():
        setattr(s, name, bounds.hi)
    s.save()
    assert Settings.load() == s, "upper bounds must round-trip"

    for name, bounds in SETTING_BOUNDS.items():
        setattr(s, name, bounds.lo)
    s.save()
    assert Settings.load() == s, "lower bounds must round-trip"


@pytest.mark.parametrize("good", [1, 15, 50, 100, 200])
def test_load_accepts_valid_cps(tmp_config_dir, write_config, good) -> None:
    """All boundary values inside [1, 200] must be preserved."""
    write_config({"cps": good})
    s = Settings.load()
    assert s.cps == good, f"cps={good} is inside the bounds and must be kept"


@pytest.mark.parametrize("bad", ["button42", "left_extra", "", 8, None, []])
def test_load_rejects_unknown_trigger(tmp_config_dir, write_config, bad) -> None:
    """An unknown trigger key must fall back to default button8."""
    write_config({"trigger": bad})
    s = Settings.load()
    assert s.trigger == "button8", f"trigger={bad!r} should fallback"


@pytest.mark.parametrize("name", ["action", "auto_action"])
@pytest.mark.parametrize("bad", ["banana", "button8", "", "LEFT", "../left", 1, None, [], {}])
def test_load_rejects_unknown_action(tmp_config_dir, write_config, name, bad) -> None:
    """Only a button the engine can click is accepted; a trigger-only key is not one."""
    write_config({name: bad})
    s = Settings.load()
    assert getattr(s, name) == "left", f"{name}={bad!r} must fall back to 'left'"


@pytest.mark.parametrize("name", ["action", "auto_action"])
@pytest.mark.parametrize("good", ["left", "right", "middle"])
def test_load_accepts_every_action(tmp_config_dir, write_config, name, good) -> None:
    write_config({name: good, "trigger": "button8"})
    s = Settings.load()
    assert getattr(s, name) == good, f"{name}={good!r} is a valid action and must be kept"


@pytest.mark.parametrize("name", ["hold_enabled", "auto_use_positions", "notify_enabled"])
@pytest.mark.parametrize("bad", ["no", "true", "", 0, 1, 1.0, None, [], {}])
def test_load_rejects_non_boolean_flag(tmp_config_dir, write_config, name, bad) -> None:
    """A truthy string such as "no" must not switch a flag on."""
    write_config({name: bad})
    s = Settings.load()
    assert getattr(s, name) is getattr(Settings(), name), f"{name}={bad!r} must keep the default"


@pytest.mark.parametrize("name", ["hold_enabled", "auto_use_positions", "notify_enabled"])
@pytest.mark.parametrize("value", [True, False])
def test_load_accepts_boolean_flag(tmp_config_dir, write_config, name, value) -> None:
    write_config({name: value})
    s = Settings.load()
    assert getattr(s, name) is value, f"{name}={value} must be kept"


@pytest.mark.parametrize("name", ["hotkey_auto_toggle", "hotkey_auto_momentary", "hotkey_panic"])
@pytest.mark.parametrize("bad", [5, 1.5, True, None, [], ["<ctrl>", "a"], {}])
def test_load_rejects_non_string_hotkey(tmp_config_dir, write_config, name, bad) -> None:
    """HotkeyManager parses strings only: any other type would crash it at start-up."""
    write_config({name: bad})
    s = Settings.load()
    assert getattr(s, name) == getattr(Settings(), name), f"{name}={bad!r} must keep the default"


@pytest.mark.parametrize("name", ["hotkey_auto_toggle", "hotkey_auto_momentary", "hotkey_panic"])
def test_load_keeps_disabled_hotkey(tmp_config_dir, write_config, name) -> None:
    write_config({name: ""})
    s = Settings.load()
    assert getattr(s, name) == "", f'{name}="" means disabled and must not come back as default'


@pytest.mark.parametrize("bad", ["super_dark", "auto", None, 1, []])
def test_load_rejects_unknown_theme(tmp_config_dir, write_config, bad) -> None:
    """Theme must be 'dark' or 'light'."""
    write_config({"theme": bad})
    s = Settings.load()
    assert s.theme == "dark", f"theme={bad!r} should fallback"


@pytest.mark.parametrize("bad", ["es-ES", "english", "ZH", 1, [], {}])
def test_load_rejects_unknown_language(tmp_config_dir, write_config, bad) -> None:
    """Language must be None or one of the supported codes."""
    write_config({"language": bad})
    s = Settings.load()
    assert s.language is None, f"language={bad!r} should fallback"


def test_load_accepts_none_language(tmp_config_dir, write_config) -> None:
    """``null`` (None) is a valid value meaning 'auto-detect'."""
    write_config({"language": None})
    s = Settings.load()
    assert s.language is None, "null means 'detect at first launch' and must stay None"


@pytest.mark.parametrize("good", ["en", "fr", "es", "ar", "he", "zh"])
def test_load_accepts_supported_languages(tmp_config_dir, write_config, good) -> None:
    write_config({"language": good})
    s = Settings.load()
    assert s.language == good, f"supported language {good!r} must be kept"


@pytest.mark.parametrize(
    "bad_positions",
    [
        "not a list",
        {"x": 1},
        [{"x": 1, "y": 2}],  # not a [x, y] pair
        [[1, 2, 3]],  # too many coords
        [[1]],  # too few
        [["1", "2"]],  # str not int
        [[1.5, 2.5]],  # float not int
        [[True, False]],  # bool is not a coordinate
        [None],
    ],
)
def test_load_rejects_malformed_positions(tmp_config_dir, write_config, bad_positions) -> None:
    """Positions must be a list of [int, int] pairs."""
    write_config({"auto_positions": bad_positions})
    s = Settings.load()
    assert s.auto_positions == [], f"positions={bad_positions!r} should fallback to []"


def test_load_keeps_valid_positions_next_to_a_bad_one(tmp_config_dir, write_config) -> None:
    """One malformed entry must not wipe every saved position."""
    write_config({"auto_positions": [[1, 2], "junk", [3, 4], [5]]})
    s = Settings.load()
    assert s.auto_positions == [(1, 2), (3, 4)], "valid positions must survive"


def test_load_converts_lists_to_tuples_for_positions(tmp_config_dir, write_config) -> None:
    """JSON has no tuple type; loader must convert [x, y] arrays to tuples."""
    write_config({"auto_positions": [[100, 200], [300, 400]]})
    s = Settings.load()
    assert s.auto_positions == [(100, 200), (300, 400)], "both positions must load in order"
    assert all(isinstance(p, tuple) for p in s.auto_positions), "positions must be tuples"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ([40000, 100], (32767, 100)),
        ([100, 40000], (100, 32767)),
        ([-40000, 5], (-32768, 5)),
        ([10**30, -(10**30)], (32767, -32768)),
        ([32768, -32769], (32767, -32768)),
    ],
)
def test_load_clamps_out_of_range_position(tmp_config_dir, write_config, raw, expected) -> None:
    """Beyond 16 bits the X11 pointer move raises, and auto mode would stop on 'input error'."""
    write_config({"auto_positions": [raw]})
    s = Settings.load()
    assert s.auto_positions == [expected], f"position {raw} must clamp to {expected}"


def test_load_keeps_positions_on_the_bounds(tmp_config_dir, write_config) -> None:
    lo, hi = limits.POSITION_COORDINATE.lo, limits.POSITION_COORDINATE.hi
    write_config({"auto_positions": [[lo, hi], [hi, lo], [0, 0], [-5, -7]]})
    s = Settings.load()
    assert s.auto_positions == [(lo, hi), (hi, lo), (0, 0), (-5, -7)], (
        "coordinates inside the bounds, negative ones included, are kept as they are"
    )


def test_out_of_range_position_does_not_drop_the_others(tmp_config_dir, write_config) -> None:
    write_config({"auto_positions": [[100, 100], [40000, 100], "junk", [7, 8]]})
    s = Settings.load()
    assert s.auto_positions == [(100, 100), (32767, 100), (7, 8)], (
        "one out-of-range entry is clamped and one malformed entry dropped; the rest survive"
    )


def test_clamped_position_is_logged(tmp_config_dir, write_config, caplog) -> None:
    write_config({"auto_positions": [[40000, 100]]})
    with caplog.at_level(logging.WARNING, logger="pyautoclick.persistence.settings"):
        Settings.load()
    messages = [r.getMessage() for r in caplog.records if "40000" in r.getMessage()]
    assert len(messages) == 1, "the clamp must be reported once, naming the saved value"
    assert "32767" in messages[0], "the warning must name the value used instead"


def test_clamped_position_round_trips(tmp_config_dir, write_config) -> None:
    write_config({"auto_positions": [[99999999999999999999999, 1]]})
    s = Settings.load()
    s.save()
    assert Settings.load().auto_positions == [(32767, 1)], "the clamped value is what gets saved"


def test_load_partial_config_keeps_other_defaults(tmp_config_dir, write_config) -> None:
    """A config providing only some keys must keep defaults for the rest."""
    write_config({"cps": 50, "theme": "light"})
    s = Settings.load()
    assert s.cps == 50, "the provided cps must be applied"
    assert s.theme == "light", "the provided theme must be applied"
    assert s.trigger == "button8", "unspecified field must keep default"
    assert s.hold_enabled is True, "unspecified boolean must keep its default"


def test_load_silently_ignores_unknown_keys(tmp_config_dir, write_config) -> None:
    """Forward compatibility: unknown keys (e.g. from a newer version) must not crash."""
    write_config({"cps": 25, "future_feature_flag": True, "another": [1, 2]})
    s = Settings.load()
    assert s.cps == 25, "known keys must load next to unknown ones"


# ----------------------------------------------------------------------
# Atomic save
# ----------------------------------------------------------------------


def test_save_creates_config_file(tmp_config_dir: Path) -> None:
    s = Settings.load()
    s.cps = 42
    s.save()
    assert (tmp_config_dir / "config.json").exists(), "save must create the file"


def test_save_is_atomic_no_temp_files_left(tmp_config_dir: Path) -> None:
    """A successful save must not leave .config-XXXX.tmp siblings around."""
    s = Settings.load()
    s.cps = 99
    s.save()
    leftovers = [p.name for p in tmp_config_dir.iterdir() if p.name.startswith(".config-")]
    assert leftovers == [], f"atomic save left temp files: {leftovers}"


def test_save_then_load_is_identity(tmp_config_dir: Path) -> None:
    """Roundtrip must preserve exactly every field value."""
    s = Settings.load()
    s.cps = 33
    s.theme = "light"
    s.language = "fr"
    s.auto_positions = [(10, 20), (30, 40)]
    s.hotkey_auto_toggle = "<ctrl>+<alt>+t"
    s.save()

    s2 = Settings.load()
    assert s2 == s, f"roundtrip lost data:\n  saved={s}\n loaded={s2}"


def test_save_overwrites_existing_file(tmp_config_dir: Path) -> None:
    """Saving twice must replace the previous JSON, not append/append."""
    s = Settings.load()
    s.cps = 10
    s.save()
    first_size = (tmp_config_dir / "config.json").stat().st_size

    s.cps = 100
    s.save()
    second_size = (tmp_config_dir / "config.json").stat().st_size

    assert second_size > 0, "second save produced empty file"
    s3 = Settings.load()
    assert s3.cps == 100, "second save must have replaced the file"
    # File size delta should reflect the int width change, not doubling
    assert second_size < first_size * 2, "save appears to have appended, not replaced"


def test_save_preserves_existing_file_on_io_error(tmp_config_dir: Path, monkeypatch) -> None:
    """If save fails mid-write, the previous config.json must remain intact.

    Simulates a disk error during the rename phase.
    """
    s = Settings.load()
    s.cps = 50
    s.save()
    original_bytes = (tmp_config_dir / "config.json").read_bytes()

    # Force os.replace to fail
    def _fail_replace(src, dst):
        raise OSError("simulated disk full")

    monkeypatch.setattr(os, "replace", _fail_replace)

    s.cps = 99
    with pytest.raises(OSError, match="simulated"):
        s.save()

    assert (tmp_config_dir / "config.json").read_bytes() == original_bytes, (
        "a failed save must leave the previous file untouched"
    )
    # No leftover temp files (we still want cleanup on failure)
    leftovers = [p.name for p in tmp_config_dir.iterdir() if p.name.startswith(".config-")]
    assert leftovers == [], f"failed save left temp files: {leftovers}"


def test_save_syncs_a_sibling_temp_file_then_replaces(tmp_config_dir: Path, monkeypatch) -> None:
    """The three steps of rule 1.5, observed at the os boundary."""
    events: list[tuple[str, Path | None]] = []
    real_fsync, real_replace = os.fsync, os.replace

    def spy_fsync(fd: int) -> None:
        events.append(("fsync", None))
        real_fsync(fd)

    def spy_replace(src, dst) -> None:
        events.append(("replace", Path(src)))
        assert Path(src).stat().st_size > 0, "the temp file must be written before the replace"
        real_replace(src, dst)

    monkeypatch.setattr(os, "fsync", spy_fsync)
    monkeypatch.setattr(os, "replace", spy_replace)
    s = Settings()
    s.cps = 77

    s.save()

    assert [name for name, _ in events] == ["fsync", "replace"], (
        "data must reach the disk before the rename makes it the config"
    )
    source = events[1][1]
    assert source is not None, "the replace source must be recorded"
    assert source.parent.samefile(tmp_config_dir), (
        "the temp file must sit next to the config: a rename across filesystems is not atomic"
    )
    assert Settings.load().cps == 77, "the replaced file must hold the saved value"


def _symlink_or_skip(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"cannot create a symlink here: {exc}")


def test_save_through_symlink_writes_the_target_and_keeps_the_link(tmp_config_dir: Path) -> None:
    """A config kept in a dotfiles repository (stow, chezmoi) must stay a link."""
    dotfiles = tmp_config_dir.parent / "dotfiles"
    dotfiles.mkdir()
    target = dotfiles / "autoclicker.json"
    target.write_text('{"cps": 42}')
    link = tmp_config_dir / "config.json"
    _symlink_or_skip(link, target)
    s = Settings.load()
    s.cps = 43
    temp_dirs: list[str] = []
    real_mkstemp = tempfile.mkstemp

    def mkstemp(*args, **kwargs):
        temp_dirs.append(kwargs["dir"])
        return real_mkstemp(*args, **kwargs)

    with patch("tempfile.mkstemp", mkstemp):
        s.save()

    assert temp_dirs == [str(dotfiles)], (
        "the temp file is created next to the real file: a rename across filesystems fails"
    )
    assert link.is_symlink(), "saving must not replace the link by a regular file"
    assert json.loads(target.read_text())["cps"] == 43, "the link's target must get the new value"
    assert Settings.load().cps == 43, "the value must load back through the link"
    leftovers = [
        p.name for d in (tmp_config_dir, dotfiles) for p in d.iterdir() if ".tmp" in p.name
    ]
    assert leftovers == [], f"save through a link left temp files: {leftovers}"


def test_save_through_relative_symlink_resolves_from_the_link_directory(
    tmp_config_dir: Path,
) -> None:
    target = tmp_config_dir.parent / "shared.json"
    target.write_text('{"cps": 20}')
    link = tmp_config_dir / "config.json"
    _symlink_or_skip(link, Path("..") / "shared.json")
    s = Settings.load()
    s.cps = 21

    s.save()

    assert link.is_symlink(), "a relative link must be kept too"
    assert json.loads(target.read_text())["cps"] == 21, "a relative link resolves from its own dir"


def test_save_through_dangling_symlink_creates_the_target(tmp_config_dir: Path) -> None:
    """A link prepared before the first run points at a file that does not exist yet."""
    target = tmp_config_dir.parent / "not-yet.json"
    link = tmp_config_dir / "config.json"
    _symlink_or_skip(link, target)
    s = Settings.load()
    s.cps = 44

    s.save()

    assert link.is_symlink(), "the dangling link must be kept"
    assert json.loads(target.read_text())["cps"] == 44, "the save must create the link's target"


def test_save_through_symlink_into_a_missing_directory_raises_oserror(
    tmp_config_dir: Path,
) -> None:
    """The caller (App._commit) reports an OSError; the link must survive the failure."""
    link = tmp_config_dir / "config.json"
    _symlink_or_skip(link, tmp_config_dir.parent / "unmounted" / "config.json")

    with pytest.raises(OSError, match="unmounted"):
        Settings().save()

    assert link.is_symlink(), "a failed save must not replace the link"


def test_save_onto_a_symlink_loop_replaces_the_broken_link(tmp_config_dir: Path) -> None:
    """A link to itself has no target: the save must still succeed, without RuntimeError."""
    link = tmp_config_dir / "config.json"
    _symlink_or_skip(link, Path("config.json"))
    s = Settings()
    s.cps = 45

    s.save()

    assert not link.is_symlink(), "a link that leads nowhere is replaced by the real file"
    assert Settings.load().cps == 45, "the settings must be saved despite the loop"


_TWO_HOURS = 2 * 60 * 60


def _make_old(path: Path, *, follow_symlinks: bool = True) -> None:
    old = time.time() - _TWO_HOURS
    os.utime(path, (old, old), follow_symlinks=follow_symlinks)


def test_save_removes_stale_temp_file_left_by_a_killed_save(tmp_config_dir: Path) -> None:
    stale = tmp_config_dir / ".config-klhmql1t.tmp"
    stale.write_text('{"cps": 1')
    _make_old(stale)

    Settings().save()

    assert not stale.exists(), "a temp file from a save killed long ago must be removed"
    assert (tmp_config_dir / "config.json").exists(), "the save itself must still succeed"


def test_save_keeps_a_recent_temp_file(tmp_config_dir: Path) -> None:
    """A temp file a few seconds old may belong to a save that is still running."""
    recent = tmp_config_dir / ".config-a1b2c3d4.tmp"
    recent.write_text("{}")

    Settings().save()

    assert recent.exists(), "a recent temp file may be owned by a running save: keep it"


def test_save_never_removes_files_that_are_not_its_own_temp_files(tmp_config_dir: Path) -> None:
    """Old age alone is no reason: only the exact names mkstemp gives our temp files."""
    names = [
        ".config-notes.tmp",
        ".config-klhmql1t.tmp.bak",
        "x.config-klhmql1t.tmp",
        ".config-KLHMQL1T.tmp",
        ".config-klhm-l1t.tmp",
        "config.json.corrupt-20260101-000000",
        "pyautoclick.log",
        "app.lock",
    ]
    for name in names:
        (tmp_config_dir / name).write_text("user data")
        _make_old(tmp_config_dir / name)
    directory = tmp_config_dir / ".config-dir00000.tmp"
    directory.mkdir()
    (directory / "inside").write_text("user data")
    _make_old(directory)

    Settings().save()

    remaining = {p.name for p in tmp_config_dir.iterdir()}
    assert remaining == {*names, directory.name, "config.json"}, (
        "nothing but our own stale temp files may be removed from the config directory"
    )
    assert (directory / "inside").exists(), "a directory named like a temp file is left alone"


def test_save_does_not_follow_an_old_symlink_named_like_a_temp_file(tmp_config_dir: Path) -> None:
    precious = tmp_config_dir.parent / "precious.txt"
    precious.write_text("keep me")
    link = tmp_config_dir / ".config-linklink.tmp"
    _symlink_or_skip(link, precious)
    _make_old(precious)
    if os.utime in os.supports_follow_symlinks:
        _make_old(link, follow_symlinks=False)

    Settings().save()

    assert link.is_symlink(), "mkstemp never creates a link, so a link is not ours to remove"
    assert precious.read_text() == "keep me", "the link's target must be untouched"


def test_stale_temp_cleanup_also_covers_the_directory_of_a_symlink_target(
    tmp_config_dir: Path,
) -> None:
    """Temp files are created next to the real file: that is where a crash leaves them."""
    dotfiles = tmp_config_dir.parent / "dotfiles"
    dotfiles.mkdir()
    target = dotfiles / "autoclicker.json"
    target.write_text("{}")
    _symlink_or_skip(tmp_config_dir / "config.json", target)
    stale_next_to_target = dotfiles / ".config-zzzzzzzz.tmp"
    stale_from_older_version = tmp_config_dir / ".config-yyyyyyyy.tmp"
    unrelated = dotfiles / ".config-notes.tmp"
    for path in (stale_next_to_target, stale_from_older_version, unrelated):
        path.write_text("{}")
        _make_old(path)

    Settings().save()

    assert not stale_next_to_target.exists(), "stale temp file next to the target must go"
    assert not stale_from_older_version.exists(), "stale temp file in the config dir must go"
    assert unrelated.exists(), "another file of the dotfiles directory must be left alone"


def test_failing_stale_temp_cleanup_does_not_fail_the_save(tmp_config_dir: Path, monkeypatch):
    stale = tmp_config_dir / ".config-klhmql1t.tmp"
    stale.write_text("{}")
    _make_old(stale)

    def refuse(path, *args, **kwargs):
        raise PermissionError(f"cannot remove {path}")

    monkeypatch.setattr(os, "unlink", refuse)
    s = Settings()
    s.cps = 61

    s.save()

    assert Settings.load().cps == 61, "the settings are saved even when housekeeping fails"


# ----------------------------------------------------------------------
# Schema migrations
# ----------------------------------------------------------------------


def test_migrate_v0_to_current_no_op(tmp_config_dir, write_config) -> None:
    """A pre-v1 config (no config_version field) must load via the v0->v1 path."""
    # No config_version key = treated as v0
    write_config({"cps": 25, "theme": "light"})
    s = Settings.load()
    assert s.cps == 25, "a v0 file keeps its cps"
    assert s.theme == "light", "a v0 file keeps its theme"
    assert s.config_version == CURRENT_CONFIG_VERSION, "a v0 file is stamped with the version"


def test_migrate_unknown_future_version_falls_back_to_defaults(
    tmp_config_dir, write_config
) -> None:
    """A config_version > CURRENT must not crash; we attempt best-effort load."""
    # version=999 means "from the future" — no migration registered
    write_config({"config_version": 999, "cps": 50})
    s = Settings.load()
    assert s.cps == 50, "known fields of a newer config are still applied"


@pytest.mark.parametrize("version", [None, "1", "x", [], {}, True, -1, 1.0])
def test_invalid_config_version_does_not_crash_startup(tmp_config_dir, write_config, version):
    """A config_version of the wrong type used to raise TypeError in the migration loop."""
    write_config({"config_version": version, "cps": 40})
    s = Settings.load()
    assert s.cps == 40, f"config_version={version!r} must not discard the other settings"
    assert s.config_version == CURRENT_CONFIG_VERSION, "version must be re-stamped"


def test_migrate_to_current_stamps_version() -> None:
    """``migrate_to_current`` must always end with ``config_version == CURRENT``."""
    data = {"cps": 30}
    migrated = migrate_to_current(data, from_version=0)
    assert migrated["config_version"] == CURRENT_CONFIG_VERSION, "migration stamps the version"


# ----------------------------------------------------------------------
# Unreadable files: never crash, never destroy the user's file
# ----------------------------------------------------------------------


def _backups(cfg_dir: Path) -> list[Path]:
    return sorted(cfg_dir.glob("config.json.corrupt-*"))


@pytest.mark.parametrize(
    "content",
    [
        b"{ not valid json",
        b'{"cps": 40,}',  # trailing comma from a hand edit
        b"\xff\xfe{}",  # not UTF-8
        b"[" * 100_000 + b"]" * 100_000,  # nesting deep enough to hit the recursion limit
        b"[1, 2, 3]",  # not a mapping
    ],
)
def test_unreadable_config_is_moved_aside_not_overwritten(tmp_config_dir, content) -> None:
    cfg = tmp_config_dir / "config.json"
    cfg.write_bytes(content)

    s = Settings.load()
    s.save()

    backups = _backups(tmp_config_dir)
    assert s.cps == 15, "an unreadable file must yield the defaults"
    assert len(backups) == 1, "the unreadable file must be kept aside"
    assert backups[0].read_bytes() == content, "the backup must be byte-identical"


def test_missing_file_creates_no_backup(tmp_config_dir) -> None:
    Settings.load()
    assert _backups(tmp_config_dir) == [], "a first launch has nothing to back up"


def test_load_accepts_utf8_bom(tmp_config_dir) -> None:
    """Some editors (Notepad) prepend a BOM when the user hand-edits the file."""
    (tmp_config_dir / "config.json").write_bytes(b"\xef\xbb\xbf" + b'{"cps": 40}')
    s = Settings.load()
    assert s.cps == 40, "a BOM must not discard the settings"
    assert _backups(tmp_config_dir) == [], "a BOM file is readable, nothing to back up"


def test_two_unreadable_files_in_the_same_second_keep_both_backups(tmp_config_dir) -> None:
    cfg = tmp_config_dir / "config.json"
    cfg.write_text("{bad1")
    Settings.load()
    cfg.write_text("{bad2")
    Settings.load()

    contents = sorted(p.read_text() for p in _backups(tmp_config_dir))

    assert contents == ["{bad1", "{bad2"], "a second backup must not overwrite the first"


def test_unencodable_hotkey_falls_back_and_can_be_saved(tmp_config_dir) -> None:
    """A lone surrogate is valid JSON but cannot be written back as UTF-8."""
    (tmp_config_dir / "config.json").write_text('{"hotkey_panic": "\\ud800", "cps": 40}')

    s = Settings.load()
    s.save()

    assert s.hotkey_panic == "<ctrl>+<shift>+x", "the unencodable value falls back to default"
    assert Settings.load().cps == 40, "the other settings survive the save"


def test_failed_save_leaves_no_temp_file_whatever_the_error(tmp_config_dir) -> None:
    s = Settings()
    s.hotkey_panic = "\ud800"

    with pytest.raises(UnicodeEncodeError):
        s.save()

    leftovers = [p.name for p in tmp_config_dir.iterdir() if p.name.startswith(".config-")]
    assert leftovers == [], f"failed save left temp files: {leftovers}"


@pytest.mark.parametrize("same", ["right", "middle"])
def test_hold_action_equal_to_trigger_is_reset(tmp_config_dir, write_config, same) -> None:
    """The engine's own clicks would release the trigger and stop hold mode at once."""
    write_config({"trigger": same, "action": same})
    s = Settings.load()
    assert s.trigger == same, "the trigger is kept"
    assert s.action == "left", "the conflicting action falls back to 'left'"


def test_auto_action_equal_to_trigger_is_kept(tmp_config_dir, write_config) -> None:
    """The user's auto click is never rewritten; the trigger moves at run time instead."""
    from pyautoclick.core.buttons import effective_trigger

    write_config({"trigger": "right", "auto_action": "right"})
    s = Settings.load()

    assert s.auto_action == "right", "the auto action must be kept"
    assert effective_trigger(s.trigger, s.action, s.auto_action) != "right", "trigger moves"


def test_backup_failure_does_not_make_load_raise(tmp_config_dir, monkeypatch) -> None:
    cfg = tmp_config_dir / "config.json"
    cfg.write_text("{broken")

    def refuse(src, dst):
        raise PermissionError("read-only directory")

    monkeypatch.setattr("os.replace", refuse)
    s = Settings.load()

    assert s.cps == 15, "defaults when the file is unreadable"
    assert cfg.read_text() == "{broken", "the unreadable file stays where it was"


@pytest.mark.skipif(
    sys.platform == "win32" or not hasattr(os, "geteuid") or os.geteuid() == 0,
    reason="needs a POSIX user who can be denied search permission on a directory",
)
def test_load_survives_a_config_dir_without_search_permission(tmp_config_dir) -> None:
    """Up to Python 3.13, ``Path.exists`` raises EACCES instead of returning False."""
    (tmp_config_dir / "config.json").write_text('{"cps": 42}')
    tmp_config_dir.chmod(0o600)

    try:
        s = Settings.load()
    finally:
        tmp_config_dir.chmod(0o700)

    assert s.cps == 15, "an unreachable config must yield the defaults, not an exception"
    assert (tmp_config_dir / "config.json").read_text() == '{"cps": 42}', (
        "the file that could not be read must stay where it was"
    )
    assert _backups(tmp_config_dir) == [], "nothing can be moved inside an unsearchable dir"


def test_three_unreadable_files_in_one_second_keep_three_backups(tmp_config_dir, monkeypatch):
    monkeypatch.setattr("time.strftime", lambda *_a: "20260101-000000")
    cfg = tmp_config_dir / "config.json"
    for i in range(3):
        cfg.write_text(f"{{bad{i}")
        Settings.load()

    contents = sorted(p.read_text() for p in _backups(tmp_config_dir))

    assert contents == ["{bad0", "{bad1", "{bad2"], "no backup may overwrite another"


def test_misspelled_attribute_raises() -> None:
    """slots=True: a typo in a tab callback must fail loudly instead of never persisting."""
    s = Settings()
    with pytest.raises(AttributeError):
        s.auto_interval = 5  # type: ignore[attr-defined]


# ----------------------------------------------------------------------
# Legacy migration (FR labels -> stable keys)
# ----------------------------------------------------------------------


def test_legacy_french_trigger_label_is_migrated(tmp_config_dir, write_config) -> None:
    """A v0 config with French trigger label must be normalized to the stable key."""
    write_config({"trigger": "Bouton latéral arrière (8)"})
    s = Settings.load()
    assert s.trigger == "button8", "the French label must become the stable key"


def test_legacy_french_action_label_is_migrated(tmp_config_dir, write_config) -> None:
    write_config({"action": "Clic droit", "auto_action": "Clic milieu"})
    s = Settings.load()
    assert s.action == "right", "'Clic droit' must become 'right'"
    assert s.auto_action == "middle", "'Clic milieu' must become 'middle'"


# ----------------------------------------------------------------------
# Security: input never reaches the file system unsanitized
# ----------------------------------------------------------------------


def test_load_does_not_evaluate_arbitrary_strings(tmp_config_dir: Path) -> None:
    """A malicious config must NOT execute Python code (basic sanity)."""
    cfg = tmp_config_dir / "config.json"
    cfg.write_text("{\"cps\": \"__import__('os').system('echo pwned')\"}")
    s = Settings.load()
    assert s.cps == 15, "a string is rejected, never evaluated: default cps"


def test_load_handles_unicode_in_hotkeys(tmp_config_dir, write_config) -> None:
    """Unicode in hotkey strings must round-trip safely."""
    write_config({"hotkey_auto_toggle": "<ctrl>+<shift>+é"})
    s = Settings.load()
    assert s.hotkey_auto_toggle == "<ctrl>+<shift>+é", (
        "any encodable string is kept: HotkeyManager does the parsing"
    )
