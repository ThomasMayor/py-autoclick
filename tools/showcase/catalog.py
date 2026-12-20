"""What the showcase contains: app settings, scenes and their bilingual texts.

Pure data, no Tk and no X11, so both the generator and the scene runner read it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Final

THEMES: Final = ("light", "dark")
MAIN_LANGUAGES: Final = ("fr", "en")

SCREEN_SIZE: Final = (1920, 1080)
WINDOW_ORIGIN: Final = (60, 60)

# Every position lies on the click target window, right of the app window.
POSITIONS: Final = [[1184, 312], [1456, 312], [1728, 312], [1184, 648], [1456, 648], [1728, 648]]

# Auto clicks emitted before the "running" capture: eight rounds of six positions.
RUNNING_CLICKS: Final = 48

PROFILE: Final[dict[str, Any]] = {
    "config_version": 1,
    "hold_enabled": True,
    "trigger": "button8",
    "action": "left",
    "cps": 20,
    "hold_jitter_ms": 5,
    "auto_action": "left",
    "auto_interval_ms": 1000,
    "auto_press_ms": 50,
    "auto_jitter_ms": 0,
    "auto_click_limit": 0,
    "auto_use_positions": False,
    "auto_positions": POSITIONS,
    "hotkey_auto_toggle": "<ctrl>+<shift>+e",
    "hotkey_auto_momentary": "<f8>",
    "hotkey_panic": "<ctrl>+<shift>+x",
    "notify_enabled": True,
}

ADVANCED_AUTO: Final[dict[str, Any]] = {
    "auto_interval_ms": 250,
    "auto_press_ms": 40,
    "auto_jitter_ms": 15,
    "auto_click_limit": 200,
    "auto_use_positions": True,
}


@dataclass(frozen=True)
class Text:
    """One text in the two languages of the portfolio."""

    fr: str
    en: str

    def as_dict(self) -> dict[str, str]:
        return {"fr": self.fr, "en": self.en}


@dataclass(frozen=True)
class Scene:
    """One application state. ``key`` is stable: it names files and manifest ids."""

    key: str
    order: int
    tab: str
    title: Text
    description: Text
    alt: Text
    overrides: dict[str, Any] = field(default_factory=dict)
    recommended: bool = False
    needs_window_manager: bool = False
    limitations: tuple[Text, ...] = ()

    @property
    def filename(self) -> str:
        return f"{self.order:02d}-{self.key}.png"

    def settings(self, language: str, theme: str) -> dict[str, Any]:
        return {**PROFILE, **self.overrides, "language": language, "theme": theme}


SCENES: Final[tuple[Scene, ...]] = (
    Scene(
        key="hold-mode",
        order=1,
        tab="HoldTab",
        recommended=True,
        title=Text("Mode maintenu", "Hold mode"),
        description=Text(
            "L'application clique tant que le bouton déclencheur reste enfoncé : bouton, action, "
            "cadence (1 à 200 clics par seconde) et variation aléatoire sont réglables.",
            "The app clicks for as long as the trigger button is held: button, action, rate "
            "(1 to 200 clicks per second) and random variation are configurable.",
        ),
        alt=Text(
            "Onglet Mode maintenu : mode activé, déclencheur sur le bouton latéral arrière, clic "
            "gauche, 20 clics par seconde, variation de 5 ms.",
            "Hold mode tab: mode enabled, trigger set to the back side button, left click, "
            "20 clicks per second, 5 ms variation.",
        ),
    ),
    Scene(
        key="auto-mode",
        order=2,
        tab="AutoTab",
        title=Text("Mode automatique", "Auto mode"),
        description=Text(
            "La configuration la plus simple : un clic gauche par seconde, sans limite.",
            "The simplest setup: one left click per second, with no limit.",
        ),
        alt=Text(
            "Onglet Mode auto à l'arrêt : clic gauche, intervalle de 1000 ms, durée de 50 ms, "
            "sans variation ni limite.",
            "Auto mode tab, stopped: left click, 1000 ms interval, 50 ms click duration, no "
            "variation and no limit.",
        ),
    ),
    Scene(
        key="auto-mode-advanced",
        order=3,
        tab="AutoTab",
        overrides=ADVANCED_AUTO,
        title=Text("Mode automatique avancé", "Advanced auto mode"),
        description=Text(
            "Intervalle, durée du clic, variation aléatoire, arrêt après 200 clics et rotation "
            "entre les positions enregistrées.",
            "Interval, click duration, random variation, stop after 200 clicks and cycling "
            "through the saved positions.",
        ),
        alt=Text(
            "Onglet Mode auto à l'arrêt : intervalle de 250 ms, durée de 40 ms, variation de "
            "15 ms, limite de 200 clics, rotation entre les positions cochée.",
            "Auto mode tab, stopped: 250 ms interval, 40 ms click duration, 15 ms variation, "
            "200-click limit, cycling through positions ticked.",
        ),
    ),
    Scene(
        key="positions",
        order=4,
        tab="PositionsTab",
        overrides=ADVANCED_AUTO,
        recommended=True,
        title=Text("Positions enregistrées", "Saved positions"),
        description=Text(
            "Les points de l'écran que le mode automatique parcourt. « Ajouter (3s) » laisse "
            "trois secondes pour placer le curseur.",
            "The screen points auto mode cycles through. “Add (3s)” leaves three seconds to "
            "place the cursor.",
        ),
        alt=Text(
            "Onglet Positions : liste de six coordonnées formant une grille de trois colonnes sur "
            "deux lignes, avec les boutons Ajouter, Supprimer et Vider.",
            "Positions tab: list of six coordinates forming a grid of three columns by two rows, "
            "with Add, Remove and Clear buttons.",
        ),
    ),
    Scene(
        key="hotkeys",
        order=5,
        tab="HotkeysTab",
        recommended=True,
        title=Text("Raccourcis globaux et arrêt d'urgence", "Global shortcuts and emergency stop"),
        description=Text(
            "Trois raccourcis actifs même sans le focus : démarrer ou arrêter, cliquer tant que "
            "la touche est maintenue, et tout couper immédiatement.",
            "Three shortcuts that work without window focus: start or stop, click while the key "
            "is held, and stop everything at once.",
        ),
        alt=Text(
            "Onglet Raccourcis : Ctrl+Maj+E pour basculer le mode auto, F8 pour le maintenir, "
            "Ctrl+Maj+X pour l'arrêt d'urgence, chacun avec ses boutons Capturer et effacer.",
            "Shortcuts tab: Ctrl+Shift+E toggles auto mode, F8 holds it, Ctrl+Shift+X is the "
            "emergency stop, each with Capture and clear buttons.",
        ),
        limitations=(
            Text(
                "Sous Linux Wayland, les raccourcis globaux ne fonctionnent qu'en partie ; "
                "l'application affiche alors un avertissement, absent de cette session X11.",
                "On Linux Wayland, global shortcuts work only in part; the app then shows a "
                "warning, absent from this X11 session.",
            ),
        ),
    ),
    Scene(
        key="hotkey-capture",
        order=6,
        tab="HotkeysTab",
        overrides={"hotkey_auto_momentary": ""},
        needs_window_manager=True,
        recommended=True,
        title=Text("Capture d'un raccourci", "Recording a shortcut"),
        description=Text(
            "Un raccourci se définit en appuyant sur la combinaison voulue, sans syntaxe à "
            "connaître.",
            "A shortcut is set by pressing the combination you want, with no syntax to learn.",
        ),
        alt=Text(
            "Boîte de dialogue Capture du raccourci ouverte sur l'onglet Raccourcis, invitant à "
            "appuyer sur la combinaison souhaitée ou sur Échap pour annuler.",
            "Shortcut capture dialog open over the Shortcuts tab, asking the user to press the "
            "desired combination or Escape to cancel.",
        ),
        limitations=(
            Text(
                "Le cadre et la barre de titre de la boîte de dialogue viennent du gestionnaire "
                "de fenêtres (Mutter), pas de l'application.",
                "The dialog's frame and title bar come from the window manager (Mutter), not "
                "from the app.",
            ),
        ),
    ),
    Scene(
        key="settings",
        order=7,
        tab="SettingsTab",
        title=Text("Paramètres et choix de la langue", "Settings and language selection"),
        description=Text(
            "L'interface existe en 11 langues et change à chaud, sans redémarrage.",
            "The interface is available in 11 languages and switches live, without a restart.",
        ),
        alt=Text(
            "Onglet Paramètres : liste déroulante de la langue et notifications système activées.",
            "Settings tab: language drop-down list and system notifications turned on.",
        ),
    ),
    Scene(
        key="test",
        order=8,
        tab="TestTab",
        title=Text("Test de la souris", "Mouse test"),
        description=Text(
            "L'onglet Test affiche en direct le dernier événement souris, pour identifier les "
            "boutons latéraux.",
            "The Test tab shows the last mouse event live, to identify side buttons.",
        ),
        alt=Text(
            "Onglet Test : le bouton latéral button9 est enfoncé, avec la position du clic et la "
            "position courante du curseur.",
            "Test tab: side button button9 is pressed, with the click position and the current "
            "cursor position.",
        ),
        limitations=(
            Text(
                "L'appui provient d'une souris virtuelle (XTest) ; l'application l'a reçu comme "
                "un événement réel.",
                "The press comes from a virtual mouse (XTest); the app received it as a real "
                "event.",
            ),
        ),
    ),
    Scene(
        key="auto-running",
        order=9,
        tab="AutoTab",
        overrides=ADVANCED_AUTO,
        recommended=True,
        title=Text("Mode automatique en cours", "Auto mode running"),
        description=Text(
            "Le moteur clique réellement : la barre d'état indique l'activité, l'avancement vers "
            "la limite et le nombre total de clics.",
            "The engine is really clicking: the status bar shows the activity, the progress "
            "towards the limit and the total number of clicks.",
        ),
        alt=Text(
            f"Onglet Mode auto en marche : case cochée, barre d'état à {RUNNING_CLICKS} clics sur "
            "200.",
            f"Auto mode tab, running: box ticked, status bar at {RUNNING_CLICKS} of 200 clicks.",
        ),
    ),
    Scene(
        key="about",
        order=10,
        tab="AboutTab",
        title=Text("À propos", "About"),
        description=Text(
            "Version, licence GPL v3, lien vers le projet, auteur et environnement d'exécution.",
            "Version, GPL v3 license, project link, author and runtime environment.",
        ),
        alt=Text(
            "Onglet À propos : nom, description, version et licence de l'application, liens du "
            "projet et de l'auteur, courte biographie.",
            "About tab: name, description, version and license of the app, project and author "
            "links, short biography.",
        ),
    ),
)

_REVERSED_RTL: Final = Text(
    "Tk sous X11 ne gère pas le texte bidirectionnel : la disposition est bien en miroir, mais "
    "les mots s'affichent à l'envers. Non présentable à des lecteurs de cette langue ; "
    "l'application ne sélectionne jamais cette langue d'elle-même sous Linux.",
    "Tk on X11 has no bidirectional text support: the layout is correctly mirrored, but words "
    "render reversed. Not presentable to readers of this language; the app never selects it by "
    "itself on Linux.",
)


@dataclass(frozen=True)
class LanguageSample:
    """One extra language, shown on the scene that illustrates it best."""

    code: str
    scene_key: str
    name: Text
    point: Text
    limitations: tuple[Text, ...] = ()


LANGUAGE_SAMPLES: Final[tuple[LanguageSample, ...]] = (
    LanguageSample(
        "de",
        "hotkeys",
        Text("allemand", "German"),
        Text("libellés plus longs", "longer labels"),
    ),
    LanguageSample(
        "ja",
        "auto-mode-advanced",
        Text("japonais", "Japanese"),
        Text("caractères asiatiques", "East Asian characters"),
    ),
    LanguageSample(
        "ar",
        "auto-mode-advanced",
        Text("arabe", "Arabic"),
        Text("disposition de droite à gauche", "right-to-left layout"),
        (_REVERSED_RTL,),
    ),
    LanguageSample(
        "he",
        "hold-mode",
        Text("hébreu", "Hebrew"),
        Text("disposition de droite à gauche", "right-to-left layout"),
        (_REVERSED_RTL,),
    ),
)


def scene_by_key(key: str) -> Scene:
    return next(scene for scene in SCENES if scene.key == key)
