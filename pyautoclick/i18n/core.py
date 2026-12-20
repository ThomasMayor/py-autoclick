"""Translation system: JSON locale files + ICU-style pluralization.

Locale files live in ``pyautoclick/i18n/locales/<code>.json``. Each is a flat
mapping ``key -> template``. Templates support :pep:`3101` ``{name}`` placeholders
and a minimal ICU subset for plurals::

    "label_clicks": "{n, plural, one {Click: {n_fmt}} other {Clicks: {n_fmt}}}"

Integers passed as ``n=...`` are also exposed as ``{n_fmt}`` (plain digits) so
templates can reference the number inside plural forms.

Lookup cascade: requested language -> ``en`` -> raw key (with a single warning
log per missing key).

The system language is the language of *messages*: the environment in gettext
order (``LANGUAGE``, ``LC_ALL``, ``LC_MESSAGES``, ``LANG``), then what the
operating system reports. ``LC_CTYPE`` is a character set, not a language.
Where the user gives a priority list (``LANGUAGE``, the macOS preferred
languages), the first language we ship is taken, as gettext and macOS do.
"""

from __future__ import annotations

import json
import locale as _locale_mod
import logging
import os
import re
import subprocess
import sys
from collections.abc import Mapping
from importlib import resources
from typing import Any

_PLURAL_HEADER_RE = re.compile(r"^(\w+)\s*,\s*plural\s*,\s*")
_FORM_RE = re.compile(r"\b(one|other)\s*\{")

logger = logging.getLogger(__name__)

LANGUAGES = ["en", "fr", "es", "pt", "de", "it", "ru", "zh", "ja", "ar", "he"]
LANG_LABELS = {
    "en": "English",
    "fr": "Français",
    "es": "Español",
    "pt": "Português",
    "de": "Deutsch",
    "it": "Italiano",
    "ru": "Русский",
    "zh": "中文",
    "ja": "日本語",
    "ar": "العربية",
    "he": "עברית",
}
_FALLBACK_LANG = "en"

_LANGUAGE_ENV_VARS = ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG")
_NOT_A_LANGUAGE = frozenset({"", "c", "posix"})
_MACOS_DEFAULTS = "/usr/bin/defaults"
_MACOS_DEFAULTS_TIMEOUT_S = 2.0

# Loaded lazily on first use.
_TABLES: dict[str, dict[str, str]] | None = None
_MISSING_KEYS_LOGGED: set[tuple[str, str]] = set()


def _find_matching_brace(s: str, start: int) -> int:
    """Index of ``}`` matching the ``{`` at ``s[start]``. ``-1`` if unmatched."""
    depth = 0
    for i in range(start, len(s)):
        if s[i] == "{":
            depth += 1
        elif s[i] == "}":
            depth -= 1
            if depth == 0:
                return i
    return -1


def _parse_plural_block(inner: str, kwargs: dict[str, Any]) -> str | None:
    """Parse content of a single ``{...}`` block as ICU plural; return None if not."""
    m = _PLURAL_HEADER_RE.match(inner)
    if not m:
        return None
    var = m.group(1)
    if var not in kwargs:
        return None
    try:
        count = int(kwargs[var])
    except (TypeError, ValueError):
        return None

    forms: dict[str, str] = {}
    pos = m.end()
    while pos < len(inner):
        fm = _FORM_RE.search(inner, pos)
        if not fm:
            break
        name = fm.group(1)
        brace_open = fm.end() - 1
        brace_close = _find_matching_brace(inner, brace_open)
        if brace_close == -1:
            return None
        forms[name] = inner[brace_open + 1 : brace_close]
        pos = brace_close + 1

    if "one" not in forms or "other" not in forms:
        return None
    return forms["one"] if count == 1 else forms["other"]


def _load_tables() -> dict[str, dict[str, str]]:
    """Load every JSON locale once and cache."""
    global _TABLES
    if _TABLES is not None:
        return _TABLES
    tables: dict[str, dict[str, str]] = {}
    pkg = "pyautoclick.i18n.locales"
    for code in LANGUAGES:
        try:
            text = resources.files(pkg).joinpath(f"{code}.json").read_text(encoding="utf-8")
            data = json.loads(text)
        except (FileNotFoundError, OSError, json.JSONDecodeError):
            logger.exception("failed to load locale %r", code)
            tables[code] = {}
            continue
        # Drop the optional _meta block — not a translation.
        data.pop("_meta", None)
        tables[code] = data
    _TABLES = tables
    return tables


def _language_code(tag: str) -> str:
    """Language part of a POSIX locale name (``fr_CH.UTF-8``) or a BCP 47 tag (``zh-Hans-CN``)."""
    return re.split(r"[_.@-]", tag.strip(), maxsplit=1)[0].lower()


def _languages_from_environment(environ: Mapping[str, str]) -> list[str]:
    """Languages of messages named by the environment, most wanted first; empty when it names none.

    The first variable that names a language decides, and only ``LANGUAGE``
    holds a list (``oc:fr``: Occitan, else French). ``C`` and ``POSIX`` name
    none (``LC_ALL=C`` is commonly set for sorting only), and the interpreter
    itself may export ``LC_CTYPE=C.UTF-8`` when ``LANG`` is not usable.
    """
    for name in _LANGUAGE_ENV_VARS:
        value = environ.get(name, "")
        entries = value.split(":") if name == "LANGUAGE" else [value]
        codes = [code for code in map(_language_code, entries) if code not in _NOT_A_LANGUAGE]
        if codes:
            return codes
    return []


def _languages_from_windows() -> list[str]:
    """Language of the Windows user locale: a double-clicked app has no ``LANG`` there."""
    try:
        name = _locale_mod.getdefaultlocale()[0]
    except (ValueError, OSError):
        logger.debug("could not read the Windows user locale", exc_info=True)
        return []
    return [_language_code(name)] if name else []


def _languages_from_macos() -> list[str]:
    """Preferred languages of the macOS user, most wanted first; empty when they cannot be read.

    An app started from Finder or the Dock gets no ``LANG``: the setting has to
    be asked for. ``AppleLanguages`` is the interface language; ``AppleLocale``
    is the region used for formats.
    """
    try:
        result = subprocess.run(
            [_MACOS_DEFAULTS, "read", "-g", "AppleLanguages"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=_MACOS_DEFAULTS_TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        logger.debug("could not read the macOS preferred languages", exc_info=True)
        return []
    if result.returncode != 0:
        return []
    return [_language_code(tag) for tag in re.findall(r"[A-Za-z0-9_-]+", result.stdout)]


def _languages_from_os() -> list[str]:
    if sys.platform == "darwin":
        return _languages_from_macos()
    if sys.platform == "win32":
        return _languages_from_windows()
    return []


def detect_system_language() -> str:
    """Detect the language of the user's messages. Never raises; falls back to ``"en"``."""
    wanted = _languages_from_environment(os.environ) or _languages_from_os()
    code = next((code for code in wanted if code in LANGUAGES), None)
    if code is None:
        return _FALLBACK_LANG
    from pyautoclick.i18n.direction import is_rtl

    if is_rtl(code) and sys.platform not in ("win32", "darwin"):
        # Tk on X11 has no bidi or Arabic shaping: RTL text would render
        # unreadable. The language stays selectable by hand.
        logger.info("system language %r is RTL; defaulting to %r on X11", code, _FALLBACK_LANG)
        return _FALLBACK_LANG
    return code


def _resolve_plural(template: str, kwargs: dict[str, Any]) -> str:
    """Replace ``{var, plural, one {…} other {…}}`` blocks supporting nested braces."""
    out: list[str] = []
    i = 0
    n = len(template)
    while i < n:
        ch = template[i]
        if ch != "{":
            out.append(ch)
            i += 1
            continue
        end = _find_matching_brace(template, i)
        if end == -1:
            out.append(ch)
            i += 1
            continue
        inner = template[i + 1 : end]
        replaced = _parse_plural_block(inner, kwargs)
        if replaced is not None:
            out.append(replaced)
        else:
            # Not a plural block — keep the original {...} for str.format
            out.append(template[i : end + 1])
        i = end + 1
    return "".join(out)


def _lookup(key: str, lang: str) -> str:
    tables = _load_tables()
    txt = tables.get(lang, {}).get(key)
    if txt is not None:
        return txt
    txt = tables.get(_FALLBACK_LANG, {}).get(key)
    if txt is not None:
        # Log once per (lang, key) to avoid spam at every UI tick
        marker = (lang, key)
        if marker not in _MISSING_KEYS_LOGGED:
            _MISSING_KEYS_LOGGED.add(marker)
            logger.warning("missing translation %r for lang %r — using EN fallback", key, lang)
        return txt
    # Last resort: raw key, log once
    marker = ("__missing__", key)
    if marker not in _MISSING_KEYS_LOGGED:
        _MISSING_KEYS_LOGGED.add(marker)
        logger.error("translation key %r missing in ALL locales", key)
    return key


def t(key: str, lang: str, **kwargs: Any) -> str:
    """Translate ``key`` to ``lang`` with cascade EN -> raw key.

    Integer kwargs are also exposed as ``{<name>_fmt}`` placeholders. Plural
    blocks dispatch on the raw integer value.
    """
    template = _lookup(key, lang)

    # Auto-add formatted variants for any numeric kwarg.
    expanded = dict(kwargs)
    for k, v in kwargs.items():
        if isinstance(v, int) and not isinstance(v, bool):
            expanded.setdefault(f"{k}_fmt", str(v))

    # Resolve plural blocks first (they may contain other placeholders)
    template = _resolve_plural(template, expanded)

    if expanded:
        try:
            return template.format(**expanded)
        except (KeyError, IndexError, ValueError):
            # ValueError happens when the template still contains an unresolved
            # plural block like ``{n, plural, ...}`` — str.format chokes on the
            # comma. We accept the partially-rendered template rather than crash.
            return template
    return template


def reset_cache() -> None:
    """For tests: drop loaded tables and missing-key markers."""
    global _TABLES
    _TABLES = None
    _MISSING_KEYS_LOGGED.clear()
