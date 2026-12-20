"""Typed, validated settings dataclass with atomic JSON persistence.

Loading never raises: out-of-range numbers and saved positions are clamped to
the nearest bound, other invalid fields fall back to their default (each with a
warning), and a file that exists but cannot be read or parsed is moved aside as
``config.json.corrupt-<timestamp>`` so the next save cannot destroy it. The
on-disk format carries a ``config_version`` so future schema changes can apply
migrations on load.

Saving follows a symlinked ``config.json`` (a file kept in a dotfiles
repository stays a link) and removes the temp files a killed save left behind.
"""

from __future__ import annotations

import json
import logging
import os
import re
import stat
import tempfile
import time
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any, Literal, get_args

from pyautoclick.core.buttons import ACTION_BUTTONS, TRIGGER_BUTTONS
from pyautoclick.core.limits import POSITION_COORDINATE, SETTING_BOUNDS
from pyautoclick.paths import CONFIG_DIR, CONFIG_FILE
from pyautoclick.persistence.migrations import migrate_legacy_data

logger = logging.getLogger(__name__)

CURRENT_CONFIG_VERSION = 1

LanguageCode = Literal["en", "fr", "es", "pt", "de", "it", "ru", "zh", "ja", "ar", "he"]
ThemeName = Literal["dark", "light"]

Position = tuple[int, int]

_TEMP_PREFIX = ".config-"
_TEMP_SUFFIX = ".tmp"
# Exactly the names ``tempfile.mkstemp`` builds from the prefix and suffix above.
_TEMP_NAME_RE = re.compile(rf"{re.escape(_TEMP_PREFIX)}[a-z0-9_]{{8}}{re.escape(_TEMP_SUFFIX)}")
# A save lasts milliseconds: a temp file this old belongs to a process that died.
_STALE_TEMP_AGE_S = 3600.0


@dataclass(slots=True)
class Settings:
    # --- versioning (persisted but not user-facing) ---
    config_version: int = CURRENT_CONFIG_VERSION

    # --- hold mode ---
    hold_enabled: bool = True
    trigger: str = "button8"
    action: str = "left"
    cps: int = 15
    hold_jitter_ms: int = 0

    # --- auto mode ---
    auto_action: str = "left"
    auto_interval_ms: int = 100
    auto_press_ms: int = 10
    auto_jitter_ms: int = 0
    auto_click_limit: int = 0
    auto_use_positions: bool = False
    auto_positions: list[Position] = field(default_factory=list)

    # --- hotkeys (pynput format, "" = disabled) ---
    hotkey_auto_toggle: str = "<ctrl>+<shift>+e"
    hotkey_auto_momentary: str = ""
    hotkey_panic: str = "<ctrl>+<shift>+x"

    # --- misc ---
    notify_enabled: bool = True
    theme: ThemeName = "dark"
    language: LanguageCode | None = None  # None = detect at first launch

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------

    @classmethod
    def load(cls) -> Settings:
        """Read ``CONFIG_FILE`` if present. Never raises (see module docstring)."""
        try:
            with open(CONFIG_FILE, encoding="utf-8-sig") as f:
                data = json.load(f)
        except FileNotFoundError:
            logger.info("no config file found, using defaults")
            return cls()
        except (OSError, ValueError, RecursionError) as exc:
            logger.warning("config file unreadable (%s); using defaults", exc)
            _move_aside(CONFIG_FILE)
            return cls()

        if not isinstance(data, dict):
            logger.warning("config root is not a mapping; using defaults")
            _move_aside(CONFIG_FILE)
            return cls()

        # Apply on-disk migrations BEFORE field-by-field validation so version
        # bumps can rename/move keys.
        data = migrate_to_current(data, from_version=_config_version(data))

        # Normalize legacy values (FR labels -> stable keys) BEFORE validation,
        # otherwise the validators reject them as unknown and the user's choice
        # is lost.
        migrate_legacy_data(data)

        s = cls()
        for f_def in fields(cls):
            if f_def.name in data:
                _assign_validated(s, f_def.name, data[f_def.name])

        # The listener sees the engine's own clicks: a hold action equal to the
        # trigger would end the hold after one click. (An auto action equal to
        # the trigger is resolved at run time by buttons.effective_trigger,
        # which moves the trigger and keeps the user's auto click.)
        if s.action == s.trigger:
            logger.warning("hold action equals trigger %r; reset to 'left'", s.trigger)
            s.action = "left"
        return s

    def save(self) -> None:
        """Atomically write to ``CONFIG_FILE``, or to its target when it is a symlink.

        Writes to a sibling temp file then ``os.replace()`` so a crash mid-write
        cannot corrupt the existing config. Replacing ``CONFIG_FILE`` itself
        would turn a symlink into a regular file and leave the linked file
        stale, so the file replaced is the one the path resolves to.
        """
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        # realpath, not Path.resolve: the latter raises RuntimeError on a link loop (3.11, 3.12).
        target = Path(os.path.realpath(CONFIG_FILE))
        # Temp file next to the real file: a rename is atomic only inside one filesystem.
        fd, tmp_path = tempfile.mkstemp(
            prefix=_TEMP_PREFIX, suffix=_TEMP_SUFFIX, dir=str(target.parent)
        )
        replaced = False
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(asdict(self), f, indent=2, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, target)
            replaced = True
        finally:
            if not replaced:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
        for directory in {CONFIG_DIR, target.parent}:
            _remove_stale_temp_files(directory)


# ----------------------------------------------------------------------
# Field-level validation
# ----------------------------------------------------------------------

# Per-field validators. Each takes the raw value and returns the validated
# value, or raises ValueError. The default is used when a validator raises.
_VALID_LANGUAGES = set(get_args(LanguageCode))
_VALID_THEMES = set(get_args(ThemeName))


def _assign_validated(s: Settings, name: str, raw: Any) -> None:
    try:
        value = _validate(name, raw)
    except (TypeError, ValueError) as exc:
        default = getattr(Settings(), name)
        logger.warning(
            "invalid value for %r in config (%s); falling back to default %r",
            name,
            exc,
            default,
        )
        return  # default already in place from cls() init
    setattr(s, name, value)


def _validate(name: str, raw: Any) -> Any:  # noqa: PLR0911 — exhaustive switch
    if name == "trigger":
        if raw not in TRIGGER_BUTTONS:
            raise ValueError(f"unknown trigger key: {raw!r}")
        return raw

    if name in ("action", "auto_action"):
        if raw not in ACTION_BUTTONS:
            raise ValueError(f"unknown action key: {raw!r}")
        return raw

    if name in SETTING_BOUNDS:
        if not _is_int(raw):
            raise TypeError(f"expected int, got {type(raw).__name__}")
        clamped = SETTING_BOUNDS[name].clamp(raw)
        if clamped != raw:
            logger.warning("%s=%r out of range; clamped to %r", name, raw, clamped)
        return clamped

    if name == "config_version":
        if not _is_int(raw):
            raise TypeError(f"expected int, got {type(raw).__name__}")
        return raw

    if name in ("hold_enabled", "auto_use_positions", "notify_enabled"):
        if not isinstance(raw, bool):
            raise TypeError(f"expected bool, got {type(raw).__name__}")
        return raw

    if name in ("hotkey_auto_toggle", "hotkey_auto_momentary", "hotkey_panic"):
        if not isinstance(raw, str):
            raise TypeError(f"expected str, got {type(raw).__name__}")
        raw.encode("utf-8")  # a lone surrogate ("\ud800") loads but could never be saved
        return raw

    if name == "theme":
        if raw not in _VALID_THEMES:
            raise ValueError(f"unknown theme: {raw!r}")
        return raw

    if name == "language":
        if raw is None:
            return None
        if raw not in _VALID_LANGUAGES:
            raise ValueError(f"unknown language: {raw!r}")
        return raw

    if name == "auto_positions":
        if not isinstance(raw, list):
            raise TypeError(f"expected list, got {type(raw).__name__}")
        cleaned: list[Position] = []
        for item in raw:
            if isinstance(item, list | tuple) and len(item) == 2 and all(map(_is_int, item)):
                position = (POSITION_COORDINATE.clamp(item[0]), POSITION_COORDINATE.clamp(item[1]))
                if position != tuple(item):
                    logger.warning("position %r out of range; clamped to %r", item, position)
                cleaned.append(position)
            else:
                logger.warning("ignoring invalid position %r (expected [x, y] ints)", item)
        return cleaned

    raise ValueError(f"no validator for field {name!r}")


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _config_version(data: dict[str, Any]) -> int:
    version = data.get("config_version", 0)
    if not _is_int(version) or version < 0:
        logger.warning("invalid config_version %r; treating the file as v0", version)
        return 0
    if version > CURRENT_CONFIG_VERSION:
        logger.warning(
            "config written by a newer version (v%d > v%d); unknown keys will be dropped",
            version,
            CURRENT_CONFIG_VERSION,
        )
    return int(version)


def _move_aside(path: Path) -> None:
    """Rename an unreadable config so the next save cannot overwrite it.

    Never raises: up to Python 3.13 ``Path.exists`` itself raises when the
    directory cannot be searched (EACCES), so it sits inside the ``try`` too.
    """
    stem = f"{path.name}.corrupt-{time.strftime('%Y%m%d-%H%M%S')}"
    backup = path.with_name(stem)
    n = 1
    try:
        while backup.exists():
            backup = path.with_name(f"{stem}-{n}")
            n += 1
        os.replace(path, backup)
    except OSError:
        logger.exception("could not move unreadable config %s aside", path)
    else:
        logger.warning("unreadable config kept as %s", backup)


def _remove_stale_temp_files(directory: Path) -> None:
    """Delete the temp files a killed ``save()`` left in ``directory``. Never raises.

    Only regular files with the exact name shape of our own temp files, and
    old enough that no save still running can own them: a younger one may
    belong to a save in progress, and anything else is not ours to delete.
    """
    oldest_kept = time.time() - _STALE_TEMP_AGE_S
    try:
        with os.scandir(directory) as entries:
            for entry in entries:
                if not _TEMP_NAME_RE.fullmatch(entry.name):
                    continue
                info = entry.stat(follow_symlinks=False)
                if stat.S_ISREG(info.st_mode) and info.st_mtime < oldest_kept:
                    os.unlink(entry.path)
                    logger.info("removed stale temp file %s", entry.path)
    except OSError:
        logger.debug("could not clean stale temp files in %s", directory, exc_info=True)


# ----------------------------------------------------------------------
# Schema migrations
# ----------------------------------------------------------------------


def migrate_to_current(data: dict[str, Any], *, from_version: int) -> dict[str, Any]:
    """Apply schema migrations from ``from_version`` to ``CURRENT_CONFIG_VERSION``.

    Each migration is an in-place dict transformation. Adding new fields with
    safe defaults requires NO migration — the dataclass falls back to defaults.
    Migrations are only needed when renaming, moving, or removing keys.
    """
    version = from_version
    while version < CURRENT_CONFIG_VERSION:
        migration = _MIGRATIONS.get(version)
        if migration is None:
            logger.warning(
                "no migration registered from v%r to v%r; relying on defaults",
                version,
                version + 1,
            )
            break
        logger.info("migrating config v%r -> v%r", version, version + 1)
        data = migration(data)
        version += 1
    data["config_version"] = CURRENT_CONFIG_VERSION
    return data


def _migrate_v0_to_v1(data: dict[str, Any]) -> dict[str, Any]:
    """v0 (no config_version field) -> v1: just stamp the version."""
    return data


# Map of source version -> migration function.
# Add entries here as the schema evolves (rename / move / remove keys).
# Adding new fields with safe defaults requires NO migration: the dataclass
# initializer fills them in.
_MIGRATIONS: dict[int, Any] = {
    0: _migrate_v0_to_v1,
}
