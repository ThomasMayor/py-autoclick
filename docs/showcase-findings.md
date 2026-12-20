# Défauts constatés pendant la génération des captures

Constatés sur la version 0.5.1 le 20 décembre 2026, corrigés dans la 0.5.2 sauf
les deux derniers. Ce fichier n'est pas dans l'archive du portfolio.

## Corrigés dans la 0.5.2

| Importance | Défaut |
|---|---|
| **Haute** | Capturer un raccourci déjà actif le déclenchait : de vrais clics partaient |
| Basse | Liens de l'onglet À propos sans couleur |
| Basse | Capture : le modificateur affiché avait un temps de retard |
| Basse | Français : mots anglais dans l'interface (« Hotkeys », « Toggle »…) |
| Basse | Libellé le plus long collé à son champ |
| Basse | Miroir droite-gauche incomplet (onglets, champs, barre d'état) |
| Basse | Liste des langues : 10 lignes pour 11 langues |

## Non corrigés : limites de Tk et de sv-ttk

**Arabe et hébreu illisibles sous Linux** (moyenne). Tk sous X11 ne gère pas le
texte bidirectionnel : les mots s'affichent à l'envers et les lettres arabes ne
sont pas liées. Il faudrait réordonner et lier les lettres dans l'application,
donc ajouter une dépendance. Limite documentée dans le README.

**Pas de mise à l'échelle haute densité** (moyenne). À 192 dpi, l'interface garde
sa taille en pixels, sauf le texte d'état en bas à gauche, qui double. `sv-ttk`
fixe ses polices en pixels et dessine ses contrôles avec des images de taille
fixe : il faudrait changer de thème ou l'étendre. Reproduire : lancer
l'application dans `Xvfb … -dpi 192`.

## Environnement de développement

Le Python de la `.venv`, installé par `uv`, embarque un Tk sans Xft :
l'application y affiche des polices bitmap, avec des lettres accentuées fausses.
Ce n'est pas un défaut de l'application. Le Python d'Ubuntu n'a pas ce problème.
