# py-autoclick

![py-autoclick: hold-to-click and auto-click, driven by global shortcuts](https://raw.githubusercontent.com/ThomasMayor/py-autoclick/main/docs/banner.png)

A desktop auto-clicker for Linux, Windows and macOS with a hold mode (clicks
while a mouse button is held) and an auto mode (clicks at a configurable rate,
optionally cycling through predefined screen positions). Both modes can be
driven by global keyboard shortcuts that work even when the app does not have
focus, and an emergency stop releases everything at once.

Built with **tkinter + sv-ttk**, **pynput** for global input, and a layered
architecture (UI / services / core / persistence / i18n). Linux X11 is the
reference platform; see [Platform support](#platform-support) for what is
validated where.

## Features

- **Hold mode** — auto-clicks while a configurable mouse button (side button 8/9 where the platform reports it, middle, right) is held down. Click rate 1-200 cps, action button, timing jitter.
- **Auto mode** — free-running clicker with configurable interval, click duration, jitter, optional click limit and optional position cycling.
- **Multi-position cycling** — record a list of (x, y) screen positions and have auto mode rotate through them.
- **Global hotkeys** — three configurable shortcuts (toggle auto, momentary auto, emergency stop) that work without window focus (on Wayland, only in part: see [Linux: X11 vs Wayland](#linux-x11-vs-wayland)). Combinations are captured interactively.
- **Emergency stop** — see [Safety](#safety): any button the app holds is released at once, whatever the configured durations.
- **Internationalization** — UI in 11 languages (English, French, Spanish, Portuguese, German, Italian, Russian, Chinese, Japanese, Arabic, Hebrew) with a mirrored right-to-left layout for Arabic and Hebrew; system language auto-detected on first launch, switchable at runtime.
- **Themes** — dark and light variants via [sv-ttk](https://github.com/rdbende/Sun-Valley-ttk-theme), togglable from the status bar.
- **Single instance** — a second launch brings the existing window to the foreground (Unix socket on Linux/macOS, loopback TCP on Windows) instead of starting a duplicate.
- **Desktop notifications** — optional, for start/stop/limit/panic/error events (`notify-send` on Linux, `osascript` on macOS, BurntToast on Windows).
- **Test panel** — live display of the last mouse event seen, useful for identifying side-button identifiers on a new mouse.
- **About tab** — app version, license, project link, author contact links, and a Python/OS line to paste into bug reports.

## Safety

An auto-clicker that cannot be stopped is dangerous. These are the guarantees
the engine gives, each covered by a deterministic test in
`tests/core/test_clicker.py`:

- **Emergency stop** (panic shortcut, default `Ctrl+Shift+X`, or `Esc` while
  the window has focus): auto mode starts no new click, and a button held for
  the click duration is released immediately — not after the remaining
  duration, interval or jitter. Hold mode stops until the trigger is pressed
  again. The shortcut acts on the engine directly, even when the window is busy.
- **Closing the app** (window, `Ctrl+C`, `SIGTERM`) releases any held button
  before exiting.
- **Input errors**: if the system refuses a click or a cursor move, auto mode
  stops with a visible message instead of clicking somewhere else or silently
  doing nothing. Errors are written to the log file.
- **No self-clicks**: when auto mode is started while the pointer is over the
  app window, it waits until the pointer leaves, so the first click cannot hit
  the app's own controls (on Wayland, 3 s at most: see below). The same applies
  when saved positions are turned off or removed while auto mode runs. The hold
  trigger never acts as an action button (the app would see its own clicks).
- **Visible activity**: the window title and the status bar show when the app
  is clicking. The status bar lists only the shortcuts that are actually
  registered.

What it cannot guarantee: a click already being sent at the exact instant of
the stop still completes (it is released at once), and if the operating
system refuses the release itself, the app can only report it.

## Installation

### Pre-built binaries (no Python required)

Download the standalone binary for your OS from the [latest GitHub
Release](https://github.com/ThomasMayor/py-autoclick/releases/latest):

| Platform | File | Notes |
|---|---|---|
| Linux x86_64 | `pyautoclick-linux-x86_64` | `chmod +x`, then run it. Needs glibc 2.35 or newer (Ubuntu 22.04, Debian 12 or later) since 0.5.0; 0.4.0–0.4.2 needed glibc 2.42. |
| Windows x86_64 | `pyautoclick-windows-x86_64.exe` | Double-click. SmartScreen may warn (the binary is unsigned): "More info → Run anyway". |
| macOS arm64 | `pyautoclick-macos-arm64.zip` | Unzip, drag `PyAutoClick.app` into `/Applications`. The app is unsigned: on first launch macOS refuses to open it; go to **System Settings → Privacy & Security** and click **Open Anyway** (older macOS: right-click → Open). Then grant the permissions described in [macOS](#macos). |

On Wayland, global shortcuts work only in part (on KDE Plasma, by its default settings, those using Ctrl, Alt, Meta or an F key): see [Linux: X11 vs Wayland](#linux-x11-vs-wayland).

### From PyPI

Recent distributions refuse `pip install --user` into the system Python
(PEP 668). Use [pipx](https://pipx.pypa.io/) or a virtual environment:

```bash
pipx install pyautoclick
pyautoclick
```

On Debian/Ubuntu, tkinter is a separate package: `sudo apt install python3-tk`.

### Development (editable)

```bash
git clone https://github.com/ThomasMayor/py-autoclick
cd py-autoclick
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
```

### Direct launch (no install)

```bash
python3 py-autoclick.pyw
```

The `.pyw` shim adds the project directory to `sys.path` so the package resolves without an install.

### Desktop launcher (GNOME / KDE / etc.)

Example `~/.local/share/applications/pyautoclick.desktop`:

```ini
[Desktop Entry]
Type=Application
Name=Py-Auto-click
Exec=/home/<you>/.local/bin/pyautoclick
Icon=/path/to/py-autoclick.png
Terminal=false
StartupNotify=true
StartupWMClass=PyAutoClick
```

For the standalone binary, point `Exec` at the binary. Its icon is inside the
bundle: download `py-autoclick.png` from the repository or remove the `Icon` line.

## Files, configuration and uninstall

Everything lives in one directory: `~/.config/autoclicker/` on Linux and macOS
(or `$XDG_CONFIG_HOME/autoclicker/`), `%APPDATA%\autoclicker\` on Windows.

| File | Purpose |
|---|---|
| `config.json` | Settings, written each time you change one in the UI |
| `config.json.corrupt-<date>` | A config that could not be read, kept aside instead of being overwritten |
| `pyautoclick.log` (+ `.1`-`.3`) | Rotating log (1 MB × 4); the first place to look when something fails |
| `app.lock` | Single-instance lock |
| `app.sock` (Linux/macOS), `app.port` (Windows) | Channel used by a second launch to bring the window forward |

Manual edits of `config.json` are honored on the next launch. Out-of-range
numbers are clamped to the nearest allowed value; other invalid values fall
back to their default (each case is logged).

Uninstall: `pipx uninstall pyautoclick` (or delete the binary / `.app`), then
delete the directory above and any `.desktop` file you created.

## Platform support

| Platform | Status | Notes |
|---|---|---|
| Linux X11 | ✅ **Reference platform** | All features; used daily by the author. |
| Linux Wayland | ⚠️ Partial | KDE Plasma: global shortcuts reported working by a user; by KWin's defaults, only those using Ctrl, Alt, Meta or an F key. Other desktops untested. See below. |
| Windows 10 / 11 | ⚠️ Not validated on real hardware | Starts since 0.5.0 (checked on CI runners); no earlier version did (see CHANGELOG). Reports welcome. |
| macOS (arm64) | ⚠️ Not validated on real hardware | Starts since 0.5.0 (checked on CI runners); no earlier version did. Needs two permissions; no side-button trigger. |

### Linux: X11 vs Wayland

On **Linux X11**: global mouse trigger, global keyboard shortcuts and live
mouse-event capture in the Test tab all work without configuration.

Under **Wayland**, an app cannot read the input meant for other apps.
py-autoclick runs as an X11 app through XWayland, so what it receives while
a native Wayland window has focus depends on the desktop. The app detects the
session type at startup and shows a warning banner in the *Shortcuts* tab.

| Feature | Status under Wayland |
|---|---|
| Hold-mode mouse trigger | Partial — only while an X11 / XWayland window is focused |
| Global keyboard shortcuts (toggle / panic / momentary) | **KDE Plasma**: reported working by a user with the default shortcuts (`Ctrl+Shift+E`). By KWin's default settings, shortcuts using Ctrl, Alt, Meta or an F key work in every app, others only while an X11 window is focused (see below). **Other desktops** (GNOME, Sway, …): not tested; expect them to fire only while an X11 window is focused |
| Auto mode (timer-driven clicks) | Works |
| Emergency stop | On KDE Plasma, the panic shortcut should work in every app (default `Ctrl+Shift+X`; not tested). Everywhere: `Esc` while the app window has focus, or the *Enable auto mode* checkbox |
| Starting auto mode from the window | Starts once the pointer leaves the window, or after 3 s at most: XWayland stops tracking the pointer over native Wayland windows, so move it away within 3 s |
| Test tab live mouse display | Partial (XWayland windows only) |

**KDE Plasma.** By default, KWin passes to X11 apps the keys typed in other
apps only while Ctrl, Alt or Meta is held, plus keys that type no character
(F1–F24, Esc, arrows, modifiers). So `Ctrl+Shift+1` or `F9` work everywhere,
while `Shift+1` alone fires only while an X11 window has focus. To lift the
limit, search System Settings for *Legacy X11 App Support* and allow all
keys; every X11 app can then read everything you type. Mouse buttons are not
passed by default either (KWin has a separate setting for them, not tested
with py-autoclick). Global shortcuts on KDE Plasma were reported working by
[@xad0x](https://github.com/xad0x) in
[#1](https://github.com/ThomasMayor/py-autoclick/issues/1); the rest of this
paragraph follows KWin's default settings (`XwaylandEavesdrops=Combinations`
in its source) and has not been tested here.

For full shortcut support on any desktop, log in to an X11 session ("GNOME on
Xorg", "Plasma X11"), or drive auto mode from the checkbox in the Auto tab.

**Arabic and Hebrew on Linux**: Tk on X11 has no bidirectional text support,
so these languages render reversed. They are not selected automatically on
Linux; you can still choose them in Settings.

### Windows

```powershell
pipx install pyautoclick   # or: py -m pip install pyautoclick inside a venv
pyautoclick
```

Windows specifics:
- **Lock & IPC**: `msvcrt.locking` for the single-instance lock, TCP loopback (`127.0.0.1:<random_port>`) instead of a Unix socket. The port is written to `%APPDATA%\autoclicker\app.port`.
- **Notifications** (optional): install the [BurntToast](https://github.com/Windos/BurntToast) PowerShell module — `Install-Module -Name BurntToast -Scope CurrentUser`. Without it, notifications are skipped silently.
- **Side mouse buttons**: reported by pynput as X1/X2 and shown as side buttons 8/9. Use the *Test* tab to see what your mouse emits.
- **Elevated windows**: Windows does not deliver input from a normal process to applications running as administrator.

Known untested edge cases on Windows (reports welcome):
- High-DPI scaling at 150 % / 200 %.
- Windows Sandbox / WSLg / Hyper-V isolation.
- Antivirus heuristics flagging `pynput` keyboard hooks.

### macOS

```bash
pipx install pyautoclick
pyautoclick
```

**Mandatory one-time setup**: macOS gates input capture and synthetic input.
After the first launch:

1. **System Settings → Privacy & Security → Accessibility**: add the app (the
   `.app`, your terminal, or the Python interpreter, depending on how you launch it).
2. **System Settings → Privacy & Security → Input Monitoring**: add the same entry
   (needed for global shortcuts and the hold trigger).
3. **Restart the app** — pynput does not pick up permissions retroactively.

Without these steps the shortcuts and the hold trigger do not fire, although
the app appears to run normally. The Test tab shows whether input capture
works. The bundle is not signed by a developer identity, so macOS may ask for
the permissions again after an update.

macOS specifics:
- **Lock & IPC**: standard POSIX (`fcntl.flock` + `AF_UNIX` socket).
- **Notifications**: `osascript display notification`, no extra install.
- **Side mouse buttons**: pynput on macOS reports every extra button as the
  middle button, so side buttons 8/9 are not offered as triggers; a *middle*
  trigger also fires on the side buttons. Mouse drivers (Logitech Options…)
  may intercept the buttons before pynput sees them.

## Testing: what is validated, and how

CI runs the suite on Linux, Windows and macOS with Python 3.11–3.14. Most
tests replace pynput with a fake (`tests/conftest.py`), so a green CI does not
prove that real input works on every OS. The layers are:

| Layer | What it proves | Where it runs |
|---|---|---|
| Unit tests (fake pynput) | Engine stop guarantees, settings loading/saving, i18n, hotkey dispatch, single-instance lock and IPC (POSIX) | Every CI job |
| Real-backend tests | Every button name resolves with the real pynput backend; the engine starts with the smallest backend vocabulary | Every CI job (Linux under Xvfb) |
| UI tests (`gui` marker) | The real Tk app: settings survive UI rebuilds, UI state follows the engine, Esc/panic, armed start, clamped inputs | Linux CI under Xvfb; opt-in locally (they take the focus and move the pointer) |
| Binary launch | The packaged app reaches "UI ready" | Release workflow, on each OS |
| Manual (physical) | Real clicks, real side buttons, permissions, Wayland | The protocol below, before a release |

Manual protocol (10 minutes, on each platform you can access):

1. Start the app from a fresh config directory; the Test tab shows your clicks and side buttons.
2. Hold mode: hold the trigger over a text editor → clicks; release → clicks stop.
3. Auto mode with a 2000 ms click duration: start it, press the panic shortcut during a press → the button is released at once (no drag/selection continues).
4. Tick *Enable auto mode* with the mouse → nothing clicks until the pointer leaves the window.
5. Auto mode with positions: record two positions with *Add (3s)*, enable cycling, start → clicks alternate between them.
6. Close the window while auto mode runs → no button stays pressed.
7. Change the language while auto mode runs → the checkbox stays ticked; the toggle shortcut stops it on the first press.

```bash
DISPLAY= python3 -m pytest tests/ -q                          # headless (fake pynput, gui tests skipped)
PYAUTOCLICK_GUI_TESTS=1 xvfb-run -a python3 -m pytest tests/ -q   # with the Tk app tests (virtual display only)
DISPLAY= python3 -m pytest tests/ -q -m "not linux_only"      # what the macOS/Windows jobs run
```

## Architecture

Layered package:

```
ui  →  services, core, persistence, i18n
persistence  →  core (button keys, numeric bounds), paths
core  →  paths
```

| Layer | Path | Responsibility |
|---|---|---|
| `paths` | `pyautoclick/paths.py` | Filesystem locations |
| `i18n` | `pyautoclick/i18n/` | Translation tables + locale detection |
| `persistence` | `pyautoclick/persistence/` | `Settings` dataclass + JSON IO + legacy migrations |
| `core` | `pyautoclick/core/` | `AutoClicker` engine, numeric bounds, `HotkeyManager`, single-instance lock + IPC |
| `services` | `pyautoclick/services/` | OS-side adapters (notifications, links) |
| `ui` | `pyautoclick/ui/` | Tk app, status bar, tabs (one class per tab), widgets |

The core layer has **no tkinter import** and is safe to use from non-UI
contexts (CLI, tests, future headless mode). The engine owns the runtime state
(auto mode running, hold active); `Settings` owns the configuration; widgets
only mirror them.

UI tabs are independent classes inheriting from `BaseTab`. The `App`
orchestrator passes them an `AppContext` (typed dataclass) carrying the
settings, translation function, clicker, and lifecycle callbacks.

## Requirements

- Python 3.11+ (pip/pipx installs), or nothing for the standalone binaries
- `pynput`, `sv-ttk` (installed automatically)
- Linux: tkinter (`python3-tk` on Debian/Ubuntu); optional `notify-send` (`libnotify-bin`) for notifications

## About this project — a vibe-coding experiment

This project started as an experiment in **vibe-coding** — building a non-trivial application in a language the author (Thomas) does not know deeply (Python). The goal was to see how far an LLM-driven workflow could go on real, production-quality code: layered architecture, tests, i18n with RTL support, cross-platform abstractions, atomic persistence, structured logging, packaging. The log of the initial experiment, with its figures at the time, is in [VIBE-CODING.md](VIBE-CODING.md).

The output is honest about its origin: most of the code was *generated* through dialogue, *refined* through iteration, and *validated* through automated audits — but every architectural decision was reviewed and approved by a human.

### Techniques used

- **Conversational pair-programming** with Claude (Anthropic) via Claude Code CLI. The author drives intent, the model drafts code, the author validates and redirects.
- **Multi-agent audits**: independent specialized agents review each step, and their findings are treated as hypotheses to reproduce before anything is changed.
- **Regression tests first**: each defect fixed during the audits got a test that fails on the old code for the right reason.
- **Layered package architecture** extracted from an initial 1300-line monolith over 6 phases, each with a checkpoint.
- **Strict typing** where it matters: mypy strict on the core, settings as a typed dataclass with `Literal` types and validators that never crash on bad input.
- **Atomic persistence**: settings written via `tempfile.mkstemp` + `os.fsync` + `os.replace`, so a crash mid-write cannot corrupt the JSON config.
- **i18n as data**: locales in JSON files, key and placeholder parity checked automatically, RTL layout mirroring from a `_meta.direction` field.
- **Cross-platform abstractions**: lock + IPC use `fcntl` + `AF_UNIX` on POSIX, `msvcrt` + TCP loopback on Windows; notifications dispatch to `notify-send` / `osascript` / PowerShell BurntToast.

### Honest limitations

- **Real-hardware validation**: only Linux X11 is used daily. Windows and macOS are checked in CI and by launching the binaries on CI runners, not on physical machines with real mice.
- **Translation quality**: 9 of the 11 languages were machine-generated (`_meta.machine_translated: true` in each JSON). Native speaker contributions welcome.
- **Plural rules**: simplified to `one`/`other` even for languages with richer rules (Russian, Arabic, Hebrew).
- **Wayland**: global keyboard shortcuts work only in part (KDE Plasma: reported working; by its default settings, only those using Ctrl, Alt, Meta or an F key; other desktops untested) — see above.
- **Positions outside the screen**: a saved position beyond the current screen (monitor unplugged, resolution changed) is clamped by the display server to the nearest edge; the app cannot detect it on every platform.

## License

GPLv3 (or later) — see [LICENSE](LICENSE). You may use, modify, redistribute,
and sell this software, but derivative works must remain GPLv3-compatible.
