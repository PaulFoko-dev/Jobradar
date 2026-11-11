"""Analyse d'un PDF de référence : mise en page complète (``pdf_layout``) et, à défaut, police et palette."""
from __future__ import annotations

import shutil
import tempfile
from collections import Counter
from pathlib import Path

from pypdf import PdfReader
from pypdf.generic import ContentStream

from . import pdf_layout
from .models import PdfTemplateMap, RenderError


def _hex(components: list[float]) -> str:
    values = [max(0, min(255, round(float(value) * 255))) for value in components[:3]]
    return "#" + "".join(f"{value:02X}" for value in values)


def _brightness(color: str) -> float:
    rgb = [int(color[index:index + 2], 16) for index in (1, 3, 5)]
    return (0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]) / 255


def _clean_font(value: object) -> str:
    name = str(value or "").lstrip("/")
    if "+" in name:  # préfixe de sous-ensemble PDF, ex. ABCDEF+Montserrat-Bold
        name = name.split("+", 1)[1]
    for suffix in ("-BoldItalic", "-Bold", "-Italic", "-Regular", "MT"):
        name = name.replace(suffix, "")
    return name.replace("-", " ").strip() or "Arial"


def _as_pdf(path: Path) -> Path:
    """Un modèle DOCX est d'abord converti en PDF (LibreOffice s'il est installé, sinon le convertisseur interne)
    dans un dossier temporaire, pour en extraire la mise en page comme pour un PDF."""
    if path.suffix.casefold() != ".docx":
        return path
    from docx import Document

    from .renderer import docx_bytes_to_pdf

    directory = Path(tempfile.mkdtemp(prefix="jobradar-modele-"))
    target = directory / (path.stem + ".pdf")
    try:
        document = Document(str(path))
        target.write_bytes(docx_bytes_to_pdf(document, path.read_bytes()))
    except BaseException:
        shutil.rmtree(directory, ignore_errors=True)
        raise
    return target


def analyze_pdf_template(path: Path) -> PdfTemplateMap:
    """Extrait la mise en page (``pdf_layout``), la police et la palette d'un modèle PDF (ou DOCX, converti) ;
    aucune donnée n'est envoyée à un service externe."""
    source = Path(path)
    converted: Path | None = None
    try:
        path = _as_pdf(source)
        converted = path if path != source else None
        reader = PdfReader(path)
        if not reader.pages:
            raise RenderError("Le modèle PDF ne contient aucune page.")
        page = reader.pages[0]
        fonts: Counter[str] = Counter()
        resources = page.get("/Resources") or {}
        for item in (resources.get("/Font") or {}).values():
            font = item.get_object()
            fonts[_clean_font(font.get("/BaseFont"))] += 1
        colors: Counter[str] = Counter()
        for operands, operator in ContentStream(page.get_contents(), reader).operations:
            if operator in {b"rg", b"RG"} and len(operands) >= 3:
                try:
                    colors[_hex([float(value) for value in operands])] += 1
                except (TypeError, ValueError):
                    continue
        dark = [color for color, _ in colors.most_common() if _brightness(color) < 0.72]
        text = next((color for color in dark if _brightness(color) < 0.3), "#1A1A1A")
        accent = next((color for color in dark if color != text), text)
        layout = None
        issues: list[str] = []
        try:
            layout = pdf_layout.analyze(Path(path))
        except Exception:  # mise en page non reconnue : repli sur l'approximation de style
            layout = None
        if layout is None:
            issues.append("Mise en page du PDF non reconnue : reproduction approchée (police et couleurs seulement).")
        if not fonts:
            issues.append("Police non identifiable : remplacement par Arial.")
        if not colors:
            issues.append("Palette non identifiable : couleurs sobres de repli.")
        return PdfTemplateMap(source, fonts.most_common(1)[0][0] if fonts else "Arial", text,
                              "#56606A", accent, accent if accent != text else "#B8BEC4", issues, layout)
    except RenderError:
        raise
    except Exception as exc:
        raise RenderError("Le style du modèle PDF n'a pas pu être analysé.") from exc
    finally:
        if converted is not None:  # conversion en clair d'un CV personnel : jamais laissée dans /tmp
            shutil.rmtree(converted.parent, ignore_errors=True)
