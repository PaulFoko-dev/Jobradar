"""Analyse de la mise en page d'un CV PDF (première page) pour la reproduire avec un autre contenu.

Rien n'est codé pour un modèle précis : les zones colorées, colonnes, rôles de texte (nom, accroche, résumé,
coordonnées, titres de rubrique, sous-titres, titres d'entrée, lignes de dates, puces), décorations (bandeau ou
filet sous les titres, puces rondes, frise chronologique, icônes) et espacements sont déduits de la géométrie et
des styles de caractères. Le résultat est un dictionnaire JSON (« layout ») consommé par ``layout_html``.
"""

from __future__ import annotations

import re
import statistics
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .common import CV_SECTION_TYPES, compact_text, detect_date_style, identify_section, is_relocation

_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_PHONE_RE = re.compile(r"(?:\+|\b0)\d[\d .()-]{7,}\d")
_URL_RE = re.compile(r"https?://|www\.|linkedin\.com|github\.com|\b[\w-]+\.(?:com|fr|io|dev|net|org)\b", re.I)
_POSTAL_RE = re.compile(r"\b\d{5}\b")
_YEAR_RE = re.compile(r"\b(?:19|20)\d{2}\b")
_DATE_ONLY_RE = re.compile(r"^\s*(?:19|20)\d{2}\s*(?:[–\-—]|à|to)?\s*(?:(?:19|20)\d{2})?\s*$", re.I)
_TARGET_RE = re.compile(r"\b(alternance|stage|internship|apprenticeship|cdi|cdd|freelance|emploi|job|poste)\b", re.I)
_BULLET_CHARS = "•●▪■◦‣-–—*·➢✓►▸"
_DECLARATION_RE = re.compile(r"\b(disponible|permis b?)\b", re.I)
_ENTRY_TYPES = {"experience", "project", "education", "certification"}


# --- Lecture brute -------------------------------------------------------------------------------------


def _hex(color: object) -> str:
    try:
        values = list(color) if isinstance(color, tuple | list) else [float(color)]  # type: ignore[arg-type]
        if len(values) == 1:
            values = values * 3
        if len(values) == 4:  # CMJN
            c, m, y, k = (float(v) for v in values)
            values = [(1 - c) * (1 - k), (1 - m) * (1 - k), (1 - y) * (1 - k)]
        return "#" + "".join(f"{max(0, min(255, round(float(v) * 255))):02X}" for v in values[:3])
    except (TypeError, ValueError):
        return "#000000"


def _font_family(name: str) -> tuple[str, bool, bool]:
    base = name.split("+", 1)[1] if "+" in name else name
    lowered = base.casefold()
    bold = any(token in lowered for token in ("bold", "black", "heavy", "semibold", "extrabold"))
    italic = "italic" in lowered or "oblique" in lowered
    family = re.split(r"[-,]", base, maxsplit=1)[0]
    family = re.sub(r"(?i)(bold|italic|regular|light|medium|black|semibold|oblique|MT|PS)+$", "", family).strip()
    family = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", family)
    return family or "Arial", bold, italic


def _is_symbol(text: str) -> bool:
    stripped = text.strip()
    if not stripped or len(stripped) > 2:
        return False
    return all(0xE000 <= ord(ch) <= 0xF8FF or ord(ch) >= 0x1F000 or unicodedata.category(ch) == "Cs"
               or (ord(ch) >= 0x2190 and unicodedata.category(ch) in {"So", "Sm"}) for ch in stripped)


@dataclass
class _Style:
    font: str
    size: float
    bold: bool
    italic: bool
    color: str

    def key(self) -> tuple:
        return (self.font, round(self.size, 1), self.bold, self.color)

    def to_json(self) -> dict:
        return {"font": self.font, "size": round(self.size, 1), "bold": self.bold, "italic": self.italic,
                "color": self.color}


@dataclass
class _Word:
    text: str
    x0: float
    x1: float
    top: float
    bottom: float
    style: _Style
    icon: bool = False


@dataclass
class _Line:
    words: list[_Word]
    column: int = 0
    wrapped: list[_Line] = field(default_factory=list)  # lignes suivantes du même paragraphe

    @property
    def x0(self) -> float:
        return min(w.x0 for w in self.words)

    @property
    def x1(self) -> float:
        return max(w.x1 for w in self.words)

    @property
    def top(self) -> float:
        return min(w.top for w in self.words)

    @property
    def bottom(self) -> float:
        return max(w.bottom for w in self.words)

    @property
    def last_bottom(self) -> float:
        return self.wrapped[-1].bottom if self.wrapped else self.bottom

    @property
    def text(self) -> str:
        return compact_text(" ".join(w.text for w in self.words if not w.icon))

    @property
    def full_text(self) -> str:
        return compact_text(" ".join([self.text, *(line.text for line in self.wrapped)]))

    @property
    def style(self) -> _Style:
        counts: Counter[tuple] = Counter()
        styles: dict[tuple, _Style] = {}
        for w in self.words:
            if w.icon:
                continue
            counts[w.style.key()] += len(w.text)
            styles[w.style.key()] = w.style
        if not counts:
            return self.words[0].style
        return styles[counts.most_common(1)[0][0]]

    @property
    def size(self) -> float:
        return self.style.size

    @property
    def bold(self) -> bool:
        plain = [w for w in self.words if not w.icon]
        return all(w.style.bold for w in plain) if plain else False

    def runs(self) -> list[tuple[str, _Style]]:
        runs: list[tuple[str, _Style]] = []
        for w in self.words:
            if w.icon:
                continue
            if runs and runs[-1][1].key() == w.style.key():
                runs[-1] = (runs[-1][0] + " " + w.text, runs[-1][1])
            else:
                runs.append((w.text, w.style))
        return runs

    @property
    def icon(self) -> _Word | None:
        return next((w for w in self.words if w.icon), None)

    def paragraph_key(self) -> tuple:
        """Clé de continuité d'un paragraphe : police, corps et couleur du texte courant (gras ignoré)."""
        plain = [w for w in self.words if not w.icon and not w.style.bold] or [w for w in self.words if not w.icon]
        style = plain[0].style if plain else self.style
        return (style.font, round(style.size, 1), style.color)

    @property
    def words_count(self) -> int:
        return len(self.full_text.split())


@dataclass
class _Shapes:
    page_w: float
    page_h: float
    fills: list[dict] = field(default_factory=list)   # rectangles pleins
    rules: list[dict] = field(default_factory=list)   # filets horizontaux fins
    bars: list[dict] = field(default_factory=list)    # traits verticaux fins
    dots: list[dict] = field(default_factory=list)    # petits disques pleins
    links: list[dict] = field(default_factory=list)   # zones cliquables (annotations URI)


def _read(path: Path) -> tuple[_Shapes, list[_Word]]:
    import pdfplumber

    with pdfplumber.open(str(path)) as pdf:
        if not pdf.pages:
            raise ValueError("PDF sans page")
        page = pdf.pages[0]
        shapes = _Shapes(float(page.width), float(page.height))
        seen: set[tuple] = set()
        for rect in list(page.rects) + list(page.curves):
            if not rect.get("fill"):
                continue
            signature = (round(rect["x0"], 1), round(rect["x1"], 1), round(rect["top"], 1), round(rect["bottom"], 1),
                         _hex(rect.get("non_stroking_color")))
            if signature in seen:
                continue
            seen.add(signature)
            width, height = rect["x1"] - rect["x0"], rect["bottom"] - rect["top"]
            entry = {"x0": rect["x0"], "x1": rect["x1"], "top": rect["top"], "bottom": rect["bottom"],
                     "color": _hex(rect.get("non_stroking_color"))}
            if rect in page.curves or (width <= 9 and height <= 9 and abs(width - height) < 1.5):
                if width <= 9 and height <= 9:
                    shapes.dots.append(entry)
                continue
            if height <= 2.5 and width >= 20:
                shapes.rules.append(entry)
            elif width <= 2.5 and height >= 12:
                shapes.bars.append(entry)
            elif width >= 20 and height >= 4:
                shapes.fills.append(entry)
        for line in page.lines:
            entry = {"x0": line["x0"], "x1": line["x1"], "top": line["top"], "bottom": line["bottom"],
                     "color": _hex(line.get("stroking_color")), "width": line.get("linewidth") or 0.75}
            if abs(line["x1"] - line["x0"]) >= 20 and abs(line["bottom"] - line["top"]) <= 2.5:
                entry["bottom"] = entry["top"] + max(0.5, float(entry["width"]))
                shapes.rules.append(entry)
            elif abs(line["bottom"] - line["top"]) >= 12 and abs(line["x1"] - line["x0"]) <= 2.5:
                shapes.bars.append(entry)
        shapes.links = [{"x0": float(a["x0"]), "x1": float(a["x1"]), "top": float(a["top"]),
                         "bottom": float(a["bottom"]), "uri": str(a.get("uri") or "")}
                        for a in (page.hyperlinks if hasattr(page, "hyperlinks") else []) if a.get("uri")]
        words: list[_Word] = []
        for raw in page.extract_words(extra_attrs=["fontname", "size", "non_stroking_color"], x_tolerance=1.5,
                                      y_tolerance=2, keep_blank_chars=False):
            text = raw["text"]
            if not text.strip():
                continue
            family, bold, italic = _font_family(raw["fontname"])
            style = _Style(family, float(raw["size"]), bold, italic, _hex(raw.get("non_stroking_color")))
            lowered = family.casefold()
            icon = _is_symbol(text) or any(token in lowered for token in ("awesome", "icon", "symbol", "emoji"))
            words.append(_Word(text, float(raw["x0"]), float(raw["x1"]), float(raw["top"]), float(raw["bottom"]),
                               style, icon))
    return shapes, words


# --- Colonnes et lignes --------------------------------------------------------------------------------


def _column_bounds(words: list[_Word], page_w: float) -> list[tuple[float, float]]:
    """Colonnes de texte : gouttières verticales qu'aucun mot ne traverse sur presque toute la hauteur."""
    plain = [w for w in words if not w.icon]
    if not plain:
        return [(0.0, page_w)]
    left, right = min(w.x0 for w in plain), max(w.x1 for w in plain)
    step = 2.0
    columns_count = int((right - left) / step) + 1
    rows = sorted({round(w.top / 4) for w in plain})
    row_span = max(1, len(rows))
    seen: dict[int, set[int]] = {}
    for w in plain:
        row = round(w.top / 4)
        for i in range(int((w.x0 - left) / step), min(columns_count, int((w.x1 - left) / step) + 1)):
            seen.setdefault(i, set()).add(row)
    coverage = [len(seen.get(i, ())) / row_span for i in range(columns_count)]
    gutters: list[tuple[float, float]] = []
    start = None
    for i, value in enumerate(coverage):
        if value < 0.08:
            start = i if start is None else start
        elif start is not None:
            if (i - start) * step >= 10 and start > 0:
                gutters.append((left + start * step, left + i * step))
            start = None
    bounds: list[tuple[float, float]] = []
    previous = left
    for g0, g1 in gutters:
        bounds.append((previous, g0))
        previous = g1
    bounds.append((previous, right))
    return bounds


def _real_columns(words: list[_Word], bounds: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Ne garde que les colonnes qui portent au moins un titre de rubrique : des dates alignées à droite ou une
    colonne d'icônes ne forment pas une colonne de CV ; elles sont fusionnées avec leur voisine de gauche."""
    if len(bounds) <= 1:
        return bounds
    lines = _lines(words, bounds)
    titled = {line.column for line in lines
              if line.text and len(line.text) <= 45 and identify_section(line.text) is not None}
    merged: list[tuple[float, float]] = []
    for index, (b0, b1) in enumerate(bounds):
        if index in titled or not merged:
            merged.append((b0, b1))
        else:
            merged[-1] = (merged[-1][0], b1)
    if 0 not in titled and len(merged) > 1:  # première colonne sans titre : rattachée à la suivante
        merged[1] = (merged[0][0], merged[1][1])
        merged.pop(0)
    return merged


def _lines(words: list[_Word], bounds: list[tuple[float, float]]) -> list[_Line]:
    def column_of(w: _Word) -> int:
        chosen = 0
        for index, (b0, _) in enumerate(bounds):
            if w.x0 >= b0 - 3:
                chosen = index
        return chosen

    grouped: dict[tuple[int, int], list[_Word]] = {}
    for w in sorted(words, key=lambda w: (w.top, w.x0)):
        column = column_of(w)
        key = None
        for existing in grouped:
            if existing[0] == column and abs(existing[1] - w.top) <= max(2.5, w.style.size * 0.35):
                key = existing
                break
        if key is None:
            key = (column, int(round(w.top)))
        grouped.setdefault(key, []).append(w)
    lines = [_Line(sorted(ws, key=lambda w: w.x0), column) for (column, _), ws in grouped.items()]
    lines.sort(key=lambda line: (line.column, line.top))
    return lines


def _merge_wrapped(lines: list[_Line], shapes: _Shapes) -> list[_Line]:
    """Rattache à un paragraphe ses lignes repliées : même colonne, même style, même retrait, pas de puce, un
    interligne normal, et une ligne précédente qui occupe presque toute la largeur disponible (sinon c'est un
    paragraphe court suivi d'un autre). La première ligne porte le paragraphe (``wrapped``)."""
    right_edge = {column: max(line.x1 for line in lines if line.column == column) for column in {ln.column for ln in lines}}
    merged: list[_Line] = []
    for line in lines:
        previous = merged[-1] if merged else None
        if previous is None or previous.column != line.column:
            merged.append(line)
            continue
        last = previous.wrapped[-1] if previous.wrapped else previous
        available = right_edge[line.column] - previous.x0
        filled = (last.x1 - previous.x0) / available if available > 0 else 1.0
        if line.icon is None and _bullet_of(shapes, line) is None and abs(line.x0 - previous.x0) < 1.5 \
                and line.paragraph_key() == previous.paragraph_key() \
                and 0 < line.top - last.bottom < previous.size * 0.9 \
                and filled >= 0.78 and not last.text.endswith((".", ":", ";")):
            previous.wrapped.append(line)
            continue
        merged.append(line)
    return merged


# --- Rôles ---------------------------------------------------------------------------------------------


def _contains(rect: dict, line: _Line, slack: float = 1.5) -> bool:
    return (rect["x0"] - slack <= line.x0 and line.x1 <= rect["x1"] + slack
            and rect["top"] - slack <= line.top and line.last_bottom <= rect["bottom"] + slack)


def _region_of(fills: list[dict], line: _Line) -> dict | None:
    candidates = [f for f in fills if _contains(f, line, 2.0)]
    return min(candidates, key=lambda f: (f["x1"] - f["x0"]) * (f["bottom"] - f["top"])) if candidates else None


def _median(values: list[float], default: float) -> float:
    return statistics.median(values) if values else default


def _decoration(shapes: _Shapes, line: _Line, *, zone: dict | None = None) -> dict:
    """Bandeau de fond, filet dessous ou trait à gauche d'un paragraphe (titre de rubrique, résumé encadré)."""
    decoration: dict[str, Any] = {}
    height = line.last_bottom - line.top
    for color in {f["color"] for f in shapes.fills if f is not zone}:
        # Un fond de paragraphe peut être dessiné en un rectangle ou en un fragment par ligne (LibreOffice).
        pieces = [f for f in shapes.fills if f is not zone and f["color"] == color and f["x0"] <= line.x0 + 3
                  and f["x1"] >= line.x1 - 3 and f["top"] <= line.last_bottom and f["bottom"] >= line.top
                  and (f["bottom"] - f["top"]) <= height + 2 * line.size + 4]
        if not pieces:
            continue
        top, bottom = min(f["top"] for f in pieces), max(f["bottom"] for f in pieces)
        if top <= line.top + 3 and bottom >= line.last_bottom - 3:
            decoration["band"] = {"color": color, "pad_x": round(max(0.0, line.x0 - max(f["x0"] for f in pieces)), 1),
                                  "pad_y": round(max(0.0, ((bottom - top) - height) / 2), 1),
                                  "width": round(max(f["x1"] for f in pieces) - min(f["x0"] for f in pieces), 1),
                                  "pad_right": round(max(0.0, min(f["x1"] for f in pieces) - line.x1), 1)}
            break
    for rule in shapes.rules:
        if line.last_bottom - 1 <= rule["top"] <= line.last_bottom + 8 and rule["x0"] <= line.x0 + 2 \
                and rule["x1"] > line.x0:
            decoration["rule"] = {"color": rule["color"], "thickness": round(max(0.5, rule["bottom"] - rule["top"]), 2),
                                  "gap": round(rule["top"] - line.last_bottom, 1),
                                  "width": round(rule["x1"] - rule["x0"], 1),
                                  "full": rule["x1"] - rule["x0"] > (line.x1 - line.x0) + 10}
            break
    for bar in shapes.bars:
        if line.x0 - 20 <= bar["x0"] <= line.x0 - 1 and bar["top"] <= line.top + 3 and bar["bottom"] >= line.last_bottom - 3:
            decoration["left_bar"] = {"color": bar["color"], "width": round(max(0.5, bar["x1"] - bar["x0"]), 2),
                                      "gap": round(line.x0 - bar["x1"], 1)}
            break
    return decoration


def _bullet_of(shapes: _Shapes, line: _Line) -> dict | None:
    center = (line.top + line.bottom) / 2
    for dot in shapes.dots:
        size = dot["x1"] - dot["x0"]
        if size <= 4.5 and line.x0 - 20 <= dot["x0"] < line.x0 - 1 and abs((dot["top"] + dot["bottom"]) / 2 - center) <= 4:
            return {"kind": "dot", "size": round(size, 1), "color": dot["color"], "indent": round(line.x0 - dot["x0"], 1)}
    first = line.words[0].text if line.words else ""
    if first and first[0] in _BULLET_CHARS and len(first) <= 2 and len(line.words) > 1 and not line.words[0].icon:
        return {"kind": "glyph", "glyph": first[0], "color": line.words[0].style.color,
                "indent": round(line.words[1].x0 - line.x0, 1), "size": round(line.words[0].style.size, 1)}
    if line.words and line.words[0].icon and len(line.words) > 1 and len(line.words[0].text.strip()) == 1 \
            and line.words[0].text.strip() in _BULLET_CHARS:
        return {"kind": "glyph", "glyph": line.words[0].text.strip(), "color": line.words[0].style.color,
                "indent": round(line.words[1].x0 - line.x0, 1), "size": round(line.words[0].style.size, 1)}
    return None


def _timeline(shapes: _Shapes, lines: list[_Line]) -> dict | None:
    """Frise : trait vertical fin à gauche du texte et disques plus gros alignés sur des lignes."""
    if not shapes.bars or not lines:
        return None
    big = [d for d in shapes.dots if 4.5 < (d["x1"] - d["x0"]) <= 9]
    left = min(line.x0 for line in lines)
    bars = [b for b in shapes.bars if left - 30 <= b["x0"] <= left - 2
            and any(b["top"] - 5 <= line.top <= b["bottom"] + 5 for line in lines)]
    if not bars:
        return None
    dots = [d for d in big if left - 30 <= d["x0"] <= left - 2]
    return {"line_color": bars[0]["color"], "line_width": round(max(0.5, bars[0]["x1"] - bars[0]["x0"]), 2),
            "offset": round(left - bars[0]["x0"], 1), "dot_color": dots[0]["color"] if dots else bars[0]["color"],
            "dot_size": round(dots[0]["x1"] - dots[0]["x0"], 1) if dots else 6.0,
            "dot_offset": round(left - dots[0]["x0"], 1) if dots else round(left - bars[0]["x0"] + 3, 1)}


_CONTACT_KINDS = {"email": _EMAIL_RE, "phone": _PHONE_RE, "link": _URL_RE}


def _contact_kind(text: str, icon: str | None) -> str:
    for kind, pattern in _CONTACT_KINDS.items():
        if pattern.search(text):
            return kind
    if is_relocation(text):
        return "mobility"  # « Mobile à Nantes, France » : remplacée par le lieu du poste, ou retirée
    if icon:
        code = ord(icon.strip()[0]) if icon.strip() else 0
        if code in {0xF041, 0xF3C5, 0xF015, 0xF124, 0x1F4CD, 0x2302, 0x1F3E0, 0x1F4CC} \
                and not _DECLARATION_RE.search(text):
            return "city"
    if _DECLARATION_RE.search(text) and len(text.split()) <= 10:
        return "declaration"  # « Permis B », « Disponible en mars » : déclaration du candidat, conservée telle quelle
    if len(text.split()) <= 6 and _POSTAL_RE.search(text):
        return "city"
    return "other"


def _paragraphs(shapes: _Shapes, lines: list[_Line]) -> list[dict]:
    """Texte conservé tel quel : un paragraphe par ligne « porteuse » (les lignes repliées sont déjà rattachées)."""
    return [{"text": line.full_text, "bullet": _bullet_of(shapes, line) is not None} for line in lines if line.full_text]


# --- Analyse -------------------------------------------------------------------------------------------


def analyze(path: Path) -> dict:
    shapes, words = _read(Path(path))
    if not words:
        raise ValueError("PDF sans texte")
    bounds = _real_columns(words, _column_bounds(words, shapes.page_w))
    raw_lines = _lines(words, bounds)
    page_area = shapes.page_w * shapes.page_h

    # Fond de page, cadre, zones : les grands rectangles pleins.
    def area(f: dict) -> float:
        return (f["x1"] - f["x0"]) * (f["bottom"] - f["top"])

    def inset(f: dict) -> bool:
        return f["x0"] > 2 or f["top"] > 2 or f["x1"] < shapes.page_w - 2 or f["bottom"] < shapes.page_h - 2

    regions = [f for f in shapes.fills if area(f) >= 0.015 * page_area]
    full = [f for f in regions if area(f) >= 0.9 * page_area and not inset(f)]
    background = full[-1]["color"] if full else "#FFFFFF"
    zones = [f for f in regions if f not in full]
    frame = next((f for f in zones if (f["x1"] - f["x0"]) >= 0.85 * shapes.page_w
                  and (f["bottom"] - f["top"]) >= 0.85 * shapes.page_h), None)
    edges = frame or {"x0": 0.0, "top": 0.0, "x1": shapes.page_w, "bottom": shapes.page_h}

    def touches_edge(f: dict) -> bool:
        return (f["x0"] <= edges["x0"] + 2 or f["x1"] >= edges["x1"] - 2 or f["top"] <= edges["top"] + 2
                or f["bottom"] >= edges["bottom"] - 2)

    # Une zone est un fond de colonne ou de bloc : haute, ou collée à un bord ; les autres rectangles pleins sont
    # des bandeaux ou des encadrés de paragraphe.
    zones = [f for f in zones if f is not frame and ((f["bottom"] - f["top"]) >= 0.2 * shapes.page_h or touches_edge(f))]

    # Style courant du corps (le plus fréquent en nombre de caractères).
    body_counts: Counter[tuple] = Counter()
    styles: dict[tuple, _Style] = {}
    for line in raw_lines:
        for w in line.words:
            if not w.icon:
                body_counts[w.style.key()] += len(w.text)
                styles[w.style.key()] = w.style
    body_style = styles[body_counts.most_common(1)[0][0]]

    # Interligne des paragraphes et paragraphes repliés.
    pitches = []
    for i in range(len(raw_lines) - 1):
        current, following = raw_lines[i], raw_lines[i + 1]
        delta = following.top - current.top
        if following.column == current.column and abs(following.x0 - current.x0) < 1.5 \
                and current.style.key() == following.style.key() and _bullet_of(shapes, following) is None \
                and following.icon is None and 0 < delta < current.size * 1.8:
            pitches.append(delta / current.size)
    line_height = round(_median(pitches, 1.35), 3)
    lines = _merge_wrapped(raw_lines, shapes)

    # Titres de rubrique reconnus, puis autres titres de même style.
    headings: dict[int, tuple[str, _Line]] = {}
    for index, line in enumerate(lines):
        text = line.text
        kind = identify_section(text) if text and len(text) <= 45 and not line.wrapped else None
        if kind is not None and len(text.split()) <= 6:
            headings[index] = (kind, line)
    if not headings:
        raise ValueError("aucune rubrique reconnue")
    heading_keys = {line.style.key() for _, line in headings.values()}
    for index, line in enumerate(lines):
        if index in headings or not line.text or line.wrapped:
            continue
        if line.style.key() in heading_keys and len(line.text.split()) <= 6 and not line.text.endswith(".") \
                and line.icon is None:
            headings[index] = ("other", line)

    # Identité : nom (plus grand texte court du tiers supérieur, sur une ou plusieurs lignes), accroche, cible.
    top_lines = [(i, line) for i, line in enumerate(lines) if line.top < shapes.page_h * 0.35 and i not in headings
                 and line.text and line.words_count <= 6 and not _EMAIL_RE.search(line.text)
                 and not _PHONE_RE.search(line.text) and line.icon is None]
    name_lines: list[_Line] = []
    if top_lines:
        name_index = max(top_lines, key=lambda item: (item[1].size, -item[1].top))[0]
        name_lines = [lines[name_index]]
        for i in range(name_index + 1, len(lines)):
            candidate = lines[i]
            if candidate.column == name_lines[-1].column and abs(candidate.size - name_lines[0].size) < 0.6 \
                    and candidate.words_count <= 3 \
                    and -0.5 * name_lines[0].size <= candidate.top - name_lines[-1].bottom < name_lines[0].size \
                    and i not in headings:
                name_lines.append(candidate)
            else:
                break
    name_line = name_lines[0] if name_lines else None
    headline_line = None
    target_line = None
    summary_lines: list[_Line] = []
    if name_line is not None:
        column = name_line.column
        first_heading_top = min((h.top for _, h in headings.values() if h.column == column and h.top > name_line.top),
                                default=shapes.page_h)
        following = sorted((line for line in lines if line.column == column and line.top > name_lines[-1].bottom - 1
                            and line.top < first_heading_top and line.text and line.icon is None
                            and all(line is not h for _, h in headings.values())
                            and not _EMAIL_RE.search(line.text) and not _PHONE_RE.search(line.text)),
                           key=lambda line: line.top)
        if following and following[0].words_count <= 14 and (following[0].bold or following[0].size > body_style.size
                                                              or following[0].style.key() != body_style.key()):
            headline_line = following[0]
            following = following[1:]
            # Accroche sur plusieurs lignes : lignes suivantes de même style, collées, sans mot-clé de cible.
            while following and following[0].style.key() == headline_line.style.key() \
                    and 0 <= following[0].top - (headline_line.wrapped[-1] if headline_line.wrapped else headline_line).bottom \
                    < headline_line.size * 0.9 and not _TARGET_RE.search(following[0].text):
                headline_line.wrapped.append(following.pop(0))
        if following and headline_line is not None and following[0].words_count <= 8 \
                and following[0].size <= headline_line.size and _TARGET_RE.search(following[0].text) \
                and following[0].words_count < 12:
            target_line = following[0]
            following = following[1:]
        summary_lines = [line for line in following if not line.bold and abs(line.size - body_style.size) < 1.2
                         and line.words_count >= 12]
    if not summary_lines:
        # Résumé dans une autre colonne : premier paragraphe long placé avant le premier titre de sa colonne.
        for index, line in enumerate(lines):
            if index in headings or line in name_lines or line is headline_line or line is target_line:
                continue
            first_heading_top = min((h.top for _, h in headings.values() if h.column == line.column),
                                    default=shapes.page_h)
            if line.top < first_heading_top and line.words_count >= 12 and not line.bold:
                summary_lines = [line]
                break
    summary_line = summary_lines[0] if summary_lines else None

    # Rubriques : chaque titre ouvre un bloc jusqu'au titre suivant de la même colonne.
    reserved = {id(line) for line in [*name_lines, *summary_lines]} | {id(headline_line), id(target_line)}
    ordered = sorted(headings.items(), key=lambda item: (item[1][1].column, item[1][1].top))
    sections: list[dict] = []
    used: set[int] = set()
    for position, (_index, (kind, line)) in enumerate(ordered):
        column = line.column
        next_top = next((h.top for _, (_, h) in ordered[position + 1:] if h.column == column), shapes.page_h)
        content = [candidate for i, candidate in enumerate(lines)
                   if candidate.column == column and line.bottom - 1 < candidate.top < next_top and i not in headings
                   and candidate.text and id(candidate) not in reserved]
        used.update(id(c) for c in content)
        sections.append({"type": kind, "title": line.text, "column": column, "line": line, "content": content,
                         "decoration": _decoration(shapes, line, zone=_region_of(zones, line))})
    column_left = {index: min(line.x0 for line in lines if line.column == index and _bullet_of(shapes, line) is None)
                   for index in {line.column for line in lines}}
    for section in sections:
        left = column_left[section["column"]]
        plain = [c.x0 for c in section["content"] if _bullet_of(shapes, c) is None]
        section["heading_indent"] = round(section["line"].x0 - left, 1)
        section["indent"] = round(min(plain) - left, 1) if plain else section["heading_indent"]

    # Coordonnées : rubrique « Contact » du modèle, sinon lignes libres avec icône, e-mail, téléphone ou lien.
    contact_section = next((s for s in sections if s["type"] == "contact"), None)
    contacts: list[dict] = []
    candidates = contact_section["content"] if contact_section else [
        line for i, line in enumerate(lines)
        if i not in headings and id(line) not in used and id(line) not in reserved and line.text]
    for line in candidates:
        icon = line.icon
        kind = _contact_kind(line.text, icon.text if icon else None)
        if contact_section is None and kind == "other" and icon is None:
            continue
        contacts.append({"kind": kind, "text": line.text, "line": line, "icon": icon,
                         "region": _region_of(zones, line)})
    contact_region = next((c["region"] for c in contacts if c["region"] is not None), None)

    # Groupes de compétences : sous-titres gras courts dans une rubrique de compétences, ou rubriques « other »
    # consécutives dont le contenu est fait de lignes courtes.
    for section in sections:
        if section["type"] != "skills":
            continue
        subs = [c for c in section["content"] if c.bold and c.words_count <= 6 and not c.text.endswith(".")
                and c.style.key() != section["line"].style.key() and _bullet_of(shapes, c) is None]
        if subs:
            section["sub_heading"] = subs[0].style.to_json()
            section["sub_uppercase"] = all(sub.text.isupper() for sub in subs)
            section["sub_decoration"] = _decoration(shapes, subs[0], zone=_region_of(zones, subs[0]))
    other = [s for s in sections if s["type"] == "other"]
    for section in other:
        short = [c for c in section["content"] if c.words_count <= 8]
        section["skill_like"] = bool(section["content"]) and len(short) >= max(2, int(0.7 * len(section["content"])))
    if not any(s["type"] == "skills" for s in sections):
        groups = [s for s in other if s["skill_like"]]
        if len(groups) >= 2:
            first = groups[0]
            first["type"] = "skills"
            first["sub_heading"] = first["line"].style.to_json()
            first["sub_uppercase"] = all(g["title"].isupper() for g in groups)
            first["sub_decoration"] = first["decoration"]
            first["grouped_headings"] = True
            for extra in groups[1:]:
                extra["type"] = "skill_group_extra"

    # Style des puces, des titres d'entrée, des lignes de dates ; frise ; style du contenu courant.
    def style_of(line: _Line) -> dict:
        return line.style.to_json()

    entry_styles: dict[str, dict] = {}
    date_samples: dict[str, list[str]] = {}
    bullet_starts: list[tuple[float, float]] = []
    for section in sections:
        kind = section["type"]
        bullets, entries, metas = [], [], []
        for content in section["content"]:
            bullet = _bullet_of(shapes, content)
            if bullet is not None:
                bullets.append((content, bullet))
            elif content.bold and content.style.key() != section["line"].style.key() \
                    and not _DATE_ONLY_RE.match(content.text):
                entries.append(content)
            elif _YEAR_RE.search(content.text) and content.words_count <= 12:
                metas.append(content)
        plain = [c for c in section["content"] if _bullet_of(shapes, c) is None and not c.bold]
        section["content_style"] = style_of(plain[0]) if plain else (style_of(bullets[0][0]) if bullets else None)
        if bullets:
            first_line, first_bullet = bullets[0]
            plain_run = next((st for _, st in first_line.runs() if not st.bold), None)
            style = {"text": plain_run.to_json() if plain_run else style_of(first_line), **first_bullet}
            left = min((c.x0 for c in section["content"] if _bullet_of(shapes, c) is None), default=None)
            style["offset"] = round(first_line.x0 - first_bullet["indent"] - left, 1) if left is not None else 0.0
            lead = next((runs for line, _ in bullets if (runs := line.runs()) and len(runs) > 1
                         and runs[0][1].bold and runs[0][0].rstrip().endswith(":")), None)
            style["lead_bold"] = lead is not None
            section["bullet"] = style
            for previous, line in zip(section["content"], section["content"][1:], strict=False):
                if _bullet_of(shapes, line) is not None and abs(line.size - previous.size) < 0.3:
                    bullet_starts.append((line.top - previous.last_bottom, line.size))
        if kind == "language":
            sample = next((c for c in section["content"] if c.words_count <= 8), None)
            if sample is not None:
                runs = sample.runs()
                section["item_runs"] = [{"text": text, **st.to_json()} for text, st in runs]
                if len(runs) >= 2:
                    separator = re.match(r"^\s*[^\w(]*\s*", runs[1][0]).group(0).strip()
                    section["item_separator"] = f" {separator} " if separator else " "
        if kind in _ENTRY_TYPES:
            inline = [e for e in entries if _YEAR_RE.search(e.full_text)]
            style = {"title": style_of(entries[0]) if entries else {**body_style.to_json(), "bold": True}}
            if metas:
                sample = metas[0]
                runs = sample.runs()
                style["meta"] = style_of(sample)
                style["meta_runs"] = [{"text": text, **st.to_json()} for text, st in runs]
                date_samples.setdefault("meta", []).extend(m.text for m in metas)
                date_index = next((i for i, (text, _) in enumerate(runs) if _YEAR_RE.search(text)), 0)
                org_index = next((i for i, (text, _) in enumerate(runs) if i != date_index and re.search(r"\w{3,}", text)
                                  and text.strip().casefold() not in {"à", "at", "chez"}), None)
                style["meta_order"] = "org_first" if org_index is not None and org_index < date_index else "period_first"
                style["meta_date"] = runs[date_index][1].to_json()
                style["meta_org"] = runs[org_index][1].to_json() if org_index is not None else style["meta"]
                text = sample.text
                org_text = runs[org_index][0].strip() if org_index is not None else ""
                date_text = runs[date_index][0].strip()
                lead = re.match(r"^[^\w]+", date_text)
                if lead:  # « · 2024–2027 » : la ponctuation de tête du segment daté est le séparateur
                    date_text = date_text[lead.end():].strip()
                trail = re.search(r"[^\w.)]+$", date_text)
                if trail:  # « Août 2025 · » : idem en fin de segment
                    date_text = date_text[:trail.start()].strip()
                joiner = re.match(r"^(à|at|chez|au|@)\s+", org_text, re.I)
                if joiner:  # « à SKLF Group » : le mot de liaison appartient au séparateur, pas à l'organisation
                    org_text = org_text[joiner.end():]
                between = ""
                if org_text and date_text in text and org_text in text:
                    if style["meta_order"] == "org_first":
                        between = text[text.find(org_text) + len(org_text):text.find(date_text)]
                    else:
                        between = text[text.find(date_text) + len(date_text):text.find(org_text)]
                between = between.strip()
                if between and not re.fullmatch(r"(à|at|chez|au|@)", between, re.I):
                    between = re.sub(r"\w+", "", between).strip()
                style["meta_separator"] = f" {between} " if between else " "
            elif inline:
                text = inline[0].full_text
                match = re.search(r"(\s*[|•·\-–—]\s*)((?:19|20)\d{2}(?:\s*[–\-—]\s*(?:(?:19|20)\d{2}|\w+))?)\s*$", text)
                style["inline_period"] = True
                style["period_separator"] = match.group(1) if match else " | "
                before = text[:match.start()] if match else text
                org = re.search(r"\s+([-–—|])\s+[^-–—|]+$", before)
                style["org_separator"] = f" {org.group(1)} " if org else " — "
                date_samples.setdefault("inline", []).extend(match.group(2) if match else e.text for e in inline)
            entry_styles[kind] = style
            section["entry_style"] = style
            section["timeline"] = _timeline(shapes, section["content"])
            gaps = [entries[i + 1].top - max([entries[i].last_bottom, *(c.last_bottom for c in section["content"]
                                                                         if entries[i].top < c.top < entries[i + 1].top)])
                    for i in range(len(entries) - 1)]
            section["entry_gap"] = _median(gaps, 0.0)
        if kind not in CV_SECTION_TYPES and kind not in {"contact", "skill_group_extra"}:
            section["static"] = _paragraphs(shapes, section["content"])

    gap_before = _median([s["line"].top - max((c.last_bottom for c in prev["content"]), default=prev["line"].bottom)
                          for prev, s in zip(sections, sections[1:], strict=False) if prev["column"] == s["column"]],
                         12.0)
    gap_after = _median([s["content"][0].top - s["line"].bottom for s in sections if s["content"]], 6.0)
    bullet_gap = max(0.0, _median([delta - (line_height - 1.0) * size for delta, size in bullet_starts], 0.0))
    summary_pitch = None
    if summary_line is not None and summary_line.wrapped:
        pitch = _median([b.top - a.top for a, b in zip([summary_line, *summary_line.wrapped], summary_line.wrapped,
                                                       strict=False)], summary_line.size * line_height)
        summary_pitch = round(pitch / summary_line.size, 3)

    # Colonnes : zone de fond, limites du texte.
    columns: list[dict] = []
    for index, (b0, b1) in enumerate(bounds):
        members = [line for line in lines if line.column == index]
        if not members:
            continue
        zone_counts: Counter[int] = Counter()
        for line in members:
            region = _region_of(zones, line)
            if region is not None:
                zone_counts[zones.index(region)] += 1
        zone = zones[zone_counts.most_common(1)[0][0]] if zone_counts else None
        text_left = min(line.x0 for line in members if _bullet_of(shapes, line) is None)
        columns.append({
            "index": index, "x0": round(b0, 1), "x1": round(b1, 1), "text_x0": round(text_left, 1),
            "text_x1": round(max(line.x1 for line in members), 1),
            "fill": zone["color"] if zone else None,
            "zone": {k: round(v, 1) for k, v in zone.items() if k != "color"} if zone else None,
            "top": round(min(line.top for line in members), 1),
            "sections": [i for i, s in enumerate(sections) if s["column"] == index],
        })

    # Style des hyperliens : mots couverts par une annotation URI (couleur, soulignement par filet fin).
    link_style = None
    known_links: dict[str, str] = {}
    for link in shapes.links:
        if link["uri"].startswith("mailto:"):
            continue
        inside = [w for w in words if not w.icon and link["x0"] - 1 <= w.x0 and w.x1 <= link["x1"] + 1
                  and link["top"] - 2 <= w.top and w.bottom <= link["bottom"] + 2]
        if not inside:
            continue
        # Texte cliquable du modèle -> adresse (ex. « MatrixRecon » -> dépôt GitLab), pour le retrouver au rendu.
        known_links.setdefault(compact_text(" ".join(w.text for w in inside)), link["uri"])
        if link_style is None:
            first = inside[0]
            underlined = any(r["x0"] <= first.x0 + 2 and r["x1"] >= inside[-1].x1 - 2
                             and first.top + 0.5 * first.style.size <= r["top"] <= first.bottom + 3
                             for r in shapes.rules)
            link_style = {**first.style.to_json(), "underline": underlined}

    def ref(line: _Line | None) -> dict | None:
        return None if line is None else {**line.style.to_json(), "column": line.column, "x0": round(line.x0, 1),
                                          "top": round(line.top, 1)}

    layout: dict[str, Any] = {
        "version": 1,
        "page": {"width": round(shapes.page_w, 2), "height": round(shapes.page_h, 2), "background": background},
        "frame": ({k: round(v, 1) for k, v in frame.items() if k != "color"} | {"color": frame["color"]}) if frame else None,
        "zones": [{k: (round(v, 1) if isinstance(v, float) else v) for k, v in z.items()} for z in zones],
        "columns": columns,
        "body": body_style.to_json(),
        "line_height": line_height,
        "summary_line_height": summary_pitch or line_height,
        "gap_before_heading": round(gap_before, 1),
        "gap_after_heading": round(gap_after, 1),
        "bullet_gap": round(bullet_gap, 1),
        "name": {**ref(name_line), "lines": [ref(line) for line in name_lines]} if name_line else None,
        "headline": {**ref(headline_line), "gap": round(headline_line.top - name_lines[-1].bottom, 1)}
        if headline_line and name_line else None,
        "target": {**ref(target_line), "gap": round(target_line.top - headline_line.bottom, 1), "text": target_line.text}
        if target_line and headline_line else None,
        "summary": {**ref(summary_line), "gap": round(summary_line.top - (headline_line or name_line).bottom, 1)
                    if summary_line.column == name_line.column else 0.0,
                    "x1": round(summary_line.x1, 1), "line_height": summary_pitch or line_height,
                    "decoration": _decoration(shapes, summary_line, zone=_region_of(zones, summary_line)),
                    "at_top": summary_line.column != name_line.column} if summary_line and name_line else None,
        "contacts": {
            "column": contacts[0]["line"].column,
            "zone": ({k: round(v, 1) for k, v in contact_region.items() if k != "color"} | {"color": contact_region["color"]})
            if contact_region and contact_region is not _region_of(zones, name_line) else None,
            "style": next((st.to_json() for _, st in contacts[0]["line"].runs()), contacts[0]["line"].style.to_json()),
            "icon": ({"color": contacts[0]["icon"].style.color, "size": round(contacts[0]["icon"].style.size, 1),
                      "gap": round(contacts[0]["line"].words[1].x0 - contacts[0]["icon"].x0, 1)}
                     if contacts[0]["icon"] and len(contacts[0]["line"].words) > 1 else None),
            "x0": round(min(c["line"].x0 for c in contacts), 1),
            "top": round(contacts[0]["line"].top, 1),
            "pitch": round(_median([contacts[i + 1]["line"].top - contacts[i]["line"].top
                                    for i in range(len(contacts) - 1)], body_style.size * 1.6), 1),
            "lines": [{"kind": c["kind"], "text": c["text"], "icon": c["icon"].text.strip() if c["icon"] else None}
                      for c in contacts],
            "section": sections.index(contact_section) if contact_section else None,
        } if contacts else None,
        "heading": {**ordered[0][1][1].style.to_json(),
                    "uppercase": all(s["title"].isupper() for s in sections if s["type"] in CV_SECTION_TYPES)},
        "sections": [],
        "entry_styles": entry_styles,
        "dates": {"meta": detect_date_style(date_samples.get("meta", [])),
                  "inline": detect_date_style(date_samples.get("inline", []))},
        "bullet": next((s["bullet"] for s in sections if s.get("bullet")), None),
        "link": link_style,
        "links": known_links,
        "fonts": sorted({style.font for style in styles.values()}),
    }
    for section in sections:
        entry = {
            "type": section["type"], "title": section["title"], "column": section["column"],
            "heading": section["line"].style.to_json(), "decoration": section["decoration"],
            "content_style": section.get("content_style"),
            "bullet": section.get("bullet"), "sub_heading": section.get("sub_heading"),
            "sub_uppercase": section.get("sub_uppercase", False), "sub_decoration": section.get("sub_decoration"),
            "grouped_headings": section.get("grouped_headings", False),
            "entry_style": section.get("entry_style"), "timeline": section.get("timeline"),
            "entry_gap": round(section.get("entry_gap") or 0.0, 1),
            "indent": section.get("indent", 0.0), "heading_indent": section.get("heading_indent", 0.0),
            "static": section.get("static"),
            "item_runs": section.get("item_runs"), "item_separator": section.get("item_separator"),
        }
        if section["type"] == "language":
            entry["item_style"] = "bullets" if section.get("bullet") else "lines"
        if section["type"] == "skills" and not section.get("grouped_headings"):
            entry["skills_as_bullets"] = bool(section.get("bullet"))
        layout["sections"].append(entry)
    return layout


def column_text(path: Path) -> str | None:
    """Texte de la première page lu colonne par colonne (gouttières détectées), de haut en bas dans chaque colonne,
    comme le fait un analyseur ATS qui reconnaît les colonnes ; ``None`` si la page n'a qu'une colonne."""
    try:
        shapes, words = _read(Path(path))
    except Exception:
        return None
    if not words:
        return None
    bounds = _real_columns(words, _column_bounds(words, shapes.page_w))
    if len(bounds) <= 1:
        return None
    lines = _lines(words, bounds)
    # En-tête d'abord (identité, coordonnées, résumé : ce qui précède le premier titre de chaque colonne), puis
    # chaque colonne de haut en bas.
    first_heading = {}
    for line in lines:
        text = line.text
        if text and len(text) <= 45 and identify_section(text) is not None and line.column not in first_heading:
            first_heading[line.column] = line.top
    header = [line for line in lines if line.text and line.top < first_heading.get(line.column, shapes.page_h)]
    rest = [line for line in lines if line.text and line.top >= first_heading.get(line.column, shapes.page_h)]
    return "\n".join(line.text for line in [*header, *rest])


def describe(layout: dict) -> str:
    """Résumé lisible pour les journaux et les tests."""
    columns = ", ".join(f"col{c['index']} {c['x0']:.0f}-{c['x1']:.0f}" + (f" fond {c['fill']}" if c["fill"] else "")
                        for c in layout["columns"])
    sections = ", ".join(f"{s['type']}@{s['column']}" for s in layout["sections"])
    return f"page {layout['page']['width']:.0f}x{layout['page']['height']:.0f} ; {columns} ; {sections}"
