"""i18n core: t() lookup, plural dispatch, cascade fallback, language detection.

The locale checks read the real JSON files next to the loader, so a locale
that loads empty or a template the plural parser cannot resolve fails here
instead of reaching the user as English text or as raw ``{n, plural, ...}``.
"""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from importlib import resources
from unittest.mock import patch

import pytest

from pyautoclick.i18n import LANG_LABELS, LANGUAGES, detect_system_language, t
from pyautoclick.i18n import core as core_module


def _environment_can_hold(text: str) -> bool:
    try:
        text.encode(sys.getfilesystemencoding())
    except UnicodeEncodeError:
        return False
    return True


@pytest.fixture(autouse=True)
def _reset_i18n_cache():
    """Each test starts with a fresh i18n cache."""
    core_module.reset_cache()
    yield
    core_module.reset_cache()


def _locale_file(code: str) -> dict[str, str]:
    """The translations of one locale, read without going through the loader under test."""
    text = (
        resources.files("pyautoclick.i18n.locales")
        .joinpath(f"{code}.json")
        .read_text(encoding="utf-8")
    )
    data = json.loads(text)
    data.pop("_meta", None)
    return data


_PLACEHOLDER_RE = re.compile(r"\{(\w+)(?:\}|\s*,\s*plural\b)")
_PLURAL_RE = re.compile(r"\{\s*\w+\s*,\s*plural\b")
_SAMPLE_VALUES = {"n": 7, "n_fmt": "7", "x": "SAMPLE-X", "name": "SAMPLE-NAME"}

EN = _locale_file("en")
PLURAL_KEYS = sorted(key for key, template in EN.items() if _PLURAL_RE.search(template))
OTHER_LANGUAGES = [code for code in LANGUAGES if code != "en"]


def _sample_kwargs(key: str) -> dict[str, object]:
    """A value for every placeholder the English template of ``key`` declares."""
    names = set(_PLACEHOLDER_RE.findall(EN[key])) - {"n_fmt"}
    return {name: _SAMPLE_VALUES[name] for name in names}


# ----------------------------------------------------------------------
# Basic lookup
# ----------------------------------------------------------------------


class TestBasicLookup:
    def test_known_key_returns_translation(self):
        assert t("tab_hold", "fr") == "Mode maintenu", "French text expected for fr"
        assert t("tab_hold", "en") == "Hold mode", "English text expected for en"

    def test_unknown_key_returns_raw_key(self):
        """Critical: never crash on a missing key, return the key itself."""
        assert t("nonexistent_key_42", "fr") == "nonexistent_key_42", (
            "a key missing everywhere comes back as the key"
        )

    def test_unknown_key_logged_only_once(self, caplog):
        """The same missing key must not spam the logs."""
        with caplog.at_level(logging.ERROR, logger="pyautoclick.i18n.core"):
            t("missing_xyz", "en")
            t("missing_xyz", "en")
            t("missing_xyz", "en")
        relevant = [r for r in caplog.records if "missing_xyz" in r.message]
        assert len(relevant) == 1, f"missing key logged {len(relevant)} times"

    def test_unknown_language_falls_back_to_english(self):
        """A key missing from the requested locale must use the English string."""
        core_module._TABLES = {
            "en": {"only_in_en": "English text"},
            "fr": {},
        }
        result = t("only_in_en", "fr")
        assert result == "English text", "a key absent from fr must fall back to en"


# ----------------------------------------------------------------------
# Every locale, with the real files
# ----------------------------------------------------------------------


class TestEveryLocale:
    def test_the_plural_keys_are_found(self):
        """Guards the parametrized tests below against an empty parameter list."""
        assert {"label_clicks", "notif_limit"} <= set(PLURAL_KEYS), (
            f"plural templates not detected in en.json: {PLURAL_KEYS}"
        )

    @pytest.mark.parametrize("lang", LANGUAGES)
    def test_loader_serves_the_text_of_the_file(self, lang):
        """A locale that loads empty would silently show English everywhere."""
        plain = {key: text for key, text in _locale_file(lang).items() if "{" not in text}

        served = {key: t(key, lang) for key in plain}

        assert len(plain) > 50, f"{lang}.json holds too few plain texts to be a real locale"
        assert served == plain, f"t() does not serve the texts of {lang}.json"

    @pytest.mark.parametrize("lang", OTHER_LANGUAGES)
    def test_locale_is_not_english(self, lang):
        """Some texts are legitimately identical (proper nouns); most must differ."""
        plain = [key for key, text in EN.items() if "{" not in text]

        translated = [key for key in plain if t(key, lang) != EN[key]]

        assert len(translated) > len(plain) * 0.8, (
            f"{lang}: only {len(translated)} of {len(plain)} texts differ from English"
        )

    @pytest.mark.parametrize("lang", LANGUAGES)
    def test_every_key_renders_completely(self, lang):
        """With the values the app passes, no brace and no placeholder may be left."""
        problems: list[str] = []
        for key in EN:
            kwargs = _sample_kwargs(key)
            rendered = t(key, lang, **kwargs)
            if not rendered.strip() or rendered == key:
                problems.append(f"{key}: no text")
            if "{" in rendered or "}" in rendered:
                problems.append(f"{key}: unresolved template {rendered!r}")
            for name, value in kwargs.items():
                if str(value) not in rendered:
                    problems.append(f"{key}: value of {{{name}}} missing from {rendered!r}")

        assert problems == [], f"{lang}.json has templates that do not render: {problems}"

    @pytest.mark.parametrize("key", PLURAL_KEYS)
    @pytest.mark.parametrize("lang", LANGUAGES)
    def test_plural_template_resolves_for_every_count(self, lang, key):
        """A form name other than one/other, or an unbalanced brace, leaves the raw template."""
        for count in (0, 1, 2, 5, 21, 1_000_000):
            rendered = t(key, lang, n=count)

            assert "{" not in rendered and "}" not in rendered, (
                f"{lang}.{key} n={count}: plural block not resolved: {rendered!r}"
            )
            assert "plural" not in rendered, f"{lang}.{key} n={count}: raw template shown"
            assert str(count) in rendered, f"{lang}.{key} n={count}: the count is not shown"

    @pytest.mark.parametrize("key", PLURAL_KEYS)
    @pytest.mark.parametrize("lang", LANGUAGES)
    def test_plural_template_holds_exactly_the_two_forms(self, lang, key):
        """The parser knows ``one`` and ``other`` only (README, plural rules)."""
        template = _locale_file(lang)[key]

        forms = re.findall(r"\b(zero|one|two|few|many|other)\s*\{", template)

        assert forms == ["one", "other"], f"{lang}.{key}: plural forms {forms}"
        assert template.count("{") == template.count("}"), f"{lang}.{key}: unbalanced braces"


# ----------------------------------------------------------------------
# Texts that must stay true
# ----------------------------------------------------------------------

MACOS_PERMISSIONS = {
    "en": ("Accessibility", "Input Monitoring"),
    "fr": ("Accessibilité", "Surveillance de l'entrée"),
    "es": ("Accesibilidad", "Monitorización de entrada"),
    "pt": ("Acessibilidade", "Monitorização de entrada"),
    "de": ("Bedienungshilfen", "Eingabeüberwachung"),
    "it": ("Accessibilità", "Monitoraggio input"),
    "ru": ("Универсальный доступ", "Мониторинг ввода"),
    "zh": ("辅助功能", "输入监控"),
    "ja": ("アクセシビリティ", "入力監視"),
    "ar": ("إمكانية الوصول", "مراقبة الإدخال"),
    "he": ("נגישות", "ניטור קלט"),
}
TOOLTIP_MAX_LINE = 90


class TestInAppTexts:
    def test_macos_permissions_are_listed_for_every_language(self):
        assert set(MACOS_PERMISSIONS) == set(LANGUAGES), "one pair of permission names per locale"

    @pytest.mark.parametrize("lang", LANGUAGES)
    def test_macos_banner_names_both_permissions(self, lang):
        """Shortcuts and the hold trigger need Input Monitoring too (README, macOS)."""
        banner = t("caveat_macos_accessibility", lang)

        accessibility, input_monitoring = MACOS_PERMISSIONS[lang]

        assert accessibility in banner, f"{lang}: the banner must name Accessibility"
        assert input_monitoring in banner, f"{lang}: the banner must name Input Monitoring"

    @pytest.mark.parametrize("lang", LANGUAGES)
    def test_notification_tip_is_true_on_every_system(self, lang):
        """The same tooltip is shown on Linux, Windows and macOS."""
        tip = t("notify_tip", lang)

        for backend in ("notify-send", "BurntToast", "macOS"):
            assert backend in tip, f"{lang}: the tip must say what {backend} users need"

    @pytest.mark.parametrize("lang", LANGUAGES)
    def test_tooltip_lines_fit_the_tooltip(self, lang):
        """The tooltip widget does not wrap: a long line makes it wider than the window."""
        too_long = {
            key: line
            for key, text in _locale_file(lang).items()
            if key.endswith("_tip")
            for line in text.split("\n")
            if len(line) > TOOLTIP_MAX_LINE
        }

        assert too_long == {}, f"{lang}: tooltip lines over {TOOLTIP_MAX_LINE} characters"

    def test_french_addresses_the_user_as_vous(self):
        """One register for the whole interface: 'Cliquez', 'Appuyez', never 'Accorde-la'."""
        informal = re.compile(r"\b(accorde|relance|clique|appuie)\b", re.IGNORECASE)

        offenders = {key: text for key, text in _locale_file("fr").items() if informal.search(text)}

        assert offenders == {}, f"fr.json mixes tu and vous: {offenders}"


# ----------------------------------------------------------------------
# Plural dispatch (ICU subset)
# ----------------------------------------------------------------------


class TestPluralDispatch:
    def test_n_equals_one_uses_one_form(self):
        result = t("label_clicks", "en", n=1)
        assert result == "Click: 1", "n=1 selects the 'one' form"

    def test_n_not_equals_one_uses_other_form(self):
        result = t("label_clicks", "en", n=2)
        assert result == "Clicks: 2", "n=2 selects the 'other' form"

    def test_n_zero_uses_other_form(self):
        """Zero is 'other' in the simplified one/other rule."""
        result = t("label_clicks", "en", n=0)
        assert result == "Clicks: 0", "n=0 selects the 'other' form"

    def test_n_negative_uses_other_form(self):
        result = t("label_clicks", "en", n=-5)
        assert result == "Clicks: -5", "a negative count selects the 'other' form"

    def test_french_forms_are_selected(self):
        assert t("label_clicks", "fr", n=1) == "Clic : 1", "fr n=1 selects the 'one' form"
        assert t("label_clicks", "fr", n=3) == "Clics : 3", "fr n=3 selects the 'other' form"

    def test_number_placeholder_renders_the_digits(self):
        assert t("label_clicks", "en", n=1234567) == "Clicks: 1234567", "n_fmt is the number"

    def test_plural_template_without_kwargs_not_crashing(self):
        """Without ``n`` the plural cannot be chosen: the template comes back as written."""
        result = t("label_clicks", "en")
        assert result == EN["label_clicks"], "no count given: the template is returned untouched"

    def test_boolean_is_not_a_count(self):
        """``True`` is an int for Python; it must not be shown as a click count."""
        core_module._TABLES = {"en": {"k": "value {flag_fmt}"}}
        assert t("k", "en", flag=True) == "value {flag_fmt}", "no _fmt variant for a boolean"


# ----------------------------------------------------------------------
# Format kwargs
# ----------------------------------------------------------------------


class TestFormatKwargs:
    def test_simple_substitution(self):
        result = t("invalid_combos", "en", x="ctrl+a, ctrl+b")
        assert result == "Invalid combinations: ctrl+a, ctrl+b", "{x} is replaced by its value"

    def test_missing_kwarg_does_not_raise(self):
        """``str.format`` runs (another kwarg is given) and must not raise KeyError."""
        result = t("invalid_combos", "en", unrelated="value")
        assert result == EN["invalid_combos"], "an unfilled {x} comes back as written"

    def test_positional_field_does_not_raise(self):
        """A translator's ``{0}`` makes ``str.format`` raise IndexError."""
        core_module._TABLES = {"en": {"k": "value {0}"}}
        assert t("k", "en", x="v") == "value {0}", "a positional field comes back as written"

    def test_without_kwargs_braces_are_left_alone(self):
        assert t("invalid_combos", "en") == EN["invalid_combos"], "no kwargs: no formatting"


# ----------------------------------------------------------------------
# detect_system_language
# ----------------------------------------------------------------------


@contextmanager
def _system(platform: str, environ: dict[str, str]) -> Iterator[None]:
    """Run as ``platform`` with exactly ``environ`` as the process environment."""
    with patch("sys.platform", platform), patch.dict(os.environ, environ, clear=True):
        yield


def _apple_languages(*tags: str) -> subprocess.CompletedProcess[str]:
    """What ``defaults read -g AppleLanguages`` prints for these preferred languages."""
    body = ",\n".join(f'    "{tag}"' for tag in tags)
    return subprocess.CompletedProcess(args=[], returncode=0, stdout=f"(\n{body}\n)\n", stderr="")


class TestLanguageFromEnvironment:
    @pytest.mark.parametrize(
        ("environ", "expected"),
        [
            ({"LANG": "fr_CH.UTF-8"}, "fr"),
            ({"LANG": "de"}, "de"),
            ({"LANG": "ja_JP.eucJP"}, "ja"),
            ({"LANG": "ru_RU.UTF-8@cyrillic"}, "ru"),
            ({"LANG": "zh_CN.UTF-8"}, "zh"),
            ({"LANG": "PT_br"}, "pt"),
            ({"LANG": "en_US.UTF-8", "LANGUAGE": "fr"}, "fr"),
            ({"LANG": "en_US.UTF-8", "LANGUAGE": "de:fr:en"}, "de"),
            ({"LANG": "en_US.UTF-8", "LANGUAGE": "es_AR:es"}, "es"),
            ({"LANG": "es_ES.UTF-8", "LANGUAGE": ""}, "es"),
            ({"LANG": "fr_FR.UTF-8", "LANGUAGE": "oc:fr"}, "fr"),
            ({"LANG": "en_US.UTF-8", "LANGUAGE": "ca:es"}, "es"),
            ({"LANG": "en_US.UTF-8", "LANGUAGE": "gsw:de_CH:de"}, "de"),
            ({"LANG": "de_DE.UTF-8", "LANGUAGE": "xx:nl:fr:it"}, "fr"),
            ({"LANG": "it_IT.UTF-8", "LANGUAGE": ":fr"}, "fr"),
            ({"LANG": "fr_FR.UTF-8", "LANGUAGE": "en_GB:en:fr"}, "en"),
            ({"LANG": "en_US.UTF-8", "LC_MESSAGES": "fr_FR.UTF-8"}, "fr"),
            ({"LANG": "es_ES", "LC_MESSAGES": "fr_FR", "LC_ALL": "de_DE.UTF-8"}, "de"),
            ({"LANG": "es_ES", "LC_MESSAGES": "it_IT", "LC_ALL": ""}, "it"),
            ({"LANG": "fr_FR.UTF-8", "LC_CTYPE": "en_US.UTF-8"}, "fr"),
            ({"LANG": "pt_BR.UTF-8", "LC_CTYPE": "C.UTF-8"}, "pt"),
            ({"LANG": "fr_FR.UTF-8", "LC_ALL": "C"}, "fr"),
            ({"LANG": "fr_FR.UTF-8", "LC_ALL": "POSIX"}, "fr"),
            ({"LANG": "fr_FR.UTF-8", "LC_ALL": "C.UTF-8"}, "fr"),
            ({"LANG": "fr_FR.UTF-8", "LANGUAGE": "C"}, "fr"),
        ],
    )
    def test_message_language_is_read_in_gettext_order(self, environ, expected):
        """LANGUAGE (first entry we ship), LC_ALL, LC_MESSAGES, LANG; C and POSIX name none."""
        with _system("linux", environ):
            detected = detect_system_language()

        assert detected == expected, f"{environ} must give {expected!r}"

    @pytest.mark.parametrize(
        "environ",
        [
            {},
            {"LANG": ""},
            {"LANG": "C"},
            {"LANG": "POSIX"},
            {"LANG": "C.UTF-8", "LC_ALL": "C"},
            {"LANG": "nl_NL.UTF-8"},
            {"LANG": "xx_YY"},
            {"LANG": "../../etc/passwd"},
            pytest.param(
                {"LANG": "fr\u0301_FR"},
                marks=pytest.mark.skipif(
                    not _environment_can_hold("\u0301"),
                    reason="this locale cannot put a combining accent in the environment",
                ),
            ),
            {"LC_CTYPE": "fr_FR.UTF-8"},
            {"LC_NUMERIC": "fr_FR.UTF-8", "LC_TIME": "de_DE.UTF-8"},
            {"LANGUAGE": "nl", "LANG": "fr_FR.UTF-8"},
            {"LANGUAGE": "nl:oc", "LANG": "fr_FR.UTF-8"},
            {"LANG": "nl:fr_FR"},
            {"LC_ALL": "nl:fr", "LANG": "nl:de"},
        ],
    )
    def test_no_supported_message_language_gives_english(self, environ):
        """LC_CTYPE and the format categories do not choose the language; only LANGUAGE is a list."""
        with _system("linux", environ), patch("subprocess.run") as run:
            detected = detect_system_language()

        assert detected == "en", f"{environ} must fall back to English"
        assert run.call_count == 0, "Linux has no system setting to ask besides the environment"

    @pytest.mark.parametrize("platform", ["win32", "darwin"])
    def test_detects_rtl_language_where_tk_renders_it(self, platform):
        with _system(platform, {"LANG": "ar_SA.UTF-8"}):
            detected = detect_system_language()

        assert detected == "ar", f"{platform} renders RTL text"

    @pytest.mark.parametrize("loc", ["ar_SA.UTF-8", "he_IL.UTF-8"])
    def test_rtl_system_language_is_not_auto_selected_on_linux(self, loc):
        """Tk on X11 draws RTL text reversed and unshaped: start in English instead."""
        with _system("linux", {"LANG": loc}):
            detected = detect_system_language()

        assert detected == "en", f"{loc} must not be auto-selected"


class TestLanguageFromWindows:
    def test_user_locale_is_used_when_the_environment_is_silent(self):
        with (
            _system("win32", {}),
            patch("locale.getdefaultlocale", return_value=("fr_FR", "cp1252")),
        ):
            detected = detect_system_language()

        assert detected == "fr", "Windows reports the user locale through the locale module"

    def test_environment_wins_over_the_user_locale(self):
        """Git Bash and MSYS export LANG: an explicit choice beats the system default."""
        with (
            _system("win32", {"LANG": "de_DE.UTF-8"}),
            patch("locale.getdefaultlocale", return_value=("fr_FR", "cp1252")),
        ):
            detected = detect_system_language()

        assert detected == "de", "LANG must win over the Windows user locale"

    @pytest.mark.parametrize("reported", [(None, None), ("", "cp1252"), ("xx_YY", "cp1252")])
    def test_unknown_user_locale_gives_english(self, reported):
        with _system("win32", {}), patch("locale.getdefaultlocale", return_value=reported):
            detected = detect_system_language()

        assert detected == "en", f"user locale {reported} must fall back to English"

    @pytest.mark.parametrize("error", [ValueError("unknown locale: xx"), OSError("no locale")])
    def test_locale_module_raising_is_handled(self, error):
        """A broken locale module must not crash the app at first launch."""
        with _system("win32", {}), patch("locale.getdefaultlocale", side_effect=error):
            detected = detect_system_language()

        assert detected == "en", "a failing locale lookup must fall back to English"

    def test_no_subprocess_is_started(self):
        with (
            _system("win32", {}),
            patch("locale.getdefaultlocale", return_value=("fr_FR", "cp1252")),
            patch("subprocess.run") as run,
        ):
            detect_system_language()

        assert run.call_count == 0, "only macOS asks an external program"


class TestLanguageFromMacos:
    """An app started from Finder or the Dock has no LANG: the system setting is asked."""

    @pytest.mark.parametrize(
        ("tags", "expected"),
        [
            (["fr-FR", "en-FR"], "fr"),
            (["de-CH"], "de"),
            (["pt-BR", "en-US"], "pt"),
            (["zh-Hans-CN", "en-CN"], "zh"),
            (["ja-JP"], "ja"),
            (["he-IL", "en-IL"], "he"),
            (["en-GB", "fr-FR"], "en"),
            (["nb-NO", "fr-FR"], "fr"),
            (["ca-ES", "es-ES", "en-ES"], "es"),
            (["nb-NO", "nl-NL"], "en"),
        ],
    )
    def test_first_preferred_language_we_ship_is_used(self, tags, expected):
        """Like macOS itself, which gives an app the first preferred language it is translated in."""
        with _system("darwin", {}), patch("subprocess.run", return_value=_apple_languages(*tags)):
            detected = detect_system_language()

        assert detected == expected, f"AppleLanguages {tags} must give {expected!r}"

    def test_unquoted_entry_is_read(self):
        """``defaults`` quotes an entry only when it holds a hyphen."""
        result = subprocess.CompletedProcess(args=[], returncode=0, stdout="(\n    fr\n)\n")
        with _system("darwin", {}), patch("subprocess.run", return_value=result):
            detected = detect_system_language()

        assert detected == "fr", "a bare language code must be read like a quoted one"

    def test_reads_the_global_domain_with_a_timeout_and_without_a_shell(self):
        with (
            _system("darwin", {}),
            patch("subprocess.run", return_value=_apple_languages("fr-FR")) as run,
        ):
            detect_system_language()

        assert run.call_count == 1, "one read of the system setting"
        argv = run.call_args.args[0]
        assert argv == ["/usr/bin/defaults", "read", "-g", "AppleLanguages"], (
            "absolute path: a Finder-launched app must not depend on PATH"
        )
        timeout = run.call_args.kwargs.get("timeout")
        assert timeout is not None and 0 < timeout <= 5, "start-up must not wait long"
        assert run.call_args.kwargs.get("shell", False) is False, "no shell is involved"

    def test_environment_wins_and_no_subprocess_is_started(self):
        """Started from a terminal, the environment already names the language."""
        with (
            _system("darwin", {"LANG": "de_DE.UTF-8"}),
            patch("subprocess.run", return_value=_apple_languages("fr-FR")) as run,
        ):
            detected = detect_system_language()

        assert detected == "de", "LANG must win over the system setting"
        assert run.call_count == 0, (
            "the system setting is asked only when the environment is silent"
        )

    def test_utf8_ctype_alone_still_asks_the_system(self):
        """Python exports LC_CTYPE=UTF-8 by itself on macOS: it names no language."""
        with (
            _system("darwin", {"LC_CTYPE": "UTF-8"}),
            patch("subprocess.run", return_value=_apple_languages("it-IT")),
        ):
            detected = detect_system_language()

        assert detected == "it", "LC_CTYPE must not hide the system setting"

    @pytest.mark.parametrize(
        "error",
        [
            subprocess.TimeoutExpired(cmd="defaults", timeout=2),
            FileNotFoundError("defaults"),
            PermissionError("defaults"),
            subprocess.SubprocessError("boom"),
        ],
    )
    def test_failing_read_gives_english(self, error):
        with _system("darwin", {}), patch("subprocess.run", side_effect=error):
            detected = detect_system_language()

        assert detected == "en", f"{type(error).__name__} must fall back to English, not raise"

    @pytest.mark.parametrize(
        ("returncode", "stdout"),
        [
            (1, ""),
            (1, "fr-FR"),
            (0, ""),
            (0, "(\n)\n"),
            (0, "\ufffd\ufffd"),
            (0, '(\n    "../../etc/passwd"\n)\n'),
            (0, '(\n    "$(reboot)"\n)\n'),
        ],
    )
    def test_unusable_answer_gives_english(self, returncode, stdout):
        result = subprocess.CompletedProcess(args=[], returncode=returncode, stdout=stdout)
        with _system("darwin", {}), patch("subprocess.run", return_value=result):
            detected = detect_system_language()

        assert detected == "en", f"exit {returncode} with {stdout!r} must fall back to English"


# ----------------------------------------------------------------------
# Languages registry consistency
# ----------------------------------------------------------------------


class TestLanguagesRegistry:
    def test_every_language_has_label(self):
        for code in LANGUAGES:
            assert code in LANG_LABELS, f"missing label for {code}"

    def test_every_label_corresponds_to_a_language(self):
        for code in LANG_LABELS:
            assert code in LANGUAGES, f"orphan label {code}"

    def test_label_is_native_form(self):
        """Sanity check: a few key languages have their native names."""
        assert LANG_LABELS["fr"] == "Français", "French is labelled in French"
        assert LANG_LABELS["zh"] == "中文", "Chinese is labelled in Chinese"
        assert LANG_LABELS["ar"] == "العربية", "Arabic is labelled in Arabic"
        assert LANG_LABELS["ru"] == "Русский", "Russian is labelled in Russian"

    @pytest.mark.parametrize("lang", LANGUAGES)
    def test_label_matches_the_name_declared_by_the_locale_file(self, lang):
        text = (
            resources.files("pyautoclick.i18n.locales")
            .joinpath(f"{lang}.json")
            .read_text(encoding="utf-8")
        )

        meta = json.loads(text)["_meta"]

        assert meta["language"] == lang, f"{lang}.json declares language {meta['language']!r}"
        assert meta["name"] == LANG_LABELS[lang], f"{lang}.json name differs from LANG_LABELS"


# ----------------------------------------------------------------------
# Robustness against malformed locale tables
# ----------------------------------------------------------------------


class TestRobustness:
    def test_completely_empty_table_falls_back_to_raw_key(self):
        core_module._TABLES = {"en": {}, "fr": {}}
        assert t("any_key", "fr") == "any_key", "no table has the key: the key is returned"

    @pytest.mark.parametrize("count", ["not a number", None, [], {}, 1.5j])
    def test_kwargs_with_non_int_value_does_not_break_plural(self, count):
        """A count that is no number leaves the plural unresolved; nothing raises."""
        template = "{n, plural, one {O} other {M}}"
        core_module._TABLES = {"en": {"k": template}}

        result = t("k", "en", n=count)

        assert result == template, f"n={count!r}: the template must come back as written"

    @pytest.mark.parametrize(
        "template",
        [
            "{n, plural, one {O} many {M}}",
            "{n, plural, one {O} other {M}",
            "{n, plural, other {M}}",
            "{n, plural, }",
            "}{",
            "{",
        ],
    )
    def test_broken_plural_template_is_returned_as_written(self, template):
        core_module._TABLES = {"en": {"k": template}}

        result = t("k", "en", n=3)

        assert result == template, "a template the parser cannot resolve must not raise"

    @pytest.mark.parametrize(
        "key", ["", "../../etc/passwd", "clé\u0301 \u200fעברית 🙂", "{n}", "a" * 10_000]
    )
    def test_arbitrary_key_comes_back_as_the_key(self, key):
        assert t(key, "fr") == key, "an unknown key, whatever its content, is returned untouched"
