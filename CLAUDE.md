# CLAUDE.md — py-autoclick engineering rules

This file is loaded automatically by Claude Code at session start. It captures
the **non-negotiable rules** and the **specific pitfalls** discovered while
building this codebase. Follow it strictly — these are not preferences,
they are mandatory operating procedures distilled from real bugs.

The bar is **CAC 40 enterprise quality**: every rule below was added because
violating it caused a production-grade incident (CI red, lost user data,
silent fallback, broken cross-platform support, etc.).

---

## 1. Hard rules — never violate

### 1.1 Never commit when local tests are not 100% green

Before any `git commit`, you MUST run the full suite **in every environment
combination CI will run**, and observe each run green. The mistake to never
make again: testing in only one mode locally and assuming the others "are
the same".

Mandatory commands (in order):

```bash
# (a) Headless mode — real pynput unavailable, conftest fakes it
DISPLAY= python3 -m pytest tests/ -q

# (b) Display mode — real pynput available; conftest still forces the fake
#     for determinism, BUT we also verify the imports don't crash with a
#     real backend loaded
python3 -m pytest tests/ -q

# (c) Tk app tests (`gui` marker, opt-in) and real-backend tests, on a
#     private virtual display only: gui tests take the focus, warp the pointer
#     and send real keys, so never enable them on the desktop session. This is
#     also the run that carries the coverage gate (`--cov`: 80 %).
PYAUTOCLICK_GUI_TESTS=1 env -u DBUS_SESSION_BUS_ADDRESS xvfb-run -a python3 -m pytest tests/ -q --cov --cov-report=term-missing
```

If `(a)`, `(b)` and `(c)` are not ALL green, do not push. **No exceptions.**

Run (c) takes about three minutes; split it by folder in parallel when in a
hurry (each `xvfb-run -a` gets its own display), but run all of it.

Pushing red CI for the team to see is a CAC 40-grade quality offense.

### 1.1.1 The "DISPLAY trap" — why this rule exists

Pynput's behavior changes drastically based on what's loaded at import time:

| Local DISPLAY | What loads | What `HotKey.parse("a")` returns |
|---|---|---|
| unset (`DISPLAY=`) | **Fake** pynput (conftest fallback) | `["a"]` (string list) |
| set (`DISPLAY=:0`) | **Real** pynput xorg backend | `frozenset({KeyCode("a")})` |
| CI under `xvfb-run` | **Real** pynput xorg backend | `frozenset({KeyCode("a")})` |

A test that pushes string keys (`hm._on_press("a")`) and asserts the
callback fires will work with the **fake** but silently fail with the
**real** pynput, because `frozenset({KeyCode("a")}).issubset({"a"})` is
`False` (different hash).

Our defense: `tests/conftest.py` **always** installs the fake. This
guarantees test determinism. What the fake cannot show (the real Button
vocabulary of each backend) is checked by `tests/core/test_buttons_backends.py`,
which runs the real pynput in subprocesses — see Pitfall #16.

### 1.2 Never import `pynput` at module load time outside `core/clicker.py`, `core/hotkeys.py` and `ui/`

`pynput`'s xorg backend tries to acquire an X display **at import time**. On
headless CI (or any container without `Xvfb`), `from pynput.mouse import Button`
raises `ImportError: failed to acquire X connection`.

The fix already in place: `pyautoclick/core/buttons.py` exposes button maps
through a `_ButtonMap` lazy proxy that only imports `pynput` on first
`__getitem__`. **Do not introduce new top-level `pynput` imports in
`core/`, `persistence/`, `i18n/`, or `services/`.**

If you add a helper that depends on `pynput`, decide:
- It's a runtime engine path → put it in `core/clicker.py` (already imports pynput).
- It's a pure helper → put it in `core/timing.py` or a new no-pynput module.
- It's a button mapping → extend `_ButtonMap` in `core/buttons.py`.

### 1.3 Never use bare `except Exception:`

Two acceptable forms only:

```python
# Form A — narrow exception with logging
try:
    risky_op()
except (OSError, ValueError):
    logger.exception("risky_op failed")

# Form B — at a thread boundary: a user callback, or a pynput backend call in
# a loop thread (backend errors share no base class), that must not kill it
try:
    user_callback()
except Exception:    # never let a UI callback kill the listener
    logger.exception("user callback raised")
```

Form B requires the **inline comment** explaining why. Without it, a code
reviewer will mark it as a smell.

### 1.4 Never call Tk from another thread, and never make a listener thread wait

Only the main thread touches Tk. A pynput listener thread, an engine loop or
the focus server must not even call `root.after`: from another thread, tkinter
waits for the main loop, and a waiting listener handles no further input (the
trigger release, the emergency stop). Those threads:

- stop the engine directly (`set_auto(False)`, `panic_stop()` are thread-safe);
- hand everything else to `App.post(task)`, a queue the Tk thread polls.

`root.after` remains right on the main thread itself, for timers. A signal
handler runs on the main thread too, but may interrupt anything: it only hands
off through `App.post` (Pitfalls #23 and #25).

### 1.5 Never write to user-controlled config files non-atomically

`Settings.save()` uses `tempfile.mkstemp` + `os.fsync` + `os.replace` so a
crash mid-write cannot corrupt `config.json`. Any new persistence path
must follow the same pattern. A truncated file will silently revert the
user's preferences.

### 1.6 Never run risky Git or remote operations on behalf of the user

This project follows the global rules in `~/.claude/CLAUDE.md`:
- No `git init`, `git add`, `git commit`, `git push`, `git tag`.
- No `gh` write commands (PR create/merge, issue comment, release).
- No `pip install` to user environment without consent.
- No PyPI uploads.

Always **propose the exact command in chat**; let the user run it.

---

## 2. General Python engineering rules (template — applies to any modern Python project)

This section is intentionally **project-agnostic** — copy it as-is into the
`CLAUDE.md` of a new project. It distills enterprise Python practices used
in CAC 40 / FAANG codebases.

### 2.1 Type system

**Rule**: every public function and class attribute is fully typed. Run
`mypy --strict` in CI. Use `from __future__ import annotations` at the top
of every module.

```python
# Bad
def fetch(url, timeout=10):
    ...

# Good
def fetch(url: str, *, timeout: float = 10.0) -> Response:
    ...
```

Use `typing.Literal`, `typing.Final`, `typing.Protocol`, `typing.NewType`
liberally. They cost nothing at runtime and lock invariants.

```python
# Discriminate string types that look identical
UserId = NewType("UserId", str)
ProductId = NewType("ProductId", str)

def get_orders(user: UserId) -> list[Order]: ...

# Caller mistake caught by mypy:
get_orders(some_product_id)  # type error
```

### 2.2 Naming conventions (PEP 8 + project conventions)

| Kind | Convention | Example |
|---|---|---|
| Module | `snake_case` | `single_instance.py` |
| Class | `PascalCase` | `AutoClicker`, `Settings` |
| Function / variable | `snake_case` | `set_cps()`, `click_count` |
| Constant | `UPPER_SNAKE` | `CONFIG_FILE`, `MAX_RETRIES` |
| Private | leading `_` | `_resolve_plural()` |
| Type alias | `PascalCase` | `Position`, `LanguageCode` |
| Test function | `test_<unit>_<scenario>_<expected>` | `test_load_rejects_unknown_trigger` |

### 2.3 Docstrings

Every public class and function has a docstring. Module-level docstrings
explain the module's *role* in the system. Style: Google or NumPy — pick
one and stay consistent.

```python
def jittered(value_ms: float, jitter_ms: float) -> float:
    """Return ``value_ms`` plus a uniform jitter in ``[-jitter_ms, +jitter_ms]``.

    Always clamped to a non-negative value (a negative sleep would raise).
    When ``jitter_ms <= 0`` the function is the identity (modulo the floor).
    """
    ...
```

Don't restate WHAT the code does (the type signature already does). Explain
WHY: invariants, edge cases, justifications for non-obvious choices.

### 2.4 Pure functions over methods with side effects

Prefer functions that take their inputs as arguments and return new values
over methods that mutate hidden state.

```python
# Bad — mutation by side effect, hard to test
class Cart:
    def add(self, item): self.items.append(item)
    def total(self): return sum(i.price for i in self.items)

# Better — separates state from logic
def total(items: Iterable[Item]) -> Decimal:
    return sum(i.price for i in items)
```

When mutation is needed (engines, caches), encapsulate it behind a class
with explicit setters and a `RLock`/`Lock` if cross-thread.

### 2.5 Dataclasses for data, classes for behavior

```python
# Pure data: dataclass (or attrs / pydantic for richer needs)
@dataclass(frozen=True)
class Point:
    x: int
    y: int

# Behavior + state: regular class
class Cache:
    def __init__(self, max_size: int) -> None: ...
    def get(self, key: str) -> Value | None: ...
```

Use `frozen=True` whenever the data is logically immutable — catches bugs
where someone mutates a "constant".

### 2.6 Resource management with context managers

Files, sockets, locks, subprocess pipes, database connections — never use
the bare `open()` / `acquire()` / `connect()` form. Use `with` or
`contextlib.contextmanager`:

```python
# Bad
f = open(path)
data = f.read()
f.close()  # not run if read() raises

# Good
with open(path) as f:
    data = f.read()

# For your own resources
@contextmanager
def acquired_lock(lock: Lock):
    lock.acquire()
    try:
        yield
    finally:
        lock.release()
```

The exception is when a resource must outlive the function scope (e.g. an
`fcntl.flock` held for the lifetime of the process — see
`acquire_single_instance_lock` in this codebase).

### 2.7 Exception handling

| Pattern | When |
|---|---|
| Specific `except (TypeA, TypeB):` | Default. Catch only what you can handle. |
| `except Exception:` with `logger.exception()` | Only at thread boundaries (callbacks, listeners) |
| `try/except/raise from` | Re-raise with context preserved |
| `contextlib.suppress(SomeError)` | When ignoring is the correct semantic |

```python
# Bad
try:
    parse(data)
except:        # bare except — catches KeyboardInterrupt, SystemExit too
    pass

# Bad
try:
    parse(data)
except Exception:    # too broad, no log
    return None

# Good
try:
    return parse(data)
except (ValueError, TypeError) as exc:
    logger.warning("parse failed for %r: %s", data, exc)
    return None

# Re-raise with chained context
try:
    fetch(url)
except OSError as exc:
    raise FetchError(f"could not fetch {url}") from exc
```

### 2.8 Logging, never `print()`

```python
# Bad
print(f"Error: {exc}")

# Good
import logging
logger = logging.getLogger(__name__)
logger.error("operation failed: %s", exc, exc_info=True)
```

Configure logging once at the application entry point (see
`pyautoclick/logging_config.py`). Use lazy `%s` formatting — the string is
only built if the level is enabled.

Levels:
- `DEBUG` — developer details
- `INFO` — lifecycle (startup, shutdown, config reload)
- `WARNING` — recoverable issues, fallbacks taken
- `ERROR` — operation failed but app continues
- `CRITICAL` — app cannot continue

### 2.9 Pathlib over `os.path`

```python
# Bad
import os
path = os.path.join(os.path.expanduser("~"), ".config", "app", "config.json")
if os.path.exists(path):
    with open(path) as f: ...

# Good
from pathlib import Path
path = Path.home() / ".config" / "app" / "config.json"
if path.exists():
    with path.open() as f: ...
```

`pathlib.Path` is cross-platform, immutable, and has clean methods for all
common operations.

### 2.10 f-strings over `%` and `.format()`

```python
# Acceptable in user-facing translations only (must support reorderable args)
"User {name} has {n} clicks".format(name=u, n=c)

# Preferred everywhere else
f"User {u.name} has {c} clicks"

# In logging — keep `%s` for lazy evaluation
logger.info("User %s has %d clicks", u.name, c)
```

### 2.11 No mutable default arguments

```python
# Bad — the same list is shared across all calls
def append_to(item, target=[]):
    target.append(item)
    return target

# Good
def append_to(item, target: list | None = None) -> list:
    if target is None:
        target = []
    target.append(item)
    return target

# Or with dataclasses
@dataclass
class Thing:
    items: list = field(default_factory=list)
```

### 2.12 Enums for fixed sets

```python
# Bad — string typo will not be caught
def set_status(status: str): ...
set_status("activ")   # silent bug

# Good
from enum import Enum
class Status(Enum):
    ACTIVE = "active"
    INACTIVE = "inactive"
    SUSPENDED = "suspended"

def set_status(status: Status): ...
set_status(Status.ACTIVE)
```

`Literal["active", "inactive"]` is also acceptable when an enum feels heavy.

### 2.13 Composition over inheritance

Inheritance ties subclasses to the parent's implementation, not just its
interface. Prefer:
- Composition (hold the dependency as an attribute)
- Protocols (`typing.Protocol`) for duck-typed interfaces
- `dataclass` mixins for data, abstract base classes for contracts

Inheritance is appropriate for true "is-a" relationships (`HoldTab` IS-A
`BaseTab` IS-A `ttk.Frame`).

### 2.14 Concurrency: pick one model and stay with it

| Model | Use when |
|---|---|
| `threading` | Blocking I/O, GIL-bound, mixing with sync libraries (this project) |
| `asyncio` | High-concurrency I/O, network servers, modern web stacks |
| `multiprocessing` | CPU-bound parallelism, isolation needed |

**Never mix asyncio and threading carelessly.** If you must, use
`asyncio.to_thread()` or `loop.run_in_executor()`.

When using `threading`:
- Always shutdown threads explicitly (no daemon-only patterns for shutdown order)
- Use `threading.Event` for signaling, `threading.RLock` for reentrant locks
- Snapshot mutable state at the start of a loop iteration (don't read it again under lock for every use)

### 2.15 Dependency management

- Pin both lower and upper bounds: `pynput>=1.7,<2`. Never `pynput` alone
  (uncontrolled upgrade) and never `pynput==1.7.6` (no security patches).
- Separate runtime vs dev dependencies. Use `[project.optional-dependencies]` in `pyproject.toml`.
- Lock file (`pip-tools`, `poetry.lock`, `uv.lock`) for reproducible installs in CI/prod.
- Run `pip-audit` or `safety` periodically to detect known CVEs.

### 2.16 SemVer + CHANGELOG

- Version strings follow `MAJOR.MINOR.PATCH` ([semver.org](https://semver.org/)).
- Every user-facing change goes in `CHANGELOG.md` under `## [Unreleased]`,
  using [Keep a Changelog](https://keepachangelog.com/) format.
- Tag releases with `git tag vX.Y.Z`; CI publishes from tags.

### 2.17 Testing pyramid

```
        /\
       /e2\        <- few, slow, expensive (UI smoke, packaged install test)
      /----\
     / int. \      <- some, moderate (cross-module, with real subprocesses)
    /--------\
   /   unit   \   <- many, fast, isolated (pure functions, mocked I/O)
  /____________\
```

- 70-80% unit tests
- 15-25% integration tests
- 5% end-to-end tests

Mark them: `@pytest.mark.unit` (default), `@pytest.mark.integration`,
`@pytest.mark.e2e`. CI runs unit always, integration on PRs, e2e nightly.
(This project registers other markers, see §4.6, and its CI does not split
the runs this way.)

### 2.18 Test structure: AAA (Arrange-Act-Assert)

```python
def test_settings_save_then_load_is_identity(tmp_config_dir):
    # Arrange
    s = Settings.load()
    s.cps = 33
    s.theme = "light"

    # Act
    s.save()
    reloaded = Settings.load()

    # Assert
    assert reloaded == s, "roundtrip lost data"
```

A test that mixes arrange/act/assert in interleaved fashion is hard to
review. Use blank lines to separate the three phases.

### 2.19 Property-based testing for parsers and validators

When testing a function that processes structured input, complement
example-based tests with [Hypothesis](https://hypothesis.readthedocs.io/):

```python
from hypothesis import given, strategies as st

@given(st.text())
def test_t_never_raises_on_arbitrary_key(key):
    """t() must never crash on any string key — fallback to raw key."""
    result = t(key, "fr")
    assert isinstance(result, str)
```

Hypothesis finds edge cases human imagination misses (empty string,
huge string, mixed scripts, surrogate pairs).

### 2.20 Avoid global mutable state

```python
# Bad — global mutable state
CACHE = {}
def get(key):
    if key not in CACHE: CACHE[key] = expensive(key)
    return CACHE[key]

# Better — encapsulate in a class with explicit lifecycle
class Cache:
    def __init__(self): self._store = {}
    def get(self, key): ...

# Acceptable — module-level singleton with explicit reset for tests
_TABLES: dict | None = None
def reset_cache() -> None:
    global _TABLES
    _TABLES = None
```

The third form is what `pyautoclick/i18n/core.py` uses. The `reset_cache()`
function is mandatory for testability — without it, tests pollute each
other.

### 2.21 "Functional core, imperative shell"

Push side effects to the **edges** of your application:

```
┌─────────────────────────────────────────────┐
│  Imperative shell (UI, IO, network, time)   │  ← handles side effects
│  ┌───────────────────────────────────────┐  │
│  │   Functional core (pure logic)        │  │  ← takes inputs, returns outputs
│  │   - data transformations              │  │
│  │   - validation                        │  │
│  │   - calculations                      │  │
│  └───────────────────────────────────────┘  │
└─────────────────────────────────────────────┘
```

The pure core is trivial to test (no mocks needed). The shell is small
enough to test with a few integration tests.

`pyautoclick/core/timing.py` is pure (no I/O). `pyautoclick/core/clicker.py`
is the shell (threads, mouse listener, controller).

### 2.22 Avoid premature optimization, profile first

```python
# Don't write
result = sum(map(lambda x: x ** 2, large_list))   # "faster than for loop"

# Until you've measured. The for loop is often faster in CPython:
total = 0
for x in large_list:
    total += x ** 2

# When you do optimize, profile:
import cProfile
cProfile.run("expensive_call()")
```

Use `timeit`, `cProfile`, `py-spy`, or `scalene` before optimizing. Most
performance "fixes" without a profile make the code slower or unreadable.

### 2.23 Imports order (enforced by `ruff` / `isort`)

```python
"""Module docstring."""

from __future__ import annotations

# 1. Standard library
import json
import logging
from pathlib import Path

# 2. Third-party
import pytest
from pynput import mouse

# 3. First-party (this project)
from pyautoclick.core.timing import jittered
from pyautoclick.persistence.settings import Settings
```

Each group separated by a blank line, alphabetical inside the group.

### 2.24 Avoid `if __name__ == "__main__":` for anything but the entry point

CLI wrappers, debug snippets, demo code — these don't belong inside a
library module. They make the module heavier to import and obscure the
real API. Keep them in dedicated `__main__.py` or `examples/` files.

### 2.25 Configuration via dataclass, not module-level globals

```python
# Bad
CACHE_SIZE = 100
TIMEOUT = 30
def fetch(url): use(CACHE_SIZE, TIMEOUT)

# Good
@dataclass(frozen=True)
class Config:
    cache_size: int = 100
    timeout: float = 30.0

def fetch(url: str, config: Config): ...
```

The dataclass version is testable (pass a Config with custom values),
documented (one place to see all options), and validatable.

---

## 3. Architecture invariants

### 3.1 Layer dependency direction (one-way only)

```
ui  →  services, core, persistence, i18n, logging_config
persistence  →  core (button keys, numeric bounds), paths
core  →  paths
```

A layer may import from layers to its right but never to its left.
**Verify before merging**: `grep -rn "from pyautoclick.ui" pyautoclick/core pyautoclick/persistence pyautoclick/i18n pyautoclick/services`
and `grep -rn "from pyautoclick.persistence\|from pyautoclick.services\|from pyautoclick.i18n" pyautoclick/core`
must both return zero results. `persistence` may import only the pure modules
`core.buttons` and `core.limits` from `core`.

### 3.2 No `tkinter` import in `core/`, `persistence/`, `i18n/`, `services/`

These layers must remain UI-agnostic so they're testable headless and
reusable from a future CLI / daemon mode.

### 3.3 Each tab is a `BaseTab` subclass

`pyautoclick/ui/tabs/base.py` is an `abc.ABC` with `@abstractmethod build()`.
A new tab must inherit, declare `title_key`, and implement `build()`. It
must use the RTL helpers (`self.col(0)`, `self.col(1)`, `self.side("left")`,
`self.sticky_label`) instead of hardcoding `column=0`/`column=1` and
`sticky="w"`/`sticky="e"`. RTL languages mirror the layout dynamically;
hardcoded directions break Arabic/Hebrew users.

### 3.4 Settings is the source of truth

UI controls write to `Settings`, not directly to `AutoClicker`:

```python
# Correct
self.settings.cps = v
self.clicker.set_cps(v)
self.commit()

# Wrong — Settings would not reflect the change, persistence breaks
self.clicker.set_cps(v)
```

When a user-typed value is invalid, the fallback comes from `Settings`,
not from the clicker's internal state.

---

## 4. Tests requirements (CAC 40 standard)

### 4.1 Headless by default

Every test runs without `DISPLAY`. If a new test imports a module that
loads `pynput`, either:
- Add a `pytest.mark.linux_only` marker AND ensure there's a non-marked
  alternative covering the same logic via mocks.
- Refactor the production code so the import is lazy (preferred).

### 4.2 Coverage gate

Target: **80 %+ on `core/`, `persistence/`, `i18n/`, `services/`**. UI
modules are excluded (require Tk). When adding a new module to those
folders, add corresponding tests in the same PR.

Coverage is measured only when a run asks for it (`--cov`), and the gate
(`fail_under` in `pyproject.toml`) applies to those runs: a run of a few test
files must not fail on it. CI passes `--cov` on every pytest run;
`tests/test_smoke.py` checks that `ci.yml` does.

### 4.3 No `time.sleep()` in tests

`time.sleep` is the #1 cause of flaky tests. Use `threading.Event` to
synchronize between threads or processes:

```python
# Bad — race condition under CI load
p = multiprocessing.Process(target=child)
p.start()
time.sleep(0.1)
assert ...

# Good
ready = multiprocessing.Event()
p = multiprocessing.Process(target=child, args=(ready,))
p.start()
assert ready.wait(timeout=5), "child failed to signal ready"
assert ...
```

### 4.4 Every assertion has a message

```python
# Bad
assert s.cps == 15

# Good
assert s.cps == 15, "default cps must be 15"
```

The message is what the failure log shows; without it, debugging requires
a checkout + local reproduction.

### 4.5 Tests are organized by module under test

Mirror the source tree:

```
tests/persistence/test_settings.py     ←→ pyautoclick/persistence/settings.py
tests/i18n/test_translation.py         ←→ pyautoclick/i18n/core.py
tests/core/single_instance/test_lock.py ←→ pyautoclick/core/single_instance.py
tests/test_smoke.py                     ←→ cross-cutting smoke tests
```

**No `__init__.py` in `tests/` subdirectories** — they break
`pytest-xdist` partitioning and conflict with rootdir-based discovery.

### 4.6 Markers must match `pyproject.toml`

Currently registered: `linux_only` (needs Linux and X11), `integration`
(starts other processes), `gui` (builds the real Tk app or drives the real
listeners; skipped unless `PYAUTOCLICK_GUI_TESTS=1`, to be set only under
`xvfb-run` because these tests take the focus, warp the pointer and send real
keys; once the variable is set, a gui test without a display fails instead of
being skipped). Adding a new marker
requires a line in `[tool.pytest.ini_options].markers` (we use
`--strict-markers` so unknown markers fail collection).

### 4.7 Edge cases to always cover for input-handling code

1. None / empty input
2. Type mismatch (str where int expected, list where dict expected)
3. Unhashable input (list / dict where a key is expected — see `_safe_lookup`)
4. Out-of-range numeric (negative, zero, max + 1)
5. Unicode (RTL strings, emoji, combining characters)
6. Malicious input (path traversal, code injection in JSON)

Every PR adding a new validator or parser must add tests for these 6
families.

### 4.8 Mock at the boundary, not within the unit

Mock `subprocess.Popen`, `socket.socket`, `os.environ` — never mock our
own internal functions. If a test requires mocking an internal helper,
the production code is too coupled and needs refactoring.

One accepted seam: `App._pointer_over_window`, the app's only reading of the
pointer position, which the UI tests replace instead of warping the real
pointer (warping is kept for the few tests that are about it).

---

## 5. Pre-commit checklist

Run **all of these** locally before any push:

- [ ] `ruff check pyautoclick tests` → no errors
- [ ] `ruff format --check pyautoclick tests` → no diff
- [ ] `mypy pyautoclick` → `Success: no issues found`
- [ ] **`DISPLAY= python3 -m pytest tests/ -q`** → all green (headless mode)
- [ ] **`python3 -m pytest tests/ -q`** → all green (display mode — catches
  fake/real divergence, see §1.1)
- [ ] **`PYAUTOCLICK_GUI_TESTS=1 env -u DBUS_SESSION_BUS_ADDRESS xvfb-run -a python3 -m pytest tests/ -q --cov --cov-report=term-missing`**
  → all green, `gui` tests included, coverage gate met (see §1.1 c)
- [ ] **`DISPLAY= python3 -m pytest tests/ -q -m "not linux_only and not gui" --cov`**
  → green and coverage comfortably above 80 % (the closest local run to the
  macOS / Windows CI jobs; the Windows jobs also skip the POSIX-only lock
  tests — see Pitfall #14)
- [ ] `find pyautoclick -name '*.py' -exec python3 -m py_compile {} +` → no SyntaxError
- [ ] `CHANGELOG.md` updated under `## [Unreleased]` if user-visible change
- [ ] If a new translation key was added, all 11 locales contain it
  (`tests/test_smoke.py::test_locale_key_parity_with_english` enforces this)
- [ ] If a new language was added: `LANGUAGES`, `LANG_LABELS`, and the
  `LanguageCode` `Literal` in `persistence/settings.py` are all updated
- [ ] If a new platform-specific path was added, both POSIX and Windows
  branches in `core/single_instance.py` and `services/notifications.py`
  handle it
- [ ] If a new exception type was added, no broad `except Exception:`
  swallowing it without `logger.exception()`

---

## 6. Pitfalls catalogue (what bit us, how to avoid)

### Pitfall #1 — pynput requires DISPLAY at import time

**Symptom**: tests pass locally with X11 but fail with
`ImportError: failed to acquire X connection` on CI.

**Cause**: `from pynput.mouse import Button` at the top of
`core/buttons.py` triggered `pynput/__init__.py` which loaded the xorg
backend, which tried to open `:0` and failed.

**Fix**: `_ButtonMap` lazy proxy in `core/buttons.py` defers the import
to the first `__getitem__` call. Pure helpers like `jittered()` live in
`core/timing.py` (no pynput).

**Prevention**: when adding code in `core/`/`persistence/`/`i18n/`, run
`DISPLAY= python3 -c "from <new_module> import *"` to verify
import-time independence from pynput.

### Pitfall #2 — `LanguageCode` Literal out of sync with `LANGUAGES`

**Symptom**: a perfectly valid config with `language="es"` is silently
reset to None on load.

**Cause**: `Literal["en", "fr"]` was hardcoded in `settings.py` and
forgotten when 9 new languages were added to `i18n.core.LANGUAGES`.

**Fix**: `LanguageCode = Literal["en", "fr", "es", "pt", ...]` now lists
all 11. The validator in `_validate("language", ...)` reads from this
single source.

**Prevention**: whenever you add `"<code>"` to `LANGUAGES`, immediately
add it to the `LanguageCode` `Literal`. Add a test to
`tests/i18n/test_translation.py` that asserts the language is accepted
by `Settings.load`.

### Pitfall #3 — Migration ordering: legacy values lost

**Symptom**: a v0 config with `"action": "Clic droit"` (French label)
loads with `action == "left"` (default) instead of `action == "right"`
(the migrated value).

**Cause**: `_assign_validated` rejected the unknown value before the
migration, which then ran on the validated settings, had a chance to map it.

**Fix**: `migrate_legacy_data(raw_dict)` runs **before** field-by-field
validation, in `Settings.load`. It is the only pass: nothing is migrated
after validation.

**Prevention**: any data normalization (renaming, mapping, type
coercion of legacy values) MUST run on the raw input before semantic
validation rejects unknowns.

### Pitfall #4 — `unittest.mock.patch` swallows the real ImportError

**Symptom**: `AttributeError: module 'pyautoclick.persistence' has no
attribute 'settings'` even though `pyautoclick/persistence/settings.py`
clearly exists.

**Cause**: `mock.patch("pyautoclick.persistence.settings.X")` calls
`importlib.import_module("pyautoclick.persistence.settings")`. If that
import raises `ImportError` (because of a transitive pynput issue, for
example), `mock` catches it silently and falls back to
`getattr(persistence, "settings")`, which fails with `AttributeError`.

**Fix**: always reproduce the import directly to get the real error:

```bash
DISPLAY= python3 -c "import pyautoclick.persistence.settings"
```

### Pitfall #5 — `template.format(...)` crashes on unresolved ICU plural

**Symptom**: `ValueError: unexpected '{' in field name`.

**Cause**: when the plural dispatch can't determine `one`/`other` (e.g.
because the kwarg `n` is missing or non-int), the template still
contains `{n, plural, one {...} other {...}}`. Calling `str.format` on
this string fails because `n,` is not a valid field name.

**Fix**: catch `ValueError` alongside `KeyError`/`IndexError` in `t()`.

**Prevention**: when adding new templating syntax, write at least one
test where the kwargs do not match what the template expects.

### Pitfall #6 — Empty `__init__.py` in `tests/` subdirs blocks `pytest-xdist`

**Symptom**: `pytest -n auto` fails with mysterious
`AttributeError: module 'pyautoclick' has no attribute '__path__'`.

**Cause**: empty `__init__.py` files turn `tests/foo/` into a package,
which fights pytest's rootdir-based discovery and breaks
parallelization.

**Fix**: don't create `__init__.py` in `tests/` unless there's an
explicit `tests/foo/conftest.py` that needs to be a package.

### Pitfall #7 — Magic numbers and colors duplicated across UI files

**Cause**: `padding=20`, `pady=8`, `#cc4444`, `"☀"` were repeated in 8
files; changing one required 8 edits.

**Fix**: `pyautoclick/ui/constants.py` and `pyautoclick/ui/colors.py`
centralize them. The CI lint config doesn't catch this — it's a code
review responsibility.

**Prevention**: any new numeric UI constant or color string goes into
the centralized files first, then is imported. If you find yourself
typing `padding=` or `#xxxxxx` in a tab file, stop and add the constant.

### Pitfall #8 — GitHub topics input is one-at-a-time

**Symptom**: pasting "autoclicker python tkinter ..." in the Topics
field gets the whole string treated as one tag and rejected for length.

**Fix**: type each topic + Enter. GitHub recognizes Enter, space, and
comma as separators.

### Pitfall #9 — pyproject URL case sensitivity matters

**Symptom**: GitHub URL renders as `thomasmayor/py-autoclick` instead
of `ThomasMayor/py-autoclick` even though the routing works either way.

**Fix**: use the exact case as displayed on the GitHub profile.

### Pitfall #10 — Forgetting `ruff format` after creating a new file

**Symptom**: lint job fails on CI even though `ruff check` passes.

**Cause**: `ruff check` and `ruff format --check` are two distinct
gates. New files written without going through `ruff format` will fail
the format check even if the lint check passes.

**Fix**: after writing any new `.py` file, run `ruff format <file>` (or
`ruff format pyautoclick tests` for everything) before the pre-commit
checklist.

### Pitfall #11 — Tests filtered by marker → exit 5 (no tests collected)

**Symptom**: `pytest -m "not linux_only"` exits with code 5 on Win/Mac
because every test in the suite carries `pytest.mark.linux_only`.

**Fix**: maintain a baseline of cross-platform tests in
`tests/test_smoke.py` (no markers) so the runner always finds something
to execute regardless of the marker filter.

### Pitfall #12 — Race conditions silently absorbed by the GIL

**Symptom**: tests pass locally on CPython but fail on PyPy or under
heavy load.

**Cause**: cross-thread state in `AutoClicker` was originally read/written
without explicit locks. CPython's GIL hides the bug for ints/floats but
it's still UB.

**Fix**: `AutoClicker` uses an `RLock` and snapshots all loop variables
at the start of each iteration. Setters go through `set_xxx` methods
that take the lock.

**Prevention**: any new field on `AutoClicker` that might be read by a
loop while written by the UI thread must follow the snapshot+lock
pattern.

### Pitfall #13 — Mock divergence: tests pass with the fake but fail with the real dependency

**Symptom**: 226 tests pass locally with `DISPLAY=` (fake pynput injected
by conftest fallback), then 12 fail on CI under `xvfb-run` where the real
pynput loads.

**Cause**: the fake's `HotKey.parse("a")` returned `["a"]` (string list)
while the real one returns `frozenset({KeyCode("a")})` (objects with
different hash). Tests pushing `hm._on_press("a")` worked with the fake
because `"a" in {"a"}` is `True`, but with the real backend
`KeyCode("a") != "a"` so the combo never matched and callbacks never
fired. Local runs and CI **disagreed silently** because each loaded a
different backend.

**Fix**: `tests/conftest.py` now **always** installs the fake. Tests are
deterministic regardless of the local DISPLAY state.

**Prevention** — the rule that prevents future occurrences:

1. The pre-commit checklist (§5) MUST run pytest in **both** display modes
   (with and without DISPLAY set), as documented in §1.1. A passing run
   in only one mode is a false-green.
2. When a test uses a manually-built input (here: a string key), prefer
   building it via the same code path the production uses (here:
   `keyboard.HotKey.parse(combo)`) — that way mock and real diverge less.
3. When you write a fake for a third-party library, add a comment
   documenting EXACTLY which observable behaviors of the real library it
   does and does not emulate. The fake in `tests/conftest.py` now lists
   its limitations explicitly.

### Pitfall #14 — Coverage earned by accident from background threads

**Symptom**: all tests pass everywhere, yet the macOS CI jobs fail the
80 % coverage gate (77.7–79.8 %) while Linux and Windows pass. The total
varies between Python versions on the same commit.

**Cause**: `AutoClicker` starts its hold/auto loop threads in `__init__`.
No test exercised the loops on purpose, but tests that merely set
`holding` / `auto_running` let a loop iteration run *sometimes* before
`shutdown()`. Those lines counted as covered only when the scheduler
happened to run the thread. macOS skips the `linux_only` tests, so its
margin above the gate was below 1 point and the lottery decided the build.

**Fix**: deterministic loop tests in `tests/core/test_clicker.py`: a
recording controller replaces the pynput controller, tests wait on a
`threading.Event` (never `time.sleep`), and every test ends with
`shutdown()` + thread join before comparing counters.

**Prevention**:

1. Code running on a background thread gets its own deterministic test;
   coverage reached "through" another test does not count.
2. Before pushing, also run the suite nearly as macOS/Windows CI does
   (`-m "not linux_only and not gui" --cov`, see §5) and look at the margin
   above 80 %.
3. To check who covers a line: `--cov-context=test`, then
   `coverage json --show-contexts`. A line covered by an unrelated test
   or by another test's `setup` phase is a race, not coverage.

### Pitfall #15 — Binaries built with a security-only Python branch ship a stale runtime

**Symptom**: `pip-audit` is clean, yet the Windows and macOS binaries of
v0.4.1 bundled Python 3.12.10 while the Linux one bundled 3.12.16
(visible as `pythonLocation` in the release logs).

**Cause**: once a CPython branch enters its security-only phase,
python.org publishes source releases only; `actions/setup-python` then
serves the last Windows/macOS installer (3.12.10), while Linux gets the
newest patch. PyInstaller embeds that interpreter, so ~60 security fixes
(about 15 CVEs) were missing from two of the three binaries.

**Fix**: the release workflow (`publish.yml`) builds with Python 3.14, a
branch in full support with installers on every OS.

**Prevention**:

1. Build distributed binaries with the newest Python branch that still
   ships Windows/macOS installers; bump it every year (October) when that
   branch moves to security-only.
2. After each release, compare the `pythonLocation` lines of the three
   build jobs in the release logs: the patch versions must match.
3. `pip-audit` does not cover the interpreter or the libraries bundled
   with it (OpenSSL, expat, Tcl/Tk): check those separately.

### Pitfall #16 — The fake pynput hid a start-up crash on Windows and macOS

**Symptom**: 13 green CI jobs, yet v0.4.0–0.4.2 could not start on Windows
or macOS: `AttributeError: type object 'Button' has no attribute 'button8'`.

**Cause**: pynput's backends do not share one `Button` enum (xorg:
`button8`…`button30`; win32: `x1`/`x2`; darwin: left/middle/right only).
The fake `Button` namespace in conftest had every name, so no test could see
a missing one.

**Fix**: `core/buttons.py` resolves keys per backend (aliases, `available()`,
`effective()`); `tests/core/test_buttons_backends.py` runs the real pynput in
subprocesses, including its `dummy` backend, which has darwin's members.

**Prevention**: a fake must not be more permissive than the narrowest real
implementation. When code names a third-party constant, check it exists in
every backend, and keep one test that runs without the fake.

### Pitfall #17 — Never hold a lock across a call that may wait for another thread

**Symptom** (found by audit, reproduced with faulthandler): re-recording a
shortcut could freeze the app.

**Cause**: `HotkeyManager` called the hotkey callbacks while holding its
lock; the callbacks call `root.after`, which from a worker thread *waits*
for the Tk main thread, while the main thread waited for the same lock in
`configure()`. The engine has the same trap on Windows: `SendInput` waits for
the low-level mouse hook, whose callback (`AutoClicker._on_click`) takes the
engine lock.

**Fix**: collect callbacks under the lock, call them after releasing it; the
engine never holds its lock across a controller call or a callback.

**Prevention**: under a lock, only read and write state. Callbacks, I/O and
pynput controller calls happen outside. (Since 0.5.3 no worker thread calls
`root.after` at all: rule 1.4.)

### Pitfall #18 — Tk widgets call their command when the code sets them

**Symptom**: any click rate above 50 was reset to 50 at every start.

**Cause**: `ttk.Scale.set()` runs the scale's `command`; the build code set the
slider (max 50) after attaching the command, which then saved 50.

**Prevention**: a callback that writes settings must ignore values equal to
the current setting, or be attached after the initial `set()`. Cover it with a
`gui` test that builds the app from a config and reads the config back.

### Pitfall #19 — A Spinbox `to=` only limits its arrows

**Symptom**: a typed 900000 ms interval was used and saved, then reset to the
100 ms default at the next start; a huge value could overflow the loop wait.

**Fix**: one bounds table, `core/limits.py`, used by the spinboxes, the UI
clamp (`BaseTab.apply_int_setting`), `Settings.load` (clamp to the nearest
bound) and the engine setters. Saved positions are bounded there too
(`POSITION_COORDINATE`).

**Prevention**: a numeric limit is defined once, in `core/limits.py`. A
numeric field is wired with `BaseTab.bind_int_field`: its text is applied on
Enter, on a focus change, after a pause in typing (never while auto mode
runs), before a start and when the window closes; it is read in base ten
(through a Tk variable, Tk 8.6 takes "0500" for octal).

### Pitfall #20 — pynput names a key differently on each system

**Symptom**: Shift+1 could not be recorded ("Unrecognized key: exclam"). Once
accepted, `<shift>+!` would never fire on Windows, and fired on Shift alone on
Linux after Shift was released first.

**Cause**: `Listener.canonical()` differs per backend. Windows folds every key
press to the character the key types without modifier (`1`); X11 and macOS keep
the character typed (`!`) and report a release at the level current at release
time (`1` once Shift is up). Under AltGr or in a second layout group, the xorg
backend reads another character than Tk shows. Tk 8.6 names `!` "exclam",
Tk 9 names it "!".

**Fix**: `capture_dialog.key_token` writes the token pynput reports on the
running system; `HotkeyManager` forgets the pressed character keys when a
modifier is released or a release matches no pressed key (a held key repeats
as presses only, so the final release can match a repeat); X11 AltGr captures
are refused.

**Prevention**: check a combo against the real listener, not only the fake:
`tests/ui/test_hotkey_capture_x11.py` types real keys under Xvfb (hold an X
connection before `setxkbmap`: Xvfb resets its keymap when its last client
leaves). Windows and macOS have no such test yet.

### Pitfall #21 — Recording a shortcut ran it

**Symptom**: pressing Ctrl+Shift+E in the capture dialog, to record it again,
started auto mode: real clicks on the desktop.

**Cause**: the global listener sees every key, whatever window has the focus; a
modal dialog does not stop it. Pausing it is not enough either: a key still held
when the dialog closes keeps repeating, and would fire its new shortcut.

**Fix**: `HotkeyManager.set_suspended` silences the bindings during a capture,
except those marked `always` (emergency stop); the dialog reports the combo once
the recorded key itself is released (a modifier released first does not count),
and only one dialog can be open.

**Prevention**: any UI that asks the user to press keys or buttons must consider
what the global listeners do with them. Never suspend the emergency stop.

### Pitfall #22 — sv-ttk overrides the colors of ttk styles

**Symptom**: the About links ignored the color of their `Link.TLabel` style.

**Cause**: on each `<<ThemeChanged>>`, sv-ttk calls `tk_setPalette`, which sets
`foreground` and `background` on every widget; a widget option wins over a style.

**Fix / prevention**: a ttk widget colored by its own style clears both options
on `<<ThemeChanged>>` (see `LinkLabel`).

### Pitfall #23 — A listener thread that waits for the window delays the stop

**Symptom** (found by review, reproduced with the real pynput under Xvfb): at
200 clicks per second over the theme button, hold mode went on clicking after
the trigger was released (670 clicks in 3 s). The emergency stop waited for a
busy window when the toggle shortcut had been pressed first.

**Cause**: the listener callbacks called `root.after`. From a thread, that call
waits for the Tk main loop. A pynput listener handles one event at a time: the
release that ends a hold queued behind one window round trip per click, the
engine's own clicks included.

**Fix**: rule 1.4. The engine updates its state before calling `on_button_seen`;
shortcuts that stop act on the engine at once; the rest goes through `App.post`.
A start posted by a shortcut carries the engine generation read when the key
was pressed, so a stop that came later cancels it. The follow-up a stop posts
(`App._after_listener_stop`) stops again only what is running by then: every
stop bumps the generation, so a second one would cancel the start of a key
pressed again meanwhile.

**Prevention**: a callback given to a listener, to the engine or to the focus
server returns at once. The fake pynput has no thread and cannot show this
class of defect: `tests/ui/test_real_listeners_x11.py` drives the real app with
the real listeners, and `TestListenerThreadsNeverWaitForTk` calls each callback
from a thread while the Tk thread is busy.

### Pitfall #24 — X11 names a key by its shift level, on press and on release

**Symptom**: after Alt down, Shift down, Alt up, Shift up, a plain `k` fired
`<alt>+k`. With `setxkbmap -option grp:alt_shift_toggle`, any Shift press made
Ctrl+E fire the default Ctrl+Shift+E.

**Cause**: pynput's xorg backend reports the keysym at the level current at each
event. Alt released while Shift is held is `Meta_L`; Tab is `ISO_Left_Tab`; with
the layout-switch options, Shift itself is released as `ISO_Next_Group`. The
release matched nothing and the first name stayed in `pressed`. (Pitfall #20
is the same effect for keys that type a character.)

**Fix**: `HotkeyManager` folds the known pairs (`_X11_LEVEL_ALIASES`) and, in
doubt, empties `pressed`: a missed combo is safer than one fired by a stuck
key. Three cases:

- any release of an ISO keysym, even one that matches a pressed key. With
  Shift down, Alt down, Shift up, Alt up, Alt is *pressed* as `ISO_Next_Group`
  and Shift is released under that same name (a second version of the fix,
  "only when it matches nothing", left Shift stuck there);
- a release of `Caps_Lock` or `Shift_Lock` while Shift is among the pressed
  keys (`shift:both_capslock` releases Shift under that name). Not otherwise:
  emptied at every Caps Lock tap, a held hold-to-click stopped on any layout
  (a third version did that);
- a release of any other named key (a bare X11 key code: `canonical()` turns
  every named key but the modifiers into one) that matches no pressed key.

Only X11 keysyms: on macOS, pynput reports the fn key, press and release alike,
as a release of an unknown key, and emptying `pressed` there broke Ctrl+F6 (a
regression of the first version, found by review).

A toggle binding ends only when one of its own keys is released. Ended as soon
as its keys were no longer all in `pressed` (emptied as above, or a character
key forgotten at a modifier release), the repeat of its key still held toggled
again: auto mode started, then stopped. A hold-to-click binding is released
at once (clicking stops).

Known limit: emptying `pressed` forgets the modifiers still held (they do not
repeat). After an AltGr release on a European layout, or at each Shift release
with `grp:alt_shift_toggle` or `shift:both_capslock`, a shortcut pressed
without lifting Ctrl first is missed. Asking the X server which keys are down
after such a release would remove it.

**Prevention**: a first version of the fold named `Key.print_screen` and
`Key.pause`, which pynput's macOS backend lacks: the app would not have started
there, and its `dummy` backend did not show it (it has every name). Name only
members every backend has; `test_every_key_name_in_the_code_exists_on_each_backend`
reads pynput's sources for that. And keep the fake no more permissive than the
real library: it compared a `Key` member equal to the parsed `<tab>`, which the
real one does not. A rule about key names is checked on the real listener
under each XKB option that renames keys, with every press and release order of
two and three modifiers, random sequences, and a run of ordinary use compared
with the previous release (fired without its keys, fired twice, missed): a
unit test only replays the orders one thought of, and each fix of this pitfall
broke a neighbouring case.

### Pitfall #25 — What the 0.5.3 review taught about tests

A severe review of 0.5.2 found 49 defects although every suite was green.
The rules it left:

1. **A test must be seen failing.** Mutate a copy of the code (or put the old
   file back) and run the new test against it. Nine of the twelve settings
   pushed to the engine at start-up could be removed without any test failing.
2. **"Did not start" must also mean "is not armed".** With the pointer over the
   shown window a start waits instead of starting, and a test that only reads
   `auto_running` passes for the wrong reason.
3. **An `xfail` names its exception** (`raises=`) and reports a broken
   precondition with `pytest.fail`, or the precondition passes as the expected
   failure.
4. **A signal handler does nothing but hand off** (`App.post`): logging from it
   can interrupt the write of another log line, raise, and lose the signal.
5. **A ttk button fires on the key press**: a dialog it opens ignores that key
   until it is released, or key repeat types into the dialog.
6. **With sv-ttk, a colour is never read from the style nor left on the widget
   alone**: once a theme is applied, a missing style option answers the window
   background, and on Tk 9 the palette pass rewrites the `foreground` of every
   widget. Colours come from `colors.py` and are re-applied on
   `<<ThemeChanged>>` (`keep_foreground`, `LinkLabel`, the Positions list).
7. **Tk 8.6 under Xvfb**: a root destroyed after the pointer was warped out of
   it makes a later `focus -force` crash the interpreter; warp it back first.
8. **Layout is measured with real fonts.** The `.venv` Tk 9 (no Xft) draws
   non-Latin scripts with arbitrary bitmap fonts; run the layout tests on a Tk
   with Xft as well (a distribution Python, as for the showcase tool).

---

## 7. When in doubt

- **Read this file first**, then `~/.claude/CLAUDE.md` (global rules).
- For architectural decisions, prefer batched edits over scattered ones
  — touch a file once per PR ideally.
- Use Agent-based audits at checkpoints (layer purity, i18n parity,
  import cycles, test coverage). The history shows these caught bugs
  that human review missed.
- Bias toward **fixing the root cause** rather than `# noqa` on the
  symptom. The ruff rules this codebase ignores are listed in
  `pyproject.toml` `[tool.ruff.lint] ignore`, each with its reason.
- When you find a new pitfall during work, add it to section 6 of this
  file in the same PR.

---

## 8. Tooling reference

| Tool | Purpose | Command |
|---|---|---|
| `ruff check` | Lint | `ruff check pyautoclick tests` |
| `ruff format` | Format | `ruff format pyautoclick tests` |
| `mypy` | Type check | `mypy pyautoclick` |
| `pytest` | Tests | `DISPLAY= python3 -m pytest tests/ -q` |
| `pytest --cov` | Coverage, with the 80 % gate | `DISPLAY= python3 -m pytest tests/ --cov --cov-report=term-missing` |
| `python -m build` | Build wheel + sdist | `python -m build` |
| `python -m py_compile` | Syntax check | `find pyautoclick -name '*.py' -exec python3 -m py_compile {} +` |

CI runs the tests on every push to `main` and every pull request
(Linux/Win/macOS × Python 3.11/3.12/3.13/3.14), and `ruff` and `mypy` once, on
Linux with Python 3.12. It runs neither `python -m build` nor the `py_compile`
check: the build only runs in the release workflow (`publish.yml`, on a tag or
started by hand). A green local run does not guarantee a green CI run
because of OS differences — but a red local run guarantees a red CI run.
