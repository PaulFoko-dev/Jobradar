"""Mesure du remplissage d'une page de CV et choix des facteurs d'ajustement (corps, espacements, contenu).

Le rendu d'un même modèle avec des contenus différents laisse tantôt un grand vide, tantôt déborde. Plutôt
que d'imposer une taille fixe, on mesure sur le PDF produit la hauteur réellement occupée par chaque colonne
et on ajuste : les espacements de chaque colonne séparément, légèrement le corps des caractères (commun à
toute la page), et en dernier recours le contenu lui-même (dernières puces, dernières compétences), jusqu'à
remplir la page sans la dépasser.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from io import BytesIO

# Bornes d'ajustement : le visuel du modèle doit rester reconnaissable.
MIN_SCALE, MAX_SCALE = 0.90, 1.10
MIN_SPACE, MAX_SPACE = 0.70, 1.75
TARGET_FILL = 0.965  # part de la hauteur disponible à occuper par chaque colonne
MAX_ROUNDS = 5


@dataclass(frozen=True)
class Fit:
    scale: float = 1.0  # facteur sur les corps de caractères
    spaces: dict[int, float] = field(default_factory=dict)  # facteur d'espacement par colonne

    def space(self, index: int) -> float:
        return self.spaces.get(index, 1.0)

    def describe(self) -> str:
        spaces = ", ".join(f"col{index} ×{value:.2f}" for index, value in sorted(self.spaces.items()))
        return f"corps ×{self.scale:.2f} ; espacements {spaces or '×1.00'}"


def measure_fill(pdf: bytes, columns: list[dict], top: float, bottom: float) -> dict[int, float]:
    """Part de la hauteur [top, bottom] occupée par chaque colonne (texte le plus bas de la dernière page)."""
    import pdfplumber

    fills: dict[int, float] = {}
    with pdfplumber.open(BytesIO(pdf)) as document:
        page = document.pages[-1]
        words = page.extract_words(keep_blank_chars=False)
        for column in columns:
            inside = [w for w in words if column["x0"] - 2 <= float(w["x0"]) <= column["x1"] + 2]
            if not inside:
                continue
            lowest = max(float(w["bottom"]) for w in inside)
            start = min(min(float(w["top"]) for w in inside), top)
            fills[int(column["index"])] = (lowest - start) / max(1.0, bottom - start)
    return fills


def overflows(fills: dict[int, float], pages: int) -> bool:
    """Débordement : une page de plus, ou un texte rogné sous le bas de la colonne (remplissage > 1)."""
    return pages > 1 or any(value > 1.0 for value in fills.values())


def next_fit(current: Fit, fills: dict[int, float], pages: int) -> Fit | None:
    """Prochain ajustement ; ``None`` quand le rendu est satisfaisant ou que les bornes sont atteintes."""
    if overflows(fills, pages):
        # Les colonnes qui débordent sont resserrées (toutes si la page suivante ne dit pas laquelle), puis le
        # corps est réduit ; au-delà des bornes, c'est au contenu d'être allégé (``lighter``).
        targets = [index for index, value in fills.items() if value > 1.0] if pages == 1 else list(fills) or [0]
        spaces = dict(current.spaces)
        tightened = False
        for index in targets:
            value = max(MIN_SPACE, round(current.space(index) * 0.8, 3))
            if value < current.space(index) - 1e-6:
                spaces[index] = value
                tightened = True
        if tightened:
            return Fit(current.scale, spaces)
        if current.scale > MIN_SCALE + 1e-6:
            return Fit(max(MIN_SCALE, round(current.scale - 0.04, 3)), spaces)
        return None
    if not fills:
        return None
    fullest = max(fills.values())
    spaces = dict(current.spaces)
    changed = False
    for index, fill in fills.items():
        if fill >= TARGET_FILL - 0.03:
            continue
        ratio = TARGET_FILL / max(fill, 0.2)
        value = min(MAX_SPACE, round(current.space(index) * (1 + (ratio - 1) * 1.5), 3))
        if abs(value - current.space(index)) >= 0.02:
            spaces[index] = value
            changed = True
    scale = current.scale
    if fullest < TARGET_FILL - 0.03:
        # Le corps ne grandit qu'avec l'accord de la colonne la plus remplie, pour ne pas la faire déborder.
        ratio = TARGET_FILL / max(fullest, 0.2)
        scale = min(MAX_SCALE, round(current.scale * (1 + (ratio - 1) * 0.3), 3))
        changed = changed or abs(scale - current.scale) >= 0.01
    return Fit(scale, spaces) if changed else None


def lighter(composition: dict) -> tuple[dict, str] | None:
    """Composition allégée d'un élément (dernière puce de l'entrée la plus fournie, sinon dernière compétence du
    groupe le plus fourni) ; ``None`` s'il n'y a plus rien à retirer sans vider une entrée."""
    lighter_copy = deepcopy(composition)
    sections = lighter_copy.get("sections") or []
    best: tuple[int, dict] | None = None
    for section in reversed(sections):
        if section.get("type") not in {"experience", "project", "education", "certification"}:
            continue
        for item in reversed(section.get("items") or []):
            bullets = item.get("bullets") or []
            if len(bullets) >= 2 and (best is None or len(bullets) > best[0]):
                best = (len(bullets), item)
    if best is not None:
        removed = best[1]["bullets"].pop()
        return lighter_copy, str(removed.get("text") or "")
    group_best: tuple[int, dict] | None = None
    for section in sections:
        if section.get("type") != "skills":
            continue
        for group in section.get("groups") or []:
            skills = group.get("skills") or []
            if len(skills) >= 3 and (group_best is None or len(skills) > group_best[0]):
                group_best = (len(skills), group)
    if group_best is not None:
        removed = group_best[1]["skills"].pop()
        return lighter_copy, str(removed.get("text") or "")
    return None
