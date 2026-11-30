"""Rendu HTML d'une composition de CV dans la mise en page extraite d'un PDF (``pdf_layout``).

Chaque zone colorée, colonne, style de texte, décoration et espacement vient du « layout » ; seul le texte
provient de la composition. Deux facteurs d'ajustement (``scale`` sur les corps, ``space`` sur les espacements)
permettent de remplir la page sans la dépasser (``page_fit``). Les polices libres les plus courantes des
générateurs de CV sont embarquées (``static/fonts/cv``) : rien n'est chargé depuis le réseau.
"""

from __future__ import annotations

import base64
import re
from functools import cache
from pathlib import Path

from .chromium import CONTENT_SECURITY_POLICY
from .common import (
    CV_SECTION_TYPES,
    SectionView,
    colon,
    compact_text,
    escaped,
    format_period_styled,
    identity_lines,
    is_relocation,
    language_of,
    normalize,
    section_title,
    section_views,
)
from .docx_html import font_stack

_FONT_DIR = Path(__file__).resolve().parent.parent / "static" / "fonts" / "cv"
_BUNDLED = {"roboto": "Roboto", "open-sans": "Open Sans", "lato": "Lato", "montserrat": "Montserrat",
            "poppins": "Poppins"}
_ICONS = {
    "email": "M3 5h18v14H3z M3 5l9 7 9-7",
    "phone": "M6.6 10.8a15.1 15.1 0 0 0 6.6 6.6l2.2-2.2c.3-.3.7-.4 1-.2 1.1.4 2.3.6 3.6.6.6 0 1 .4 1 1V20c0 .6-.4 1-1 1A17 17 0 0 1 3 4c0-.6.4-1 1-1h3.5c.6 0 1 .4 1 1 0 1.3.2 2.5.6 3.6.1.3 0 .7-.2 1z",
    "city": "M12 2a7 7 0 0 0-7 7c0 5.3 7 13 7 13s7-7.7 7-13a7 7 0 0 0-7-7zm0 9.5a2.5 2.5 0 1 1 0-5 2.5 2.5 0 0 1 0 5z",
    "link": "M10 13a5 5 0 0 0 7 0l3-3a5 5 0 0 0-7-7l-1 1 M14 11a5 5 0 0 0-7 0l-3 3a5 5 0 0 0 7 7l1-1",
    "other": "M12 3l9 8h-3v9h-5v-6H11v6H6v-9H3z",
}
_LEAD_RE = re.compile(r"^([^:]{3,60}?\s?:)\s+(.+)$")

def duplicated(section: dict, views: dict[str, SectionView]) -> bool:
    """Rubrique conservée du modèle (« Qualités professionnelles ») déjà présente comme groupe de compétences de la
    composition : on ne l'affiche pas deux fois, la version adaptée à l'offre l'emporte."""
    skills = views.get("skills")
    title = normalize(section.get("title"))
    return bool(skills and title and any(normalize(label) == title for label, _ in skills.groups))


def contact_lines(spec: dict, identity: dict, language: str, *, keep_other: bool) -> list[tuple[str, str, str | None]]:
    """Lignes de coordonnées dans l'ordre du modèle : (type, texte, icône du modèle).

    E-mail, téléphone, lieu et lien viennent de l'identité ; le lieu est celui de résidence avec son code postal
    (« Meaux (77100) »). La mobilité ne vient que de l'offre : quand une mention est demandée (offre hors zone), elle
    prend la place de la ligne de mobilité du modèle ; sinon cette ligne (« Mobile à Nantes, France ») est retirée, car
    elle désignerait un autre lieu que celui du poste. Les déclarations (« Permis B ») sont conservées telles quelles,
    les lignes sans équivalent (école…) dans une rubrique « Contact »."""
    _, _, links = identity_lines(identity, language)
    city = compact_text(identity.get("residence_city")) or compact_text(identity.get("city"))
    postal = compact_text(identity.get("postal_code"))
    values = {"email": compact_text(identity.get("email")), "phone": compact_text(identity.get("phone")),
              "city": f"{city} ({postal})" if city and postal else city, "link": links[0] if links else "",
              "mobility": compact_text(identity.get("mobility"))}
    lines: list[tuple[str, str, str | None]] = []
    used: set[str] = set()
    for item in spec.get("lines") or []:
        kind = item.get("kind")
        text = compact_text(item.get("text"))
        if kind in ("mobility", "city", "other") and is_relocation(text):
            kind = "mobility"  # modèles importés avant la détection de « Mobile à … »
        elif kind == "mobility":
            kind = "declaration"  # « Permis B », « Disponible… » classés en mobilité par les anciens imports
        if kind in used:
            continue
        if kind == "declaration":
            lines.append(("other", text, item.get("icon")))
        elif kind in values and values[kind]:
            lines.append((kind, values[kind], item.get("icon")))
            used.add(kind)
        elif kind == "other" and keep_other:
            lines.append(("other", compact_text(item.get("text")), item.get("icon")))
    for kind in ("email", "phone", "city", "mobility", "link"):
        if kind not in used and values[kind]:
            lines.append((kind, values[kind], None))
    return [line for line in lines if line[1]]

_ICON_CODES = {0xF0E0: "email", 0x2709: "email", 0x1F4E7: "email", 0xF098: "phone", 0xF095: "phone", 0x2706: "phone",
               0x260E: "phone", 0x1F4DE: "phone", 0xF041: "city", 0xF3C5: "city", 0x1F4CD: "city", 0xF015: "city",
               0x2302: "city", 0x1F3E0: "city", 0xF0C1: "link", 0xF08C: "link", 0x1F517: "link"}


@cache
def _font_face_css(family: str) -> str:
    slug = next((key for key, name in _BUNDLED.items() if name.casefold() == family.casefold()), None)
    if slug is None:
        return ""
    rules = []
    for weight in ("400", "700"):
        for subset in ("latin-ext", "latin"):
            path = _FONT_DIR / f"{slug}-{subset}-{weight}-normal.woff2"
            if not path.is_file():
                continue
            data = base64.b64encode(path.read_bytes()).decode("ascii")
            rules.append(f"@font-face{{font-family:'{family}';font-style:normal;font-weight:{weight};"
                         f"src:url(data:font/woff2;base64,{data}) format('woff2')}}")
    return "".join(rules)


def _icon(kind: str, color: str, size: float) -> str:
    path = _ICONS.get(kind, _ICONS["other"])
    return (f"<svg class='icon' viewBox='0 0 24 24' width='{size:.1f}pt' height='{size:.1f}pt' aria-hidden='true'>"
            f"<path d='{path}' fill='{color}' stroke='{color}' stroke-width='1.2' stroke-linejoin='round'/></svg>")


class _Renderer:
    def __init__(self, layout: dict, composition: dict, identity: dict, *, title: str, author: str,
                 scale: float = 1.0, space: float | dict[int, float] = 1.0) -> None:
        self.layout = layout
        self.composition = composition
        self.identity = identity
        self.language = language_of(composition)
        self.title = title
        self.author = author
        self.scale = scale
        self.spaces = space if isinstance(space, dict) else {}
        self.default_space = space if not isinstance(space, dict) else 1.0
        self.space = self.default_space
        self.body = layout.get("body") or {"font": "Arial", "size": 10, "color": "#000"}
        self.warnings: list[str] = []
        self.contact_height = 0.0

    @property
    def line_height(self) -> float:
        return 1 + (float(self.layout.get("line_height") or 1.35) - 1) * self.space

    def use_column(self, column: dict | None) -> None:
        """Facteur d'espacement propre à une colonne (chaque colonne remplit sa hauteur indépendamment)."""
        index = (column or {}).get("spec", {}).get("index") if column else None
        self.space = self.spaces.get(index, self.default_space) if index is not None else self.default_space

    # --- utilitaires ------------------------------------------------------------------------------

    def pt(self, value: object) -> float:
        """Espacement du modèle, ajusté par ``space``."""
        return float(value or 0) * self.space

    def css(self, style: dict | None, *, line_height: float | None = None) -> str:
        style = style or self.body
        rules = [f"font-family:{font_stack(style.get('font'))}",
                 f"font-size:{float(style.get('size') or 9) * self.scale:.2f}pt",
                 f"font-weight:{700 if style.get('bold') else 400}",
                 f"font-style:{'italic' if style.get('italic') else 'normal'}", f"color:{style.get('color') or '#000'}",
                 f"line-height:{line_height or self.line_height:.3f}"]
        return ";".join(rules)

    def size(self, style: dict | None) -> float:
        return float((style or self.body).get("size") or 9) * self.scale

    def decorated(self, decoration: dict | None, column: dict, *, inline: bool) -> str:
        if not decoration:
            return ""
        rules = []
        band = decoration.get("band")
        if band:
            rules.append(f"background:{band['color']};padding:{band['pad_y']:.1f}pt {band.get('pad_right', band['pad_x']):.1f}pt "
                         f"{band['pad_y']:.1f}pt {band['pad_x']:.1f}pt;margin-left:-{band['pad_x']:.1f}pt")
            if inline:
                rules.append("width:fit-content")  # bloc en flux (ordre de lecture conservé), largeur du texte
        rule = decoration.get("rule")
        if rule:
            rules.append(f"border-bottom:{rule['thickness']:.2f}pt solid {rule['color']};"
                         f"padding-bottom:{max(0.0, rule['gap']):.1f}pt")
            if inline and not rule.get("full"):
                rules.append("width:fit-content")
        bar = decoration.get("left_bar")
        if bar:
            rules.append(f"border-left:{bar['width']:.2f}pt solid {bar['color']};padding-left:{bar['gap']:.1f}pt;"
                         f"margin-left:-{bar['gap'] + bar['width']:.1f}pt")
        return ";".join(rules)

    # --- éléments ---------------------------------------------------------------------------------

    def heading(self, section: dict | None, title: str, column: dict, *, uppercase: bool | None = None) -> str:
        style = (section or {}).get("heading") or self.layout.get("heading") or {**self.body, "bold": True}
        if uppercase if uppercase is not None else (section is None and self.layout.get("heading", {}).get("uppercase")):
            title = title.upper()
        indent = float((section or {}).get("heading_indent") or 0) * self.scale
        rules = [self.css(style, line_height=1.25),
                 f"margin-top:{self.pt(self.layout.get('gap_before_heading', 12)):.1f}pt",
                 f"margin-bottom:{self.pt(self.layout.get('gap_after_heading', 6)):.1f}pt",
                 self.decorated((section or {}).get("decoration"), column, inline=True)]
        return (f"<div class='heading' style='margin-left:{indent:.1f}pt'>"
                f"<p style=\"{';'.join(r for r in rules if r)}\">{escaped(title)}</p></div>")

    def bullets(self, items: list[str], bullet: dict | None, *, lead_bold: bool = False,
                text_style: dict | None = None, links: dict[str, str] | None = None) -> str:
        if not items:
            return ""
        text_style = text_style or (bullet or {}).get("text") or self.body
        indent = float((bullet or {}).get("indent") or 11) * self.scale
        offset = max(0.0, float((bullet or {}).get("offset") or 0)) * self.scale
        gap = self.pt(self.layout.get("bullet_gap") or 0)
        css = self.css(text_style)
        if bullet and bullet.get("kind") == "dot":
            size = float(bullet.get("size") or 3) * self.scale
            marker = (f"<span class='dot' style='width:{size:.1f}pt;height:{size:.1f}pt;background:{bullet['color']};"
                      f"margin-left:{-indent:.1f}pt;margin-right:{indent - size:.1f}pt'></span>")
        else:
            glyph = (bullet or {}).get("glyph") or "•"
            color = (bullet or {}).get("color") or text_style.get("color") or "#000"
            marker = (f"<span class='glyph' style='width:{indent:.1f}pt;margin-left:{-indent:.1f}pt;color:{color}'>"
                      f"{escaped(glyph)}</span>")
        out = []
        for position, text in enumerate(items):
            content = escaped(text)
            if lead_bold:
                match = _LEAD_RE.match(text)
                if match:
                    content = f"<b>{escaped(match.group(1))}</b> {escaped(match.group(2))}"
            known = {**(self.layout.get("links") or {}), **(links or {})}
            for shown, url in (known.items() if links is not None else ()):
                if shown and shown in text:
                    # Lien cliquable, au style des liens du modèle (couleur, soulignement) ; l'adresse reste lisible.
                    link_style = self.layout.get("link") or {}
                    rules = [f"color:{link_style.get('color') or text_style.get('color') or '#0000EE'}",
                             "text-decoration:" + ("underline" if link_style.get("underline", True) else "none")]
                    anchor = f"<a href=\"{escaped(url)}\" style=\"{';'.join(rules)}\">{escaped(shown)}</a>"
                    content = content.replace(escaped(shown), anchor, 1)
            margin = f"margin-top:{gap:.1f}pt" if position else ""
            out.append(f"<p class='bullet' style=\"{css};padding-left:{indent:.1f}pt;margin-left:{offset:.1f}pt;{margin}\">"
                       f"{marker}{content}</p>")
        return "".join(out)

    def entries(self, view: SectionView, section: dict | None, column: dict) -> str:
        style = (section or {}).get("entry_style") or self.layout.get("entry_styles", {}).get(view.type) \
            or next(iter(self.layout.get("entry_styles", {}).values()), None) or {}
        title_style = style.get("title") or {**self.body, "bold": True}
        meta_style = style.get("meta_date") or style.get("meta") or {**self.body, "color": "#555555"}
        org_style = style.get("meta_org") or meta_style
        date_style = self.layout.get("dates", {}).get("inline" if style.get("inline_period") else "meta")
        bullet = (section or {}).get("bullet") or self.layout.get("bullet")
        lead_bold = bool((bullet or {}).get("lead_bold"))
        timeline = (section or {}).get("timeline")
        gap = self.pt((section or {}).get("entry_gap") or self.layout.get("gap_after_heading") or 6)
        content_style = (section or {}).get("content_style")
        out = []
        for position, entry in enumerate(view.entries):
            period = format_period_styled(entry.start, entry.end, self.language, date_style) \
                if entry.start or entry.end else entry.period
            parts = []
            if style.get("inline_period"):
                text = entry.title
                if entry.subtitle:
                    text += f"{style.get('org_separator', ' — ')}{entry.subtitle}"
                if period:
                    text += f"{style.get('period_separator', ' | ')}{period}"
                parts.append(f"<p class='title' style=\"{self.css(title_style)}\">{escaped(text)}</p>")
            else:
                parts.append(f"<p class='title' style=\"{self.css(title_style)}\">{escaped(entry.title)}</p>")
                if period or entry.subtitle:
                    separator = style.get("meta_separator", " · ") if period and entry.subtitle else ""
                    date_html = f"<span style=\"{self.css(meta_style)}\">{escaped(period)}</span>"
                    org_html = f"<span style=\"{self.css(org_style)}\">{escaped(entry.subtitle)}</span>"
                    sep_html = f"<span style=\"{self.css(meta_style)}\">{escaped(separator)}</span>"
                    ordered = (org_html, sep_html, date_html) if style.get("meta_order") == "org_first" \
                        else (date_html, sep_html, org_html)
                    parts.append(f"<p class='meta' style=\"{self.css(meta_style)}\">{''.join(ordered)}</p>")
            for detail in entry.details:
                parts.append(f"<p style=\"{self.css(content_style)}\">{escaped(detail)}</p>")
            parts.append(self.bullets(entry.bullets, bullet, lead_bold=lead_bold))
            if entry.tech:
                tech_style = {**((bullet or {}).get("text") or content_style or self.body), "bold": True}
                parts.append(self.bullets(entry.tech, bullet, text_style=tech_style, links=entry.links))
            margin = f"margin-top:{gap:.1f}pt" if position else ""
            if timeline:
                dot = float(timeline.get("dot_size") or 6) * self.scale
                offset = float(timeline["dot_offset"]) * self.scale
                marker = (f"<span class='tdot' style='width:{dot:.1f}pt;height:{dot:.1f}pt;"
                          f"background:{timeline['dot_color']};margin-left:{-offset:.1f}pt;"
                          f"margin-right:{offset - dot:.1f}pt'></span>")
                parts[0] = parts[0].replace("<p class='title' style=", "<p class='title' style=", 1)
                parts[0] = parts[0].replace("\">", "\">" + marker, 1)
            out.append(f"<div class='entry' style='{margin}'>{''.join(parts)}</div>")
        html = "".join(out)
        if timeline:
            offset = float(timeline["offset"]) * self.scale
            html = (f"<div class='timeline' style='border-left:{timeline['line_width']:.2f}pt solid "
                    f"{timeline['line_color']};margin-left:{-offset:.1f}pt;"
                    f"padding-left:{offset - float(timeline['line_width']):.1f}pt'>{html}</div>")
        return html

    def skills(self, view: SectionView, section: dict | None, column: dict) -> str:
        sub = (section or {}).get("sub_heading")
        bullet = (section or {}).get("bullet") or self.layout.get("bullet")
        as_bullets = bool((section or {}).get("skills_as_bullets", bullet is not None)) if section else bullet is not None
        content_style = (section or {}).get("content_style") or self.body
        gap = self.pt(self.layout.get("gap_after_heading") or 6)
        grouped = bool((section or {}).get("grouped_headings"))
        out = []
        for position, (label, skills) in enumerate(view.groups):
            margin = f"margin-top:{self.pt(self.layout.get('gap_before_heading') or 12) if grouped else gap:.1f}pt" \
                if position else ""
            block = ""
            if label and sub:
                decoration = self.decorated((section or {}).get("sub_decoration"), column, inline=not grouped)
                block += (f"<p style=\"{self.css(sub, line_height=1.25)};margin-bottom:{gap / 2:.1f}pt;{decoration}\">"
                          f"{escaped(label.upper() if (section or {}).get('sub_uppercase') else label)}</p>")
                block += self.bullets(skills, bullet, text_style=content_style if not (bullet or {}).get("text") else None) \
                    if as_bullets else f"<p style=\"{self.css(content_style)}\">{escaped(' · '.join(skills))}</p>"
            elif as_bullets:
                block += self.bullets([f"{label}{colon(self.language)}{', '.join(skills)}" if label else ", ".join(skills)],
                                      bullet)
            else:
                text = f"<b>{escaped(label)}{escaped(colon(self.language))}</b>{escaped(', '.join(skills))}" if label \
                    else escaped(" · ".join(skills))
                block += f"<p style=\"{self.css(content_style)}\">{text}</p>"
            out.append(f"<div style='{margin}'>{block}</div>")
        return "".join(out)

    def languages(self, view: SectionView, section: dict | None) -> str:
        bullet = (section or {}).get("bullet")
        runs = (section or {}).get("item_runs") or []
        if bullet or (section or {}).get("item_style") == "bullets":
            items = [f"{name}{colon(self.language)}{level}" if level else name for name, level in view.items]
            return self.bullets(items, bullet or self.layout.get("bullet"))
        content_style = (section or {}).get("content_style") or self.body
        out = []
        for name, level in view.items:
            if len(runs) >= 2:
                separator = (section or {}).get("item_separator") or " — "
                out.append(f"<p style=\"{self.css(runs[0])}\">{escaped(name)}<span style=\"{self.css(runs[1])}\">"
                           f"{escaped(separator + level if level else '')}</span></p>")
            else:
                style = runs[0] if runs else content_style
                out.append(f"<p style=\"{self.css(style)}\">{escaped(f'{name}{colon(self.language)}{level}' if level else name)}</p>")
        return "".join(out)

    def static(self, section: dict) -> str:
        style = section.get("content_style") or self.body
        out = []
        for item in section.get("static") or []:
            if item.get("bullet") and section.get("bullet"):
                out.append(self.bullets([item["text"]], section["bullet"]))
            else:
                out.append(f"<p style=\"{self.css(style)}\">{escaped(item['text'])}</p>")
        return "".join(out)

    def identity_block(self, column: dict) -> str:
        spec = self.layout.get("name")
        if not spec:
            return ""
        name, _, _ = identity_lines(self.identity, self.language)
        lines = spec.get("lines") or [spec]
        parts = []
        if len(lines) >= 2 and len(name.split()) >= 2:
            words = name.split()
            texts = [" ".join(words[:-1]), words[-1]]
        else:
            texts = [name]
        for text, line in zip(texts, lines, strict=False):
            parts.append(f"<p style=\"{self.css(line, line_height=1.15)}\">{escaped(text)}</p>")
        headline = compact_text(self.composition.get("headline"))
        headline_spec = self.layout.get("headline")
        if headline and headline_spec:
            parts.append(f"<p style=\"{self.css(headline_spec, line_height=1.2)};"
                         f"margin-top:{self.pt(headline_spec.get('gap') or 6):.1f}pt\">{escaped(headline)}</p>")
        target_spec = self.layout.get("target")
        target = self.composition.get("target")
        if target_spec and isinstance(target, dict):
            text = " — ".join(part for part in (compact_text(target.get("contract")), compact_text(target.get("company")))
                              if part)
            if text:
                parts.append(f"<p style=\"{self.css(target_spec, line_height=1.2)};"
                             f"margin-top:{self.pt(target_spec.get('gap') or 3):.1f}pt\">{escaped(text)}</p>")
        if not self.layout.get("contacts"):
            # Modèle sans coordonnées repérables : une ligne sobre sous l'accroche, au style du corps.
            _, contacts, links = identity_lines(self.identity, self.language)
            line = " · ".join([*contacts, *links])
            if line:
                parts.append(f"<p style=\"{self.css(self.body, line_height=1.3)};margin-top:4pt\">{escaped(line)}</p>")
        summary_spec = self.layout.get("summary")
        if summary_spec and not summary_spec.get("at_top"):
            parts.append(self.summary_block(column))
        return "".join(parts)

    def summary_block(self, column: dict) -> str:
        summary = compact_text(self.composition.get("summary"))
        spec = self.layout.get("summary")
        if not summary:
            return ""
        style = spec or self.body
        height = 1 + (float((spec or {}).get("line_height") or self.layout.get("summary_line_height") or 1.35) - 1) * self.space
        decoration = self.decorated((spec or {}).get("decoration"), column, inline=False)
        return (f"<p style=\"{self.css(style, line_height=height)};margin-top:{self.pt((spec or {}).get('gap') or 8):.1f}pt;"
                f"{decoration}\">{escaped(summary)}</p>")

    def contacts_block(self, column: dict, *, with_heading: bool) -> str:
        spec = self.layout.get("contacts")
        if not spec:
            return ""
        lines = contact_lines(spec, self.identity, self.language, keep_other=with_heading)
        if not lines:
            return ""
        style = spec.get("style") or self.body
        icon = spec.get("icon")
        pitch = self.pt(spec.get("pitch") or self.size(style) * 1.6)
        rows = []
        for position, (kind, text, glyph) in enumerate(lines):
            marker = ""
            if icon:
                code = ord(glyph[0]) if glyph else 0
                symbolic = glyph and code < 0xE000 and code not in _ICON_CODES
                if symbolic:
                    marker = (f"<span class='cicon' style='width:{float(icon['gap']) * self.scale:.1f}pt;color:{icon['color']};"
                              f"font-size:{float(icon['size']) * self.scale:.1f}pt'>{escaped(glyph)}</span>")
                else:
                    marker = (f"<span class='cicon' style='width:{float(icon['gap']) * self.scale:.1f}pt'>"
                              f"{_icon(_ICON_CODES.get(code, 'city' if kind == 'mobility' else kind), icon['color'], float(icon['size']) * self.scale)}</span>")
            margin = f"margin-top:{max(0.0, pitch - self.size(style) * 1.25):.1f}pt" if position else ""
            rows.append(f"<p class='contact' style=\"{self.css(style, line_height=1.25)};{margin}\">{marker}{escaped(text)}</p>")
        inner = "".join(rows)
        heading = ""
        if with_heading and spec.get("section") is not None:
            section = self.layout["sections"][spec["section"]]
            heading = self.heading(section, section["title"], column)
        zone = spec.get("zone")
        if zone and not with_heading:
            pad_top = float(spec["top"]) - float(zone["top"])
            pad_left = float(spec["x0"]) - float(zone["x0"])
            pad_bottom = max(pad_top - 2, 6.0)
            height = pad_top + (len(lines) - 1) * pitch + self.size(style) * 1.25 + pad_bottom
            self.contact_height = height
            # Bloc positionné en tête du document (ordre de lecture ATS : identité d'abord), à sa place visuelle.
            return (f"<div class='czone' style='position:absolute;left:{column['x0']:.1f}pt;top:{column['top']:.1f}pt;"
                    f"width:{column['x1'] - column['x0']:.1f}pt;height:{height:.1f}pt;background:{zone['color']};"
                    f"padding:{pad_top:.1f}pt {pad_left:.1f}pt {pad_bottom:.1f}pt {pad_left:.1f}pt'>{inner}</div>")
        if not with_heading:
            self.contact_height = (len(lines) - 1) * pitch + self.size(style) * 1.25 + 4
            return (f"<div class='contacts' style='position:absolute;left:{column['x0'] + column['left_pad']:.1f}pt;"
                    f"top:{column['top'] + column['top_pad']:.1f}pt;width:{column['x1'] - column['x0'] - column['left_pad'] - column['right_pad']:.1f}pt'>"
                    f"{inner}</div>")
        return f"{heading}<div class='contacts'>{inner}</div>"

    # --- assemblage -------------------------------------------------------------------------------

    def columns(self) -> list[dict]:
        page, frame = self.layout["page"], self.layout.get("frame")
        left_edge = float(frame["x0"]) if frame else 0.0
        right_edge = float(frame["x1"]) if frame else float(page["width"])
        top_edge = float(frame["top"]) if frame else 0.0
        bottom_edge = float(frame["bottom"]) if frame else float(page["height"])
        columns = []
        specs = sorted(self.layout["columns"], key=lambda c: c["x0"])
        for index, spec in enumerate(specs):
            zone = spec.get("zone")
            if zone:
                box_x0, box_x1 = float(zone["x0"]), float(zone["x1"])
            else:
                box_x0 = left_edge if index == 0 else columns[-1]["x1"]
                following = specs[index + 1].get("zone") if index + 1 < len(specs) else None
                box_x1 = float(following["x0"]) if following else right_edge
            box_x0, box_x1 = max(box_x0, left_edge), min(box_x1, right_edge)
            columns.append({
                "spec": spec, "x0": box_x0, "x1": box_x1, "fill": spec.get("fill"),
                "left_pad": float(spec["text_x0"]) - box_x0, "right_pad": max(4.0, box_x1 - float(spec["text_x1"])),
                "top_pad": float(spec["top"]) - top_edge, "top": top_edge, "bottom": bottom_edge,
            })
        return columns

    def section_body(self, view: SectionView, section: dict | None, column: dict) -> str:
        if view.type == "skills":
            body = self.skills(view, section, column)
        elif view.type == "language":
            body = self.languages(view, section)
        else:
            body = self.entries(view, section, column)
        return self.indented(body, section)

    def indented(self, body: str, section: dict | None) -> str:
        indent = float((section or {}).get("indent") or 0) * self.scale
        return f"<div class='body' style='margin-left:{indent:.1f}pt'>{body}</div>" if indent else body

    def html(self) -> str:
        layout = self.layout
        page = layout["page"]
        width, height = float(page["width"]), float(page["height"])
        columns = self.columns()
        views = {view.type: view for view in section_views(self.composition)}
        sections = layout.get("sections") or []
        by_index = {c["spec"]["index"]: c for c in columns}
        rendered: dict[int, list[str]] = {id(c): [] for c in columns}
        main_column = next((c for c in columns if any(sections[i]["type"] == "experience" for i in c["spec"]["sections"])),
                           columns[0])
        name_column = by_index.get((layout.get("name") or {}).get("column"), columns[0])
        contacts = layout.get("contacts") or {}
        contact_column = by_index.get(contacts.get("column"))
        summary = layout.get("summary") or {}
        summary_column = by_index.get(summary.get("column"))

        # Blocs placés avant les rubriques de leur colonne : coordonnées en tête de zone, identité, résumé.
        first_blocks: list[str] = []
        self.contact_height = 0.0
        if contact_column is not None and contacts.get("section") is None:
            at_top = float(contacts.get("top") or 0) <= float(contact_column["spec"]["top"]) + 1
            if at_top:
                self.use_column(contact_column)
                first_blocks.append(self.contacts_block(contact_column, with_heading=False))
                contact_column["top_pad"] = (self.contact_height if contacts.get("zone") else
                                             contact_column["top_pad"] + self.contact_height)
        self.use_column(name_column)
        rendered[id(name_column)].append(self.identity_block(name_column))
        if summary.get("at_top") and summary_column is not None:
            self.use_column(summary_column)
            rendered[id(summary_column)].append(self.summary_block(summary_column))

        placed: set[str] = set()
        for column in columns:
            self.use_column(column)
            for index in column["spec"]["sections"]:
                section = sections[index]
                kind = section["type"]
                if kind == "contact":
                    rendered[id(column)].append(self.contacts_block(column, with_heading=True))
                    continue
                if kind == "skill_group_extra":
                    continue
                view = views.get(kind)
                if kind in CV_SECTION_TYPES:
                    if view is None:
                        continue  # rubrique du modèle sans contenu dans la composition
                    placed.add(kind)
                    title = section["title"]
                    if section.get("grouped_headings"):
                        # Le modèle n'a que des titres de groupes : le titre de la rubrique vient de la composition.
                        title = compact_text(view.title) or section_title(kind, self.language)
                        title = title.upper() if section["title"].isupper() else title
                    rendered[id(column)].append(self.heading(section, title, column)
                                                + self.section_body(view, section, column))
                elif section.get("static") and not duplicated(section, views):
                    rendered[id(column)].append(self.heading(section, section["title"], column)
                                                + self.indented(self.static(section), section))
        for kind, view in views.items():
            if kind in placed:
                continue
            family = {"certification": "education", "project": "experience"}.get(kind, kind)
            model = next((s for s in sections if s["type"] == family), None)
            column = next((c for c in columns if model and sections.index(model) in c["spec"]["sections"]), main_column)
            self.use_column(column)
            # Rubrique absente du modèle : titre au style et à la décoration d'un titre voisin du modèle.
            like = model or next((sections[i] for i in column["spec"]["sections"]
                                  if sections[i]["type"] in CV_SECTION_TYPES), None)
            title = section_title(kind, self.language)
            if like is not None and like["title"].isupper():
                title = title.upper()
            heading_spec = {key: like[key] for key in ("heading", "decoration", "heading_indent")} if like else None
            rendered[id(column)].append(self.heading(heading_spec, title, column)
                                        + self.section_body(view, model, column))
        if contact_column is not None and contacts.get("section") is None \
                and float(contacts.get("top") or 0) > float(contact_column["spec"]["top"]) + 1:
            rendered[id(contact_column)].append(self.contacts_block(contact_column, with_heading=True))

        fonts = "".join(_font_face_css(name) for name in layout.get("fonts") or [])
        # Fonds de colonne dessinés d'abord, colonnes de texte transparentes : un bloc placé en tête du document
        # (coordonnées) reste visible sans changer l'ordre du texte dans le PDF (pas de z-index).
        column_html, fills_html = [], []
        for column in columns:
            if column["fill"]:
                fills_html.append(f"<div class='fill' style='left:{column['x0']:.1f}pt;"
                                  f"width:{column['x1'] - column['x0']:.1f}pt;top:{column['top']:.1f}pt;"
                                  f"bottom:{height - column['bottom']:.1f}pt;background:{column['fill']}'></div>")
            column_html.append(
                f"<div class='col' style='left:{column['x0']:.1f}pt;width:{column['x1'] - column['x0']:.1f}pt;"
                f"top:{column['top']:.1f}pt;bottom:{height - column['bottom']:.1f}pt;"
                f"padding:{column['top_pad']:.1f}pt {column['right_pad']:.1f}pt 12pt {column['left_pad']:.1f}pt'>"
                f"{''.join(rendered[id(column)])}</div>")
        frame = layout.get("frame")
        frame_html = ""
        if frame:
            frame_html = (f"<div class='frame' style='left:{float(frame['x0']):.1f}pt;top:{float(frame['top']):.1f}pt;"
                          f"width:{float(frame['x1']) - float(frame['x0']):.1f}pt;"
                          f"height:{float(frame['bottom']) - float(frame['top']):.1f}pt;background:{frame['color']}'></div>")
        css = (
            f"@page{{size:{width:.2f}pt {height:.2f}pt;margin:0}}"
            "html,body{margin:0;padding:0}"
            f"body{{background:{page.get('background', '#FFFFFF')};{self.css(self.body)};"
            "-webkit-print-color-adjust:exact;print-color-adjust:exact;font-variant-ligatures:none}"
            f".page{{position:relative;width:{width:.2f}pt;min-height:{height:.2f}pt;overflow:hidden}}"
            ".frame{position:absolute}"
            ".col{position:absolute;box-sizing:border-box;display:flex;flex-direction:column}"
            "p{margin:0;overflow-wrap:anywhere}.heading p{white-space:nowrap}"
            ".dot,.tdot{display:inline-block;border-radius:50%;vertical-align:middle}"
            ".glyph{display:inline-block}"
            ".contact{display:flex;align-items:center}.cicon{display:inline-flex;align-items:center;flex:none}"
            ".czone{box-sizing:border-box}.fill{position:absolute}"
            + fonts
        )
        return (
            "<!doctype html>"
            f"<html lang='{escaped(self.language)}'><head><meta charset='utf-8'>"
            f"<meta http-equiv='Content-Security-Policy' content=\"{CONTENT_SECURITY_POLICY}\">"
            f"<meta name='author' content='{escaped(self.author)}'><title>{escaped(self.title)}</title>"
            f"<style>{css}</style></head><body><div class='page'>{frame_html}{''.join(fills_html)}"
            f"{''.join(first_blocks)}{''.join(column_html)}</div></body></html>"
        )


def cv_layout_html(layout: dict, composition: dict, identity: dict, *, title: str, author: str,
                   scale: float = 1.0, space: float | dict[int, float] = 1.0) -> str:
    return _Renderer(layout, composition, identity, title=title, author=author, scale=scale, space=space).html()


def column_boxes(layout: dict) -> list[dict]:
    """Zones horizontales des colonnes, pour mesurer le remplissage d'un rendu."""
    renderer = _Renderer(layout, {"kind": "cv", "language": "fr", "sections": []}, {}, title="", author="")
    return [{"index": c["spec"]["index"], "x0": c["x0"], "x1": c["x1"], "top": c["top"] + c["top_pad"],
             "bottom": c["bottom"]} for c in renderer.columns()]
