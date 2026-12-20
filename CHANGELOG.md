# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.5.2] — 2026-12-20

### Fixed
- **Recording a shortcut that was already active ran it.** Pressing
  Ctrl+Shift+E to record it again started auto mode, which really clicked.
  The shortcuts are now silent while the capture dialog is open, except the
  emergency stop. The dialog closes when the key is released, so a key still
  held cannot fire the shortcut it was just assigned to.
- **The capture dialog showed the modifiers one key late** ("In progress: +…"
  with Ctrl held). It now follows the keys held, and returns to the prompt
  when they are released.
- **The links of the About tab had the color of plain text.** They are blue
  again in both themes.
- **The longest label of a tab touched its field.** Labels and fields are now
  separated in every language.
- **Right-to-left layout** (Arabic, Hebrew): the tabs, the content of the fields
  and the buttons of the Shortcuts and Positions tabs are now mirrored too, and the shortcuts
  no longer touch the theme button. On Linux, Tk still renders the words
  reversed.
- The language list shows the 11 languages without scrolling.
- French: "Hotkeys", "Toggle", "start/stop" and similar words are now in French.
- **The README and the in-app warning said global shortcuts never work on
  Wayland.** They work on KDE Plasma (reported by
  [@xad0x](https://github.com/xad0x) in
  [#1](https://github.com/ThomasMayor/py-autoclick/issues/1)). By KWin's
  default settings (read in its source, not tested here), those that use
  Ctrl, Alt, Meta or an F key work in every app, others only while an X11
  window has focus. Other Wayland desktops remain untested.

### Removed
- The author's e-mail address, from the About tab and the package metadata.

## [0.5.1] — 2026-12-09

### Fixed
- **Shortcuts using a symbol could not be recorded** ("Unrecognized key:
  exclam" for Shift+1). Keys that type a symbol or an accented letter are
  now accepted: Shift+digit, `-`, `;`, `é`, `ö`, AZERTY's `&`. Since pynput
  identifies keys differently on each system, the shortcut is saved the way
  it reports them: `<shift>+!` on Linux and macOS, `<shift>+1` on Windows
  (Shift+1, US layout).
- **A shortcut on a Shift symbol could fire on Shift alone.** If Shift was
  released before the other key, a later Shift press (typing a capital
  letter, or pressing Ctrl+Shift+X for the emergency stop) triggered the
  shortcut again, which could start or stop auto mode.
- **On Linux, AltGr shortcuts were saved but never fired** (AltGr+E saved as
  `€`, while pynput reports `e`). The capture now refuses them, as it already
  refused most of them before.

## [0.5.0] — 2026-12-06

### Fixed
- **The app did not start on Windows or macOS (every version up to 0.4.2,
  binaries and pip installs alike).** The engine
  referred to mouse buttons that only exist in pynput's X11 backend
  (`button8`/`button9`). Side buttons now map to X1/X2 on Windows; macOS,
  whose pynput backend reports every extra button as the middle button,
  offers middle and right as triggers. The test suite never saw this
  because it replaces pynput with a fake; new tests run the real backends.
- **Emergency stop could leave a mouse button held down.** In auto mode, a
  panic, a stop or closing the app during a click waited for the full click
  duration (up to minutes), and quitting at that moment never released the
  button. The button is now released at once, and closing the app waits for
  the release.
- **A failed click or cursor move silently killed auto or hold mode** while
  the window still said "running". The mode now stops, says why, and logs
  the error; any uncaught exception now reaches the log file.
- **Auto mode cycling through positions clicked at the wrong place** when a
  cursor move failed. It now stops instead of clicking.
- **Ticking "Enable auto mode" with the mouse stopped it after one click**
  (the first click landed on the checkbox). Auto mode now starts once the
  pointer leaves the window (on Wayland, after 3 s at most, because XWayland
  stops tracking the pointer over native Wayland windows).
- **After a language change the auto checkbox showed "off" while clicking
  continued**, and the toggle shortcut needed two presses to stop.
- **A click rate above 50 was reset to 50** at every start and language change.
- **Values typed above a field's limit were saved, then silently reset to the
  default** at the next start (a 15-minute interval came back as 100 ms). Fields
  and the loader now share one set of limits and clamp to the nearest value.
- **A damaged config file could stop the app from starting** (`config_version`
  of the wrong type, invalid UTF-8, deep nesting), or was overwritten with the
  defaults. It is now kept as `config.json.corrupt-<date>`; a file saved by
  Notepad with a BOM is read normally; one bad saved position no longer erases
  the others.
- **Re-recording a shortcut could freeze the app** (a lock was held while
  waiting for the UI thread).
- **Shortcut capture recorded wrong modifiers on Windows and macOS** (NumLock
  read as Alt on Windows, Command as Alt on macOS).
- **Hold mode stopped after one click when the trigger and the action were the
  same button**, and an auto click on the trigger button started hold clicks.
  Those combinations can no longer be selected; a saved hold action equal to
  the trigger is reset to left click, and a trigger equal to the auto action is
  replaced at run time by a free button (the auto click is kept).
- **Hold mode could leave its action button pressed** if the system refused the
  release; it now retries once and logs the failure.
- **Turning off saved positions while auto mode ran made it click the app's own
  window.** Auto mode now waits for the pointer to leave, as at start.
- **Saving errors (read-only or full disk) aborted the change** that triggered
  them: a language or theme change was half applied. Changes now apply and stay
  in memory; the failure is logged once.
- **The "Capturing in 3s…" message disappeared at once.**
- **The single-instance check was skipped when the lock file was read-only**
  (e.g. left by a run under sudo).
- **Closing the window right after start-up could fail** on Python 3.14 (pynput
  listener stopped while starting).
- **A client connecting to the single-instance socket without writing blocked
  focus requests.**
- **The Linux binaries of 0.4.0–0.4.2 needed glibc 2.42** and did not start on
  Ubuntu 22.04/24.04 or Debian 12/13 (fixed in the release workflow).

### Changed
- The emergency-stop shortcut acts on the engine directly instead of waiting
  for the window; `Esc` in the window is an additional emergency stop.
- The window title shows the current activity; the status bar lists only the
  shortcuts that are actually registered.
- The immediate "Add" button of the Positions tab is removed: with a mouse it
  could only record its own position. "Add (3s)" remains.
- Arabic and Hebrew are no longer selected automatically on Linux, where Tk
  renders them reversed; they remain available in Settings.
- The numeric fields accept the full range the settings file always allowed
  (interval up to 600 s, click duration and variation up to 60 s, hold
  variation up to 10 s, click limit up to 10 000 000); the panic stop now
  interrupts those durations.
- The app starts even when its config directory is read-only (settings then
  stay in memory and the single-instance check is skipped, both logged).
- Releases: PyPI and the GitHub Release are published only after the full CI
  passed on the tagged commit, the tag matches the package version and the
  CHANGELOG has the section, and each binary was launched on its OS. Build
  jobs no longer get a write token.

## [0.4.2] — 2026-12-04

### Security
- **Windows and macOS binaries now bundle an up-to-date Python.** They
  were built with Python 3.12, a security-only branch for which
  python.org publishes no Windows/macOS installers after 3.12.10, so they
  shipped without the fixes of 3.12.11–3.12.16 (tarfile, ssl, urllib,
  expat, webbrowser, http.cookies, among others). Release binaries and
  the PyPI wheel are now built with Python 3.14, a branch still in full
  support on every OS. The app does not extract archives, parse untrusted
  XML/HTML or run a server, so its exposure was low.

## [0.4.1] — 2026-12-04

### Fixed
- **Desktop notifications in the Linux binary.** The PyInstaller-frozen
  app launched `notify-send` with the bundle's `LD_LIBRARY_PATH`, so it
  could load the app's bundled libraries instead of the system ones and
  fail silently. It now gets the original library path back, like links
  opened from the About tab (shared helper `services/frozen_env.py`).
  Installs from PyPI were not affected and still inherit the environment
  unchanged.

### Changed
- **macOS binary built in onedir mode.** PyInstaller deprecates a
  single-file executable inside a `.app` bundle (an error from
  PyInstaller 7.0); the bundle now holds its libraries alongside the
  executable, which is the supported layout and starts faster (nothing to
  unpack at launch). Linux and Windows binaries stay single-file.
- **Release workflow:** PyInstaller and Pillow are bounded
  (`pyinstaller>=6.22,<7`, `pillow>=13,<14`) so a new major cannot break a
  release unannounced; the `.app` is zipped with `ditto`, which keeps the
  bundle's symlinks; a macOS step checks the bundle's executable and
  version; and the workflow can be started by hand to test the builds
  without publishing anything.

## [0.4.0] — 2026-12-04

### Added
- **About tab** (last tab): app version, license, project link, author
  name, short bio and links (email, GitHub, LinkedIn), plus a
  `Python x.y.z · OS` line to paste into bug reports. Translated in all
  11 languages, mirrored in RTL.
- **Link opening service** (`services/links.py`): only `http(s)` and
  `mailto` URLs are opened. In the Linux PyInstaller binary, the browser
  is launched through `xdg-open` with the original `LD_LIBRARY_PATH`
  restored, so it never loads the libraries bundled with the app.
- **Tests guarding metadata drift:** `__version__`, the `pyproject.toml`
  version and the macOS bundle version in `pyautoclick.spec` must match,
  and every translation must keep the `{placeholders}` of `en.json`.

### Fixed
- **CI red on macOS (coverage 77.7–79.8 % < 80 %).** The hold and auto
  click loops were never tested on purpose: their lines were only covered
  when a background thread happened to run during an unrelated test, so
  coverage depended on thread scheduling, and macOS (which skips the
  `linux_only` tests) sat right at the gate. The loops now have
  deterministic tests (recording controller, `threading.Event` waits,
  `shutdown()` + join), and `core/clicker.py` coverage is a stable 96.6 %.
- **Cross-process lock test failed on Python 3.14.** It waited for the
  child process with `time.sleep(0.1)`; Python 3.14 starts children with
  `forkserver` on Linux (about 40 ms plus re-imports, instead of 4 ms with
  `fork`), so the parent sometimes took the lock first. The child now
  signals with a `multiprocessing.Event` once it holds the lock.

### Changed
- **Python 3.11 to 3.14 supported; Python 3.10 dropped** (end of life in
  October 2026). `requires-python` is now `>=3.11`, CI tests 3.11, 3.12,
  3.13 and 3.14 on Linux, Windows and macOS, and `tomli` is no longer
  needed (`tomllib` is in the standard library since 3.11).
- **CI: removed `FORCE_JAVASCRIPT_ACTIONS_TO_NODE24`.** Every action now
  ships a Node 24 runtime of its own, so the opt-in no longer does anything.
- **Default window width 880 → 940 px, minimum 820 → 880 px**, so the
  7-tab row fits in Italian and Russian (the longest translations).
- **Dev dependencies bumped to their current majors:** `pytest` 9,
  `pytest-cov` 7, `mypy` 2, `ruff` 0.17. `ruff` is now capped at the
  minor (`<0.18`) because every 0.x minor of ruff may ship breaking
  lint/format changes, which would otherwise red the CI unannounced.
  No code change was needed: the suite, coverage, lint and type check
  are identical under the new versions.
- **GitHub Actions moved to their Node 24 majors.** GitHub runners no
  longer provide Node 20 (final notice 2026-09-23), and `release.yml`
  still used three Node 20 actions: `upload-artifact` v4 → v7,
  `download-artifact` v4 → v8, `action-gh-release` v2 → v3. `checkout`
  (v5 → v7) and `setup-python` (v6 → v7) are aligned across `ci.yml`,
  `publish.yml` and `release.yml`. None of the breaking changes in these
  majors touches the inputs we use; `release.yml` will first run on the
  next `v*.*.*` tag.

## [0.3.5] — 2026-05-03

### Fixed
- **Release workflow: PyInstaller failed on Windows + macOS for v0.3.4.**
  PyInstaller refuses a `.png` as the EXE/BUNDLE icon on these platforms
  (it wants `.ico` / `.icns`). Without Pillow installed, it raises
  `ValueError` instead of falling back to a default icon. Added `pillow`
  to the `release.yml` install step — Pillow auto-converts the PNG at
  build time so the same single icon source works for all three OSes.
- **Release workflow: Linux sanity-check step was syntactically broken.**
  The bash `\` line-continuation inside a YAML scalar didn't behave as
  intended, and `code=$?` was only set when the binary crashed (a clean
  `exit 0` left `$code` empty, breaking the comparison). Rewritten as a
  proper multi-line `bash` block with explicit `set +e` / `set -e`.

### Note
- v0.3.4 is on PyPI (publish.yml succeeded) but its GitHub Release was
  never created (release.yml failed). v0.3.5 is the first release with
  both PyPI artifacts and standalone binaries successfully attached.

## [0.3.4] — 2026-05-03

### Added
- **GitHub Releases with standalone binaries.** A new
  `.github/workflows/release.yml` triggers on every `v*.*.*` tag and
  builds, in parallel:
  - Linux x86_64 ELF binary (`pyautoclick-linux-x86_64`)
  - Windows x86_64 executable (`pyautoclick-windows-x86_64.exe`)
  - macOS arm64 `.app` bundle (`pyautoclick-macos-arm64.zip`)
  - Python wheel + source distribution
- All five artifacts are attached to a GitHub Release whose body is
  extracted from the matching `## [<version>]` block in `CHANGELOG.md`.
- New top-level `pyautoclick.spec` driving PyInstaller cross-platform —
  bundles `pyautoclick.assets`, every locale JSON, and pynput's platform
  backend (collected explicitly because pynput loads it from a string at
  runtime).
- macOS bundle declares `NSAccessibilityUsageDescription` in `Info.plist`
  so the system permission prompt explains why global input capture is
  needed.
- README "Pre-built binaries" section with per-OS install caveats
  (Windows SmartScreen, macOS Gatekeeper — both expected since the
  binaries are unsigned for now).

## [0.3.3] — 2026-05-03

### Fixed
- **UI: tab labels were clipped** at the right edge of the notebook with 6
  tabs (after the Settings tab landed in v0.3.1) when running in long-label
  languages (French / Italian / German). Window width bumped from 660 to
  880 (min size 820) so all 6 tab labels fit in every locale.
- **CI annotation: `actions/github-script` Node 20 deprecation** was raised
  even with `FORCE_JAVASCRIPT_ACTIONS_TO_NODE24=true` because the var only
  forces *runtime*, not the manifest-level annotation. Replaced
  `codecov/codecov-action@v5` (which transitively pulls
  `actions/github-script`) with a direct call to the Codecov CLI binary
  via `curl`. No JS action, no transitive dep, no annotation.

### Known issues (upstream, accepted)
- macOS runner still raises `WARNING: Cache entry deserialization failed,
  entry ignored`. The warning comes from `actions/setup-python@v6`'s
  *internal* manifest cache (not the pip cache we already disabled), which
  has no public toggle. Job remains green; the warning is cosmetic. Will
  self-resolve when `setup-python` ships a fix.

## [0.3.2] — 2026-05-03

> Committed to main but never tagged / published to PyPI. Content shipped
> via 0.3.3.

### Changed
- **CI: `FORCE_JAVASCRIPT_ACTIONS_TO_NODE24=true`** at workflow level —
  forces every action including transitive dependencies (e.g.
  `actions/github-script` pulled in by `codecov-action`) to run under
  Node 24. Catches Node-20 deprecation leaks even when our top-level
  action pins are correct.
- **CI: pip cache disabled on macOS** — the cache action's
  deserialization fails sporadically on macOS runners and triggers a
  failure-level annotation even when the job itself succeeds. Linux and
  Windows still benefit from the cache.

## [0.3.1] — 2026-05-03

> Committed to main but never tagged / published to PyPI. Content shipped
> via 0.3.2.

### Added
- **Settings tab** — new dedicated tab grouping app-wide preferences
  (language, system notifications toggle). Designed to grow as new
  preferences are added.
- New translation key `tab_settings` in all 11 locales.
- Fixed: `pyautoclick.__version__` was stuck at `0.2.0` while the package
  metadata read `0.3.0`; both now read consistently.

### Changed
- **Shortcuts tab** is now focused on its single responsibility: the three
  global hotkeys + the platform caveat banner + the invalid-combo error
  label. The notification toggle and the language picker moved to the new
  Settings tab.
- **CI: GitHub Actions bumped** to Node 24-compatible versions:
  `actions/checkout@v5`, `actions/setup-python@v6`, `codecov/codecov-action@v5`.
  Node 20 is being removed from runners on 2026-09-16.
- **CI: Codecov upload no longer double-bypassed.** Removed the redundant
  `continue-on-error: true` (kept `fail_ci_if_error: false` to tolerate
  Codecov outages, gated the step on `coverage.xml` existing). A real
  workflow misconfiguration is no longer silently swallowed.

## [0.3.0] — 2026-05-03

### Added
- **Internationalization** with 10 languages: English, French, Spanish, Portuguese, German, Italian, Russian, Chinese, Japanese, Arabic. JSON locale files, ICU-style plurals (`{n, plural, one {…} other {…}}`), locale-aware number formatting.
- **Right-to-left (RTL) layout support**: Arabic UI mirrors automatically (label/control columns swap, status bar mirrors). Detection via `_meta.direction` in locale JSON.
- **Theme switcher** in the status bar (☀ / ☾ glyph), persisted to config.
- **Cross-platform foundation**: `single_instance` abstracts POSIX (`fcntl` + `AF_UNIX`) vs Windows (`msvcrt` + TCP loopback). Notifications dispatch to `notify-send` / `osascript` / PowerShell BurntToast.
- **Wayland detection** via `core/platform_capabilities.py`: amber warning banner in the *Shortcuts* tab when global hotkeys are unavailable.
- **Atomic config save** via `tempfile.mkstemp` + `os.fsync` + `os.replace` — crash mid-write cannot corrupt JSON.
- **Settings validation** with field-level validators; invalid values fall back to defaults (logged as warnings) instead of crashing.
- **Schema versioning** (`config_version`) with extensible migration registry.
- **Structured logging** to stderr + rotating file (`~/.config/autoclicker/pyautoclick.log`, 1 MiB × 3). Level via `PYAUTOCLICK_LOG_LEVEL` env var.
- **Signal handling**: SIGINT and SIGTERM trigger a graceful shutdown via the existing window-close path.
- **`AppContext` split** into 3 typed sub-contexts (`StateContext`, `ServicesContext`, `LifecycleContext`).
- **`BaseTab(ABC)`** for tab subclasses with `@abstractmethod build()`.
- **Tests**: 6 single-instance tests including a cross-process verification.
- **Tooling config** in `pyproject.toml`: ruff (9 rule sets), mypy strict, pytest + coverage.
- **Hot-reload of UI** on language change (preserves clicker, hotkey listener, settings).
- **Single instance focus**: launching a second instance brings the existing window to the foreground via Unix socket IPC instead of failing.
- **Sun Valley theme** (`sv-ttk`) integration.
- **Position cycling** for auto mode: record (x, y) screen positions, cycle through them.
- **Click jitter** (± ms) on both modes for human-like irregularity.
- **Click count limit** for auto mode.
- **Hotkey momentary mode**: auto mode runs while a combination is held.
- **Emergency stop hotkey**.
- **Mouse-event test panel** for identifying side buttons.

### Changed
- **Refactored from a single 1300-line `.pyw` file into a layered package** (`pyautoclick/`) with 7 sub-modules (`core`, `persistence`, `i18n`, `services`, `ui`, plus `paths` and `logging_config`).
- **Settings storage** moved from raw dict to dataclass with `Literal` types.
- **`TRIGGERS` / `ACTIONS`** dicts split into language-agnostic stable keys (`"button8"`, `"left"`) + i18n-driven labels. Legacy French labels in old configs are migrated transparently.
- **Strict typing** throughout, `from __future__ import annotations` standardized in every module.
- **License**: GPLv3 (was unlicensed).
- **Constants and colors** centralized in `pyautoclick/ui/constants.py` and `pyautoclick/ui/colors.py`.
- **Icon redesigned** for visual modernization (gradient + ripple animation feel + cursor at click center).

### Fixed
- **`mouse.Listener` cleanup** at shutdown (previously orphaned the listener thread).
- **Race conditions** in `AutoClicker`: explicit `RLock` on all setters, snapshots in loops.

### Security
- Replaced broad `except Exception:` with specific exception types except for documented user-callback wrappers (which log via `logger.exception`).

## [0.2.0] — 2026-05-02

Initial layered architecture extracted from the monolithic `.pyw` script.

## [0.1.0] — initial

Single-file `py-autoclick.pyw` with hold-mode + auto-mode + 3 hotkeys + positions + i18n FR/EN.
