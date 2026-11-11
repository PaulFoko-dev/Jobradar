"""DOCX d'un CV rendu dans la mise en page extraite d'un PDF (``pdf_layout``), avec python-docx.

Même structure que le PDF : un tableau à une ligne dont chaque cellule est une colonne (fond coloré conservé),
polices, corps, couleurs, gras, titres avec bandeau ou filet, puces, lignes de dates. Les décorations purement
graphiques (frise, icônes) sont rendues par des équivalents Word simples : le PDF reste la référence visuelle,
le DOCX un document fidèle et modifiable.
"""

from __future__ import annotations

import uuid
from io import BytesIO
from pathlib import Path

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING
from docx.opc.packuri import PackURI
from docx.opc.part import Part
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor
from docx.text.paragraph import Paragraph
from lxml import etree

from .common import (
    CV_SECTION_TYPES,
    SectionView,
    colon,
    compact_text,
    format_period_styled,
    identity_lines,
    language_of,
    section_title,
    section_views,
)

_ICON_TEXT = {"email": "✉", "phone": "✆", "city": "⌂", "mobility": "⌂", "link": "🔗", "other": "•"}


def _rgb(color: str | None) -> RGBColor:
    value = (color or "#000000").lstrip("#")
    return RGBColor(int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16))


def _shade(element, color: str) -> None:
    properties = element.get_or_add_pPr() if hasattr(element, "get_or_add_pPr") else element
    shading = OxmlElement("w:shd")
    shading.set(qn("w:val"), "clear")
    shading.set(qn("w:fill"), color.lstrip("#"))
    properties.append(shading)


def _border(paragraph: Paragraph, side: str, color: str, size_pt: float, space: float = 1.0) -> None:
    ppr = paragraph._p.get_or_add_pPr()
    borders = ppr.find(qn("w:pBdr"))
    if borders is None:
        borders = OxmlElement("w:pBdr")
        ppr.append(borders)
    border = OxmlElement(f"w:{side}")
    border.set(qn("w:val"), "single")
    border.set(qn("w:sz"), str(max(2, int(size_pt * 8))))
    border.set(qn("w:space"), str(int(space)))
    border.set(qn("w:color"), color.lstrip("#"))
    borders.append(border)


class _Writer:
    def __init__(self, layout: dict, composition: dict, identity: dict, *, scale: float = 1.0) -> None:
        self.layout = layout
        self.composition = composition
        self.identity = identity
        self.language = language_of(composition)
        self.scale = scale
        self.body = layout.get("body") or {"font": "Arial", "size": 10, "color": "#000000"}

    def run(self, paragraph: Paragraph, text: str, style: dict | None) -> None:
        style = style or self.body
        run = paragraph.add_run(text)
        run.font.name = str(style.get("font") or self.body.get("font") or "Arial")
        run._element.rPr.rFonts.set(qn("w:eastAsia"), run.font.name)
        run.font.size = Pt(round(float(style.get("size") or 9) * self.scale, 1))
        run.font.bold = bool(style.get("bold"))
        run.font.italic = bool(style.get("italic"))
        run.font.color.rgb = _rgb(style.get("color"))

    def paragraph(self, cell, text: str, style: dict | None, *, before: float = 0, after: float = 0,
                  indent: float = 0, bullet: dict | None = None) -> Paragraph:
        paragraph = cell.add_paragraph()
        fmt = paragraph.paragraph_format
        fmt.space_before = Pt(before)
        fmt.space_after = Pt(after)
        # Interligne en points (« au moins ») : un multiple Word s'appliquerait à la hauteur naturelle de la police
        # et compterait l'espacement deux fois.
        size = float((style or self.body).get("size") or 9) * self.scale
        fmt.line_spacing = Pt(round(size * float(self.layout.get("line_height") or 1.2), 1))
        fmt.line_spacing_rule = WD_LINE_SPACING.AT_LEAST
        if bullet:
            glyph = bullet.get("glyph") or "•"
            indent_pt = float(bullet.get("indent") or 11)
            fmt.left_indent = Pt(indent + indent_pt)
            fmt.first_line_indent = Pt(-indent_pt)
            marker = paragraph.add_run(glyph + "\t")
            marker.font.color.rgb = _rgb(bullet.get("color") or (style or self.body).get("color"))
            marker.font.size = Pt(round(float((style or self.body).get("size") or 9) * self.scale, 1))
            tabs = OxmlElement("w:tabs")
            tab = OxmlElement("w:tab")
            tab.set(qn("w:val"), "left")
            tab.set(qn("w:pos"), str(int((indent + indent_pt) * 20)))
            tabs.append(tab)
            paragraph._p.get_or_add_pPr().append(tabs)
        elif indent:
            fmt.left_indent = Pt(indent)
        if text:
            self.run(paragraph, text, style)
        return paragraph

    def heading(self, cell, section: dict | None, title: str) -> None:
        style = (section or {}).get("heading") or self.layout.get("heading") or {**self.body, "bold": True}
        if section is None and self.layout.get("heading", {}).get("uppercase"):
            title = title.upper()
        paragraph = self.paragraph(cell, title, style, before=float(self.layout.get("gap_before_heading") or 12),
                                   after=float(self.layout.get("gap_after_heading") or 6),
                                   indent=float((section or {}).get("heading_indent") or 0))
        decoration = (section or {}).get("decoration") or {}
        if decoration.get("band"):
            _shade(paragraph._p, decoration["band"]["color"])
        if decoration.get("rule"):
            _border(paragraph, "bottom", decoration["rule"]["color"], decoration["rule"]["thickness"],
                    max(1.0, decoration["rule"].get("gap", 2)))

    def bullets(self, cell, items: list[str], bullet: dict | None, indent: float, text_style: dict | None = None) -> None:
        style = text_style or (bullet or {}).get("text") or self.body
        marker = {"glyph": (bullet or {}).get("glyph") or "•", "color": (bullet or {}).get("color"),
                  "indent": (bullet or {}).get("indent") or 11}
        gap = float(self.layout.get("bullet_gap") or 0)
        for position, text in enumerate(items):
            self.paragraph(cell, text, style, before=gap if position else 0, indent=indent, bullet=marker)

    def entries(self, cell, view: SectionView, section: dict | None) -> None:
        style = (section or {}).get("entry_style") or self.layout.get("entry_styles", {}).get(view.type) or {}
        title_style = style.get("title") or {**self.body, "bold": True}
        meta_style = style.get("meta_date") or style.get("meta") or {**self.body, "color": "#555555"}
        org_style = style.get("meta_org") or meta_style
        date_style = self.layout.get("dates", {}).get("inline" if style.get("inline_period") else "meta")
        bullet = (section or {}).get("bullet") or self.layout.get("bullet")
        indent = float((section or {}).get("indent") or 0)
        gap = float((section or {}).get("entry_gap") or self.layout.get("gap_after_heading") or 6)
        for position, entry in enumerate(view.entries):
            period = format_period_styled(entry.start, entry.end, self.language, date_style) \
                if entry.start or entry.end else entry.period
            if style.get("inline_period"):
                text = entry.title
                if entry.subtitle:
                    text += f"{style.get('org_separator', ' — ')}{entry.subtitle}"
                if period:
                    text += f"{style.get('period_separator', ' | ')}{period}"
                self.paragraph(cell, text, title_style, before=gap if position else 0, indent=indent)
            else:
                self.paragraph(cell, entry.title, title_style, before=gap if position else 0, indent=indent)
                if period or entry.subtitle:
                    paragraph = self.paragraph(cell, "", None, indent=indent)
                    separator = style.get("meta_separator", " · ") if period and entry.subtitle else ""
                    pieces = [(entry.subtitle, org_style), (separator, meta_style), (period, meta_style)] \
                        if style.get("meta_order") == "org_first" else \
                        [(period, meta_style), (separator, meta_style), (entry.subtitle, org_style)]
                    for text, piece_style in pieces:
                        if text:
                            self.run(paragraph, text, piece_style)
            for detail in entry.details:
                self.paragraph(cell, detail, (section or {}).get("content_style"), indent=indent)
            self.bullets(cell, entry.bullets, bullet, indent)
            if entry.tech:
                self.bullets(cell, entry.tech, bullet, indent, {**((bullet or {}).get("text") or self.body), "bold": True})

    def skills(self, cell, view: SectionView, section: dict | None) -> None:
        sub = (section or {}).get("sub_heading")
        bullet = (section or {}).get("bullet") or self.layout.get("bullet")
        as_bullets = bool((section or {}).get("skills_as_bullets", bullet is not None)) if section else bullet is not None
        content_style = (section or {}).get("content_style") or self.body
        indent = float((section or {}).get("indent") or 0)
        gap = float(self.layout.get("gap_after_heading") or 6)
        for position, (label, skills) in enumerate(view.groups):
            if label and sub:
                paragraph = self.paragraph(cell, label.upper() if (section or {}).get("sub_uppercase") else label, sub,
                                           before=gap if position else 0, after=gap / 2, indent=indent)
                decoration = (section or {}).get("sub_decoration") or {}
                if decoration.get("rule"):
                    _border(paragraph, "bottom", decoration["rule"]["color"], decoration["rule"]["thickness"])
                if as_bullets:
                    self.bullets(cell, skills, bullet, indent, content_style if not (bullet or {}).get("text") else None)
                else:
                    self.paragraph(cell, " · ".join(skills), content_style, indent=indent)
            elif as_bullets:
                self.bullets(cell, [f"{label}{colon(self.language)}{', '.join(skills)}" if label else ", ".join(skills)],
                             bullet, indent)
            else:
                paragraph = self.paragraph(cell, "", None, before=gap if position else 0, indent=indent)
                if label:
                    self.run(paragraph, f"{label}{colon(self.language)}", {**content_style, "bold": True})
                self.run(paragraph, ", ".join(skills) if label else " · ".join(skills), content_style)

    def languages(self, cell, view: SectionView, section: dict | None) -> None:
        bullet = (section or {}).get("bullet")
        runs = (section or {}).get("item_runs") or []
        indent = float((section or {}).get("indent") or 0)
        if bullet or (section or {}).get("item_style") == "bullets":
            self.bullets(cell, [f"{name}{colon(self.language)}{level}" if level else name for name, level in view.items],
                         bullet or self.layout.get("bullet"), indent)
            return
        for name, level in view.items:
            paragraph = self.paragraph(cell, "", None, indent=indent)
            if len(runs) >= 2:
                self.run(paragraph, name, runs[0])
                if level:
                    self.run(paragraph, ((section or {}).get("item_separator") or " — ") + level, runs[1])
            else:
                self.run(paragraph, f"{name}{colon(self.language)}{level}" if level else name,
                         runs[0] if runs else (section or {}).get("content_style"))

    def static(self, cell, section: dict) -> None:
        style = section.get("content_style") or self.body
        indent = float(section.get("indent") or 0)
        for item in section.get("static") or []:
            if item.get("bullet") and section.get("bullet"):
                self.bullets(cell, [item["text"]], section["bullet"], indent)
            else:
                self.paragraph(cell, item["text"], style, indent=indent)

    def identity_block(self, cell) -> None:
        spec = self.layout.get("name")
        name, _, _ = identity_lines(self.identity, self.language)
        if spec and name:
            lines = spec.get("lines") or [spec]
            words = name.split()
            texts = [" ".join(words[:-1]), words[-1]] if len(lines) >= 2 and len(words) >= 2 else [name]
            for text, line in zip(texts, lines, strict=False):
                self.paragraph(cell, text, line)
        headline = compact_text(self.composition.get("headline"))
        if headline and self.layout.get("headline"):
            self.paragraph(cell, headline, self.layout["headline"], before=float(self.layout["headline"].get("gap") or 6))
        if not self.layout.get("contacts"):
            _, contacts, links = identity_lines(self.identity, self.language)
            if contacts or links:
                self.paragraph(cell, " · ".join([*contacts, *links]), self.body, before=4)
        target = self.composition.get("target")
        if self.layout.get("target") and isinstance(target, dict):
            text = " — ".join(p for p in (compact_text(target.get("contract")), compact_text(target.get("company"))) if p)
            if text:
                self.paragraph(cell, text, self.layout["target"], before=float(self.layout["target"].get("gap") or 3))

    def summary(self, cell) -> None:
        summary = compact_text(self.composition.get("summary"))
        spec = self.layout.get("summary")
        if not summary:
            return
        paragraph = self.paragraph(cell, summary, spec or self.body, before=float((spec or {}).get("gap") or 8))
        decoration = (spec or {}).get("decoration") or {}
        if decoration.get("band"):
            _shade(paragraph._p, decoration["band"]["color"])
        if decoration.get("left_bar"):
            _border(paragraph, "left", decoration["left_bar"]["color"], decoration["left_bar"]["width"],
                    decoration["left_bar"].get("gap", 4))

    def contacts(self, cell, *, with_heading: bool) -> None:
        spec = self.layout.get("contacts")
        if not spec:
            return
        _, _, links = identity_lines(self.identity, self.language)
        city = compact_text(self.identity.get("city"))
        postal = compact_text(self.identity.get("postal_code"))
        values = {"email": compact_text(self.identity.get("email")), "phone": compact_text(self.identity.get("phone")),
                  "city": f"{city} ({postal})" if city and postal else city, "link": links[0] if links else "",
                  "mobility": compact_text(self.identity.get("mobility"))}
        lines: list[tuple[str, str]] = []
        used: set[str] = set()
        for item in spec.get("lines") or []:
            kind = item.get("kind")
            if kind in values and kind not in used and values[kind]:
                lines.append((kind, values[kind]))
                used.add(kind)
            elif kind == "other" and with_heading and item.get("text"):
                lines.append(("other", item["text"]))
        for kind in ("email", "phone", "city", "mobility", "link"):
            if kind not in used and values[kind]:
                lines.append((kind, values[kind]))
        if with_heading and spec.get("section") is not None:
            section = self.layout["sections"][spec["section"]]
            self.heading(cell, section, section["title"])
        style = spec.get("style") or self.body
        icon = spec.get("icon")
        for kind, text in lines:
            paragraph = self.paragraph(cell, "", None, before=2)
            if icon:
                self.run(paragraph, _ICON_TEXT.get(kind, "•") + "  ", {**style, "color": icon.get("color")})
            self.run(paragraph, text, style)
            if spec.get("zone") and not with_heading:
                _shade(paragraph._p, spec["zone"]["color"])

    def build(self) -> bytes:
        layout = self.layout
        document = Document()
        section = document.sections[0]
        page = layout["page"]
        section.page_width = Pt(float(page["width"]))
        section.page_height = Pt(float(page["height"]))
        frame = layout.get("frame") or {"x0": 0, "top": 0, "x1": float(page["width"]), "bottom": float(page["height"])}
        section.left_margin = Pt(max(0.0, float(frame["x0"])))
        section.right_margin = Pt(max(0.0, float(page["width"]) - float(frame["x1"])))
        section.top_margin = Pt(max(0.0, float(frame["top"])))
        section.bottom_margin = Pt(max(0.0, float(page["height"]) - float(frame["bottom"])))
        normal = document.styles["Normal"]
        normal.font.name = str(self.body.get("font") or "Arial")
        normal.font.size = Pt(float(self.body.get("size") or 10))
        if page.get("background") and page["background"].upper() != "#FFFFFF":
            background = OxmlElement("w:background")
            background.set(qn("w:color"), page["background"].lstrip("#"))
            document.element.insert(0, background)
            settings = document.settings.element
            display = OxmlElement("w:displayBackgroundShape")
            settings.append(display)

        columns = sorted(layout["columns"], key=lambda c: c["x0"])
        table = document.add_table(rows=1, cols=len(columns))
        table.alignment = WD_TABLE_ALIGNMENT.LEFT
        table.autofit = False
        left_edge, right_edge = float(frame["x0"]), float(frame["x1"])
        widths: list[float] = []
        views = {view.type: view for view in section_views(self.composition)}
        sections = layout.get("sections") or []
        placed: set[str] = set()
        contacts = layout.get("contacts") or {}
        summary = layout.get("summary") or {}
        main_index = next((c["index"] for c in columns if any(sections[i]["type"] == "experience"
                                                             for i in c["sections"])), columns[0]["index"])
        for position, spec in enumerate(columns):
            cell = table.rows[0].cells[position]
            zone = spec.get("zone")
            x0 = float(zone["x0"]) if zone else (left_edge if position == 0 else float(columns[position - 1].get("zone", {}).get("x1") or spec["x0"]))
            x1 = float(zone["x1"]) if zone else (float(columns[position + 1]["zone"]["x0"]) if position + 1 < len(columns)
                                                 and columns[position + 1].get("zone") else right_edge)
            cell.width = Pt(max(40.0, x1 - x0))
            widths.append(max(40.0, x1 - x0))
            fill = spec.get("fill") or (layout.get("frame") or {}).get("color") or "#FFFFFF"
            if fill.upper() != "#FFFFFF" or (page.get("background") or "#FFFFFF").upper() != "#FFFFFF":
                _shade(cell._tc.get_or_add_tcPr(), fill)
            margins = OxmlElement("w:tcMar")
            for side, value in (("left", float(spec["text_x0"]) - x0), ("right", max(4.0, x1 - float(spec["text_x1"]))),
                                ("top", float(spec["top"]) - float(frame["top"]))):
                node = OxmlElement(f"w:{side}")
                node.set(qn("w:w"), str(int(max(0.0, value) * 20)))
                node.set(qn("w:type"), "dxa")
                margins.append(node)
            cell._tc.get_or_add_tcPr().append(margins)
            cell.paragraphs[0]._p.getparent().remove(cell.paragraphs[0]._p)
            index = spec["index"]
            if contacts.get("column") == index and contacts.get("section") is None \
                    and float(contacts.get("top") or 0) <= float(spec["top"]) + 1:
                self.contacts(cell, with_heading=False)
            if (layout.get("name") or {}).get("column") == index:
                self.identity_block(cell)
                if not summary.get("at_top"):
                    self.summary(cell)
            if summary.get("at_top") and summary.get("column") == index:
                self.summary(cell)
            for section_index in spec["sections"]:
                entry = sections[section_index]
                kind = entry["type"]
                if kind == "contact":
                    self.contacts(cell, with_heading=True)
                    continue
                if kind == "skill_group_extra":
                    continue
                view = views.get(kind)
                if kind in CV_SECTION_TYPES:
                    if view is None:
                        continue
                    placed.add(kind)
                    title = entry["title"]
                    if entry.get("grouped_headings"):
                        title = compact_text(view.title) or section_title(kind, self.language)
                        title = title.upper() if entry["title"].isupper() else title
                    self.heading(cell, entry, title)
                    self.section_body(cell, view, entry)
                elif entry.get("static"):
                    self.heading(cell, entry, entry["title"])
                    self.static(cell, entry)
            if index == main_index:
                for kind, view in views.items():
                    if kind in placed or any(s["type"] == kind for s in sections):
                        continue
                    family = {"certification": "education", "project": "experience"}.get(kind, kind)
                    model = next((s for s in sections if s["type"] == family), None)
                    like = model or next((sections[i] for i in spec["sections"]
                                          if sections[i]["type"] in CV_SECTION_TYPES), None)
                    title = section_title(kind, self.language)
                    if like is not None and like["title"].isupper():
                        title = title.upper()
                    self.heading(cell, {key: like[key] for key in ("heading", "decoration", "heading_indent")}
                                 if like else None, title)
                    self.section_body(cell, view, model)
            if contacts.get("column") == index and contacts.get("section") is None \
                    and float(contacts.get("top") or 0) > float(spec["top"]) + 1:
                self.contacts(cell, with_heading=False)
        for cell in table.rows[0].cells:
            if not cell.paragraphs:
                cell.add_paragraph()
        for column, width in zip(table.columns, widths, strict=False):
            column.width = Pt(width)
        properties = table._tbl.tblPr
        table_width = properties.find(qn("w:tblW"))
        if table_width is None:
            table_width = OxmlElement("w:tblW")
            properties.append(table_width)
        table_width.set(qn("w:type"), "dxa")
        table_width.set(qn("w:w"), str(int(sum(widths) * 20)))
        indent = OxmlElement("w:tblInd")
        indent.set(qn("w:w"), "0")
        indent.set(qn("w:type"), "dxa")
        properties.append(indent)
        for paragraph in document.paragraphs:
            if not paragraph.text:
                paragraph.alignment = WD_ALIGN_PARAGRAPH.LEFT
        stream = BytesIO()
        document.save(stream)
        return stream.getvalue()

    def section_body(self, cell, view: SectionView, section: dict | None) -> None:
        if view.type == "skills":
            self.skills(cell, view, section)
        elif view.type == "language":
            self.languages(cell, view, section)
        else:
            self.entries(cell, view, section)


_FONT_DIR = Path(__file__).resolve().parent.parent / "static" / "fonts" / "cv"
_FONT_FILES = {"roboto": "Roboto", "open-sans": "Open Sans", "lato": "Lato", "montserrat": "Montserrat",
               "poppins": "Poppins"}
_RT_FONT = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/font"
_CT_FONT = "application/vnd.openxmlformats-officedocument.obfuscatedFont"


def _obfuscate(font: bytes, key: str) -> bytes:
    """Police obscurcie au format Office (ECMA-376, 17.8.1) : les 32 premiers octets sont combinés (XOR) avec
    la clé tirée du GUID, lue à l'envers."""
    digits = key.strip("{}").replace("-", "")
    secret = [int(digits[30 - 2 * i:32 - 2 * i], 16) for i in range(16)]
    head = bytes(byte ^ secret[i % 16] for i, byte in enumerate(font[:32]))
    return head + font[32:]


def _embed_fonts(document, families: list[str]) -> None:
    """Intègre au DOCX les polices libres du modèle (normal et gras) : Word et LibreOffice l'affichent alors avec
    la bonne police même si elle n'est pas installée sur la machine."""
    font_table = next((part for part in document.part.package.iter_parts()
                       if str(part.partname) == "/word/fontTable.xml"), None)
    if font_table is None:
        return
    element = font_table.element if hasattr(font_table, "element") else etree.fromstring(font_table.blob)
    embedded = False
    for family in families:
        slug = next((key for key, name in _FONT_FILES.items() if name.casefold() == str(family).casefold()), None)
        if slug is None:
            continue
        node = next((f for f in element.findall(qn("w:font")) if f.get(qn("w:name")) == family), None)
        if node is None:
            node = OxmlElement("w:font")
            node.set(qn("w:name"), family)
            element.append(node)
        family_node = OxmlElement("w:family")
        family_node.set(qn("w:val"), "swiss")
        node.append(family_node)
        for weight, tag in (("400", "w:embedRegular"), ("700", "w:embedBold")):
            path = _FONT_DIR / f"{slug}-{weight}.ttf"
            if not path.is_file():
                continue
            key = "{" + str(uuid.uuid4()).upper() + "}"
            partname = PackURI(f"/word/fonts/{slug}-{weight}.odttf")
            part = Part(partname, _CT_FONT, _obfuscate(path.read_bytes(), key), document.part.package)
            relation = font_table.relate_to(part, _RT_FONT)
            embed = OxmlElement(tag)
            embed.set(qn("r:id"), relation)
            embed.set(qn("w:fontKey"), key)
            node.append(embed)
            embedded = True
    if not hasattr(font_table, "element"):
        font_table._blob = etree.tostring(element, xml_declaration=True, encoding="UTF-8", standalone=True)
    if embedded:
        settings = document.settings.element
        if settings.find(qn("w:embedTrueTypeFonts")) is None:
            settings.insert(0, OxmlElement("w:embedTrueTypeFonts"))


def cv_layout_docx(layout: dict, composition: dict, identity: dict, *, title: str, author: str,
                   scale: float = 1.0) -> bytes:
    data = _Writer(layout, composition, identity, scale=scale).build()
    document = Document(BytesIO(data))
    document.core_properties.title = title
    document.core_properties.author = author
    document.core_properties.last_modified_by = author
    _embed_fonts(document, list(layout.get("fonts") or []))
    stream = BytesIO()
    document.save(stream)
    return stream.getvalue()
