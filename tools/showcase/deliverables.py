"""Contact sheets, manifest, README and archive built from the screenshots."""

from __future__ import annotations

import json
import platform
import re
import shutil
import subprocess
import time
import zipfile
from pathlib import Path
from typing import TYPE_CHECKING, Any

import catalog
from PIL import Image, ImageDraw, ImageFont

if TYPE_CHECKING:
    from generate import Shot

REPO = Path(__file__).resolve().parents[2]
TEMPLATE = Path(__file__).with_name("README.template.md")
SHEET_FONT = "DejaVu Sans"
GENERATED = ("README.md", "manifest.json", "fr", "en", "i18n", "contact-sheets")

THUMB_WIDTH = 620
SHEET_GAP = 24
CAPTION_HEIGHT = 34
SHEET_COLORS = {"light": ("#d9dce1", "#1a1a1a"), "dark": ("#3a3d42", "#f2f2f2")}

THEME_NAMES = {"light": catalog.Text("clair", "light"), "dark": catalog.Text("sombre", "dark")}
UI_LANGUAGES = {
    "fr": catalog.Text("français", "French"),
    "en": catalog.Text("anglais", "English"),
    **{sample.code: sample.name for sample in catalog.LANGUAGE_SAMPLES},
}


def write(staging: Path, shots: list[Shot], reports: dict[str, dict[str, Any]], label: str) -> None:
    """``label`` is the one that names the folder and the archive: see ``version_label``."""
    facts = next(iter(reports.values()))["facts"]
    manifest = build_manifest(shots, reports, facts, label)
    (staging / "manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    write_contact_sheets(staging, shots)
    (staging / "README.md").write_text(build_readme(manifest), encoding="utf-8")


def install(staging: Path, output: Path) -> None:
    """Replace the generated entries of ``output``; leave any other file alone."""
    output.mkdir(parents=True, exist_ok=True)
    for name in GENERATED:
        target = output / name
        if target.is_dir():
            shutil.rmtree(target)
        source = staging / name
        if source.is_dir():
            shutil.copytree(source, target)
        else:
            shutil.copyfile(source, target)


def archive(output: Path, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as bundle:
        for name in GENERATED:
            entry = output / name
            files = (
                sorted(p for p in entry.rglob("*") if p.is_file()) if entry.is_dir() else [entry]
            )
            for file in files:
                bundle.write(file, Path(path.stem) / file.relative_to(output))


# ---------------------------------------------------------------------------
# Manifest
# ---------------------------------------------------------------------------


def _git(*args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(REPO), *args], capture_output=True, text=True, check=True
    ).stdout.strip()


def _search(pattern: str, file: str) -> str:
    match = re.search(pattern, (REPO / file).read_text(encoding="utf-8"), re.MULTILINE)
    if not match:
        raise RuntimeError(f"{pattern!r} not found in {file}")
    return match.group(1)


def _app_version() -> str:
    return _search(r'^__version__ = "(.+)"', "pyautoclick/__init__.py")


def _release_tag() -> str:
    return f"v{_app_version()}"


def version_label() -> str:
    """``v1.2.3`` if the app's code is exactly that tag's, else ``v1.2.3-dev``.

    Work done after a release, before the next version bump, must not replace
    the screenshots of the released version.
    """
    tag = _release_tag()
    if not _git("tag", "--list", tag):
        return f"{tag}-dev"
    changed = _git("diff", "--name-only", tag, "--", "pyautoclick")
    changed += _git("status", "--porcelain", "--", "pyautoclick")
    return f"{tag}-dev" if changed else tag


def _version_tuple(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", version)[:2])


def build_manifest(
    shots: list[Shot], reports: dict[str, dict[str, Any]], facts: dict[str, str], label: str
) -> dict[str, Any]:
    """``version`` alone would present a ``-dev`` set as the release: the label says which it is."""
    minimum = _search(r'^requires-python = ">=([\d.]+)"', "pyproject.toml")
    unsupported = _version_tuple(facts["python"]) < _version_tuple(minimum)
    return {
        "schema_version": 1,
        "project": "py-autoclick",
        "version": _app_version(),
        "label": label,
        "exact_release": label == _release_tag(),
        "commit": _git("rev-parse", "HEAD"),
        "app_sources_modified": bool(_git("status", "--porcelain", "--", "pyautoclick")),
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "environment": {
            "os": platform.freedesktop_os_release()["PRETTY_NAME"],
            "display": "Xvfb {}x{}, {} dpi".format(*catalog.SCREEN_SIZE, facts["dpi"]),
            "python": facts["python"],
            "python_minimum_supported": minimum,
            "tk": facts["tk"],
            "font": facts["font"],
        },
        "captures": [
            _entry(
                i,
                shot,
                reports[shot.path],
                facts["python"] if unsupported else None,
                minimum,
            )
            for i, shot in enumerate(shots, 1)
        ],
    }


def _entry(
    index: int, shot: Shot, report: dict[str, Any], unsupported_python: str | None, minimum: str
) -> dict[str, Any]:
    scene, sample = shot.scene, shot.sample
    theme, language = THEME_NAMES[shot.theme], UI_LANGUAGES[shot.language]
    title, description = scene.title, scene.description
    limitations = list(scene.limitations)
    if sample:
        title = catalog.Text(
            f"{title.fr} ({sample.name.fr})",
            f"{title.en} ({sample.name.en})",
        )
        description = catalog.Text(
            f"Interface en {sample.name.fr} : {sample.point.fr}.",
            f"Interface in {sample.name.en}: {sample.point.en}.",
        )
        limitations += sample.limitations
    if scene.key == "about" and unsupported_python:
        limitations.append(
            catalog.Text(
                f"La ligne d'environnement affiche Python {unsupported_python}, l'interpréteur de "
                f"la capture ; la version minimale prise en charge est {minimum}.",
                f"The runtime line shows Python {unsupported_python}, the interpreter used for "
                f"the capture; the minimum supported version is {minimum}.",
            )
        )
    width, height = report["size"]
    return {
        "id": Path(shot.path).with_suffix("").as_posix().replace("/", "-"),
        "view": scene.key,
        "group": "i18n" if sample else "main",
        "order": index if sample else scene.order,
        "path": shot.path,
        "language": shot.language,
        "theme": shot.theme,
        "width": width,
        "height": height,
        "title": title.as_dict(),
        "description": description.as_dict(),
        "alt": {
            "fr": f"{scene.alt.fr} Interface en {language.fr}, thème {theme.fr}.",
            "en": f"{scene.alt.en} {language.en} interface, {theme.en} theme.",
        },
        "limitations": [text.as_dict() for text in limitations],
        "recommended": scene.recommended and sample is None,
    }


# ---------------------------------------------------------------------------
# Contact sheets
# ---------------------------------------------------------------------------


def write_contact_sheets(staging: Path, shots: list[Shot]) -> None:
    main = [shot for shot in shots if not shot.sample]
    for language in catalog.MAIN_LANGUAGES:
        for theme in catalog.THEMES:
            paths = [s.path for s in main if (s.language, s.theme) == (language, theme)]
            _sheet(staging, paths, f"{language}-{theme}.jpg", SHEET_COLORS[theme], columns=3)
    samples = [shot.path for shot in shots if shot.sample]
    colors = SHEET_COLORS["light"]
    _sheet(staging, samples, "internationalisation.jpg", colors, columns=len(catalog.THEMES))


def _sheet(
    staging: Path, paths: list[str], name: str, colors: tuple[str, str], *, columns: int
) -> None:
    background, ink = colors
    font_file = subprocess.run(
        ["fc-match", "-f", "%{file}", SHEET_FONT], capture_output=True, text=True, check=True
    ).stdout
    font = ImageFont.truetype(font_file, 16)
    thumbs = []
    for path in paths:
        with Image.open(staging / path) as image:
            height = round(image.height * THUMB_WIDTH / image.width)
            thumbs.append(image.resize((THUMB_WIDTH, height), Image.LANCZOS))
    cell = (THUMB_WIDTH + SHEET_GAP, max(t.height for t in thumbs) + CAPTION_HEIGHT + SHEET_GAP)
    rows = -(-len(thumbs) // columns)
    size = (columns * cell[0] + SHEET_GAP, rows * cell[1] + SHEET_GAP)
    sheet = Image.new("RGB", size, background)
    draw = ImageDraw.Draw(sheet)
    for i, (path, thumb) in enumerate(zip(paths, thumbs, strict=True)):
        x = SHEET_GAP + (i % columns) * cell[0]
        y = SHEET_GAP + (i // columns) * cell[1]
        draw.text((x, y + 4), path, fill=ink, font=font)
        sheet.paste(thumb, (x, y + CAPTION_HEIGHT))
    target = staging / "contact-sheets" / name
    target.parent.mkdir(exist_ok=True)
    sheet.save(target, quality=92, subsampling=0)


# ---------------------------------------------------------------------------
# README
# ---------------------------------------------------------------------------


def build_readme(manifest: dict[str, Any]) -> str:
    captures = manifest["captures"]
    main = [c for c in captures if c["group"] == "main" and c["path"].startswith("en/light/")]
    rows = [
        f"| {c['order']:02d} | `{c['view']}` | {c['title']['en']} | "
        f"{'yes' if c['recommended'] else ''} |"
        for c in main
    ]
    sizes = sorted({f"{c['width']}x{c['height']}" for c in captures})
    env = manifest["environment"]
    tag = f"v{manifest['version']}"
    values = {
        "VERSION": manifest["version"],
        "LABEL": manifest["label"],
        "RELEASE": (
            f"the application's code is exactly that of the tag `{tag}`"
            if manifest["exact_release"]
            else f"not a release: the application's code differs from the tag `{tag}`, "
            "or that tag does not exist"
        ),
        "COMMIT": manifest["commit"],
        "SOURCES": (
            "with uncommitted changes in the application sources"
            if manifest["app_sources_modified"]
            else "no uncommitted change in the application sources"
        ),
        "DATE": manifest["generated_at"],
        "OS": env["os"],
        "DISPLAY": env["display"],
        "PYTHON": env["python"],
        "PYTHON_MIN": env["python_minimum_supported"],
        "TK": env["tk"],
        "FONT": env["font"],
        "COUNT": str(len(captures)),
        "SIZES": ", ".join(sizes),
        "VIEWS": "\n".join(rows),
    }
    text = TEMPLATE.read_text(encoding="utf-8")
    for key, value in values.items():
        text = text.replace(f"@{key}@", value)
    return text
