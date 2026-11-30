"""Mise en page d'un CV PDF reproduite avec un autre contenu : analyse, rendu, remplissage de la page.

Les modèles de référence sont fabriqués par le code (HTML imprimé par Chromium), avec une identité fictive,
dans plusieurs formes courantes : une colonne, colonne latérale colorée à gauche avec rubrique « Contact »,
colonne latérale à droite avec bloc de coordonnées sombre et frise chronologique.
"""

from __future__ import annotations

import json
from io import BytesIO
from pathlib import Path

import pdfplumber
import pytest
from docx import Document

from jobradar.render import analyze_pdf_template, ats_check, page_fit, pdf_layout, render_cv  # noqa: F401
from jobradar.render.chromium import print_variants
from jobradar.render.common import detect_date_style, format_period_styled
from jobradar.render.layout_html import column_boxes, cv_layout_html
from jobradar.tailoring import mobility_line

FIXTURES = Path(__file__).parent / "fixtures" / "render" / "compositions"

IDENTITY = {"full_name": "Camille MARTIN", "email": "camille.martin@example.org", "phone": "+33 6 12 34 56 78",
            "city": "Lyon", "postal_code": "69003", "links": [{"label": "LinkedIn", "url": "https://linkedin.com/in/cm"}]}

_BASE_CSS = "body{margin:0;font-family:'Liberation Sans',Arial,sans-serif;font-size:9.5pt;color:#222}p{margin:0}"

ONE_COLUMN = f"""<!doctype html><html><head><meta charset='utf-8'><style>
@page{{size:595pt 842pt;margin:40pt}}{_BASE_CSS}
h1{{font-size:20pt;margin:0;color:#1B3A57}}.headline{{font-size:12pt;font-weight:700;margin-top:4pt}}
.summary{{margin-top:10pt;line-height:1.4}}
h2{{font-size:11pt;color:#1B3A57;border-bottom:1pt solid #1B3A57;margin:18pt 0 6pt;text-transform:uppercase}}
.title{{font-weight:700;margin-top:8pt}}.meta{{color:#777}}.meta b{{color:#2A7F9E;font-weight:400}}
ul{{margin:2pt 0 0 14pt;padding:0}}li{{margin-top:2pt;line-height:1.35}}
</style></head><body>
<h1>Camille MARTIN</h1><p class='headline'>Alternance — Analyste sécurité</p>
<p class='summary'>Étudiante en cybersécurité, je prépare une alternance d'un an à partir de septembre 2026, avec une
appétence pour la détection, la réponse à incident et l'automatisation des contrôles de sécurité.</p>
<h2>Expériences professionnelles</h2>
<p class='title'>Analyste SOC junior</p><p class='meta'>Mars 2025 – Août 2025 · <b>Cyberdéfense SA</b></p>
<ul><li>Tri des alertes et qualification des incidents de niveau 1.</li><li>Rédaction de fiches réflexes.</li></ul>
<p class='title'>Développeuse</p><p class='meta'>Juin 2024 – Sept. 2024 · <b>Logiciels Réunis</b></p>
<ul><li>Développement d'une API interne et de ses tests.</li></ul>
<h2>Formation</h2>
<p class='title'>Diplôme d'ingénieure en informatique</p><p class='meta'>2023 – 2026 · <b>École Centrale</b></p>
<h2>Compétences</h2>
<ul><li>Réseau : TCP/IP, VLAN</li><li>Sécurité : SIEM, EDR</li></ul>
<h2>Langues</h2><p>Français : langue maternelle · Anglais : C1</p>
</body></html>"""

SIDEBAR_LEFT = f"""<!doctype html><html><head><meta charset='utf-8'><style>
@page{{size:595pt 842pt;margin:0}}{_BASE_CSS}
.page{{display:flex;min-height:842pt}}.side{{width:180pt;background:#1F2D3D;color:#fff;padding:30pt 16pt;box-sizing:border-box}}
.main{{flex:1;padding:30pt 26pt;box-sizing:border-box}}
.side p.name{{font-size:19pt;font-weight:700;color:#fff}}.side p.name2{{font-size:19pt;font-weight:700;color:#5BC0BE}}
.side p.headline{{font-size:9.5pt;margin-top:6pt}}.side p.target{{font-size:7.5pt;color:#9FB3C8;margin-top:3pt}}
.side h2{{font-size:9pt;color:#5BC0BE;border-bottom:0.7pt solid #5BC0BE;margin:16pt 0 5pt;text-transform:uppercase}}
.side p{{font-size:8pt;margin-top:3pt}}.side ul{{margin:0;padding:0;list-style:none}}.side li{{font-size:8pt;margin-top:2pt}}
.side li::before{{content:'▸ ';color:#5BC0BE}}
.lang b{{color:#fff}}.lang span{{color:#9FB3C8}}
.summary{{background:#E8F4F8;border-left:2.5pt solid #5BC0BE;padding:6pt 8pt;line-height:1.35}}
.main h2{{font-size:10pt;color:#1F2D3D;border-bottom:0.8pt solid #1F2D3D;margin:14pt 0 5pt;text-transform:uppercase}}
.title{{font-weight:700;color:#1F2D3D;margin-top:7pt}}.meta b{{color:#2A7F9E}}.meta span{{color:#888}}
.main ul{{margin:2pt 0 0 0;padding:0;list-style:none}}.main li{{margin-top:2pt;padding-left:11pt;text-indent:-11pt}}
.main li::before{{content:'▸ ';color:#5BC0BE}}
</style></head><body><div class='page'><div class='side'>
<p class='name'>Camille</p><p class='name2'>MARTIN</p><p class='headline'>Analyste sécurité</p>
<p class='target'>Alternance — Banque Exemple</p>
<h2>Contact</h2><p>✉ camille.martin@example.org</p><p>✆ +33 6 12 34 56 78</p><p>⌂ Lyon (69003)</p>
<h2>Langues</h2><p class='lang'><b>Français</b><span> — natif</span></p><p class='lang'><b>Anglais</b><span> — C1</span></p>
<h2>Sécurité</h2><ul><li>SIEM, EDR</li><li>Analyse de journaux</li><li>Réponse à incident</li></ul>
<h2>Réseau</h2><ul><li>TCP/IP, VLAN</li><li>Pare-feu</li></ul>
<h2>Soft skills</h2><ul><li>Rigueur</li><li>Curiosité</li></ul>
</div><div class='main'>
<p class='summary'>Étudiante en cybersécurité, je prépare une alternance d'un an à partir de septembre 2026, avec une
appétence pour la détection, la réponse à incident et l'automatisation des contrôles de sécurité.</p>
<h2>Projets & expériences académiques</h2>
<p class='title'>Laboratoire de détection</p><p class='meta'><b>École Centrale</b><span> · 2025–2026</span></p>
<ul><li>Mise en place d'un SIEM et de règles de détection.</li><li>Rédaction de procédures de triage.</li></ul>
<h2>Expériences professionnelles</h2>
<p class='title'>Analyste SOC junior</p><p class='meta'><b>Cyberdéfense SA</b><span> · Mars – Août 2025</span></p>
<ul><li>Tri des alertes et qualification des incidents.</li><li>Rédaction de fiches réflexes.</li></ul>
<h2>Formation</h2>
<p class='title'>Diplôme d'ingénieure en informatique</p><p class='meta'><b>École Centrale</b><span> · 2023–2026</span></p>
</div></div></body></html>"""

SIDEBAR_RIGHT = f"""<!doctype html><html><head><meta charset='utf-8'><style>
@page{{size:595pt 842pt;margin:0}}{_BASE_CSS}
body{{background:#16C0D8}}.frame{{position:absolute;left:17pt;top:17pt;right:0;bottom:17pt;background:#fff}}
.page{{position:relative;display:flex;min-height:842pt}}
.main{{width:375pt;padding:34pt 16pt 20pt 33pt;box-sizing:border-box}}
.side{{flex:1;background:#F3F3F3;margin:17pt 0;display:flex;flex-direction:column}}
.contact{{background:#1B2729;color:#fff;padding:16pt 16pt 14pt}}.contact p{{margin-top:5pt}}.contact span{{color:#16C0D8;margin-right:8pt}}
.rest{{padding:20pt 16pt}}
.name{{font-size:14pt;color:#1B2729}}.headline{{font-size:12.5pt;font-weight:700;margin-top:8pt}}
.summary{{margin-top:12pt;line-height:1.4}}
h2{{font-size:11pt;color:#1B2729;margin:22pt 0 8pt}}.main h2{{background:#EBF8FA;display:inline-block;padding:2pt 7pt;margin-left:-7pt}}
.side h2{{text-transform:uppercase}}.side h3{{font-size:9pt;margin:8pt 0 3pt}}
ul{{margin:0;padding:0 0 0 12pt}}li{{margin-top:2pt;line-height:1.4}}
.tl{{border-left:0.75pt solid #000;margin-left:4pt;padding-left:11pt}}.entry{{position:relative;margin-top:10pt}}
.dot{{position:absolute;left:-14pt;top:3pt;width:6pt;height:6pt;border-radius:50%;background:#555}}
.title{{font-weight:700;color:#16C0D8}}.meta{{color:#777}}.meta b{{color:#444;font-weight:400}}
.ptitle{{font-weight:700;margin-top:10pt}}
</style></head><body><div class='frame'></div><div class='page'><div class='main'>
<p class='name'>Camille MARTIN</p><p class='headline'>Alternance — Analyste sécurité | Détection</p>
<p class='summary'>Étudiante en cybersécurité, je prépare une alternance d'un an à partir de septembre 2026, avec une
appétence pour la détection, la réponse à incident et l'automatisation des contrôles de sécurité.</p>
<h2>Projets & Expériences académiques</h2>
<p class='ptitle'>Laboratoire de détection - Projet personnel | 2025–2026</p>
<ul><li>Mise en place d'un SIEM et de règles de détection.</li><li>Rédaction de procédures de triage.</li></ul>
<h2>Expériences professionnelles</h2>
<div class='tl'><div class='entry'><span class='dot'></span><p class='title'>Analyste SOC junior</p>
<p class='meta'>De mars 2025 à août 2025 <b>à Cyberdéfense SA</b></p>
<ul><li>Tri des alertes et qualification des incidents.</li><li>Rédaction de fiches réflexes.</li></ul></div>
<div class='entry'><span class='dot'></span><p class='title'>Développeuse</p><p class='meta'>De juin 2024 à sept. 2024 <b>à Logiciels Réunis</b></p>
<ul><li>Développement d'une API interne et de ses tests.</li></ul></div></div>
<h2>Diplômes et Formations</h2>
<div class='tl'><div class='entry'><span class='dot'></span><p class='title'>Diplôme d'ingénieure en informatique</p>
<p class='meta'>De sept. 2023 à 2026 <b>École Centrale</b></p></div></div>
</div><div class='side'><div class='contact'>
<p><span>✉</span>camille.martin@example.org</p><p><span>⌂</span>Lyon (69003)</p><p><span>✆</span>+33 6 12 34 56 78</p></div>
<div class='rest'><h2>Compétences techniques</h2>
<h3>SYSTÈMES & RÉSEAUX</h3><ul><li>Linux et Windows Server</li><li>TCP/IP, VLAN, pare-feu</li></ul>
<h3>DÉTECTION</h3><ul><li>SIEM, EDR</li><li>Analyse de journaux</li></ul>
<h2>Langues</h2><ul><li>Français : langue maternelle</li><li>Anglais : C1</li></ul>
<h2>Qualités professionnelles</h2><p>Rigueur · Curiosité · Esprit d'équipe</p>
<h2>Centres d'intérêt</h2><p>Escalade — en salle</p><p>Lecture — romans</p>
</div></div></div></body></html>"""

LAYOUTS = {"une_colonne": ONE_COLUMN, "laterale_gauche": SIDEBAR_LEFT, "laterale_droite": SIDEBAR_RIGHT}


def reference_pdf(tmp_path: Path, name: str) -> Path:
    pdf, _, _ = print_variants([LAYOUTS[name]])
    path = tmp_path / f"{name}.pdf"
    path.write_bytes(pdf)
    return path


def composition() -> dict:
    return json.loads((FIXTURES / "stage_cyber.json").read_text(encoding="utf-8"))


def words_of(pdf: bytes) -> list[dict]:
    with pdfplumber.open(BytesIO(pdf)) as document:
        return [w for page in document.pages for w in page.extract_words()]


def text_of(pdf: bytes) -> str:
    return " ".join(w["text"] for w in words_of(pdf))


# --- Analyse ---------------------------------------------------------------------------------------------


def test_one_column_layout_is_recognized(tmp_path: Path) -> None:
    layout = pdf_layout.analyze(reference_pdf(tmp_path, "une_colonne"))
    assert len(layout["columns"]) == 1
    assert layout["name"]["size"] == pytest.approx(20, abs=0.6) and layout["name"]["column"] == 0
    assert layout["headline"]["bold"] is True
    assert layout["summary"] is not None and layout["summary"]["at_top"] is False
    assert [s["type"] for s in layout["sections"]] == ["experience", "education", "skills", "language"]
    experience = layout["sections"][0]
    assert experience["decoration"]["rule"]["color"] == "#1B3A57"
    assert experience["entry_style"]["meta_order"] == "period_first"
    assert experience["entry_style"]["meta_separator"] == " · "
    assert experience["entry_style"]["meta_org"]["color"] == "#2A7F9E"
    assert layout["dates"]["meta"]["months"] == "name" and layout["dates"]["meta"]["case"] == "title"
    assert layout["heading"]["uppercase"] is True  # capitales par CSS : le PDF contient bien « EXPÉRIENCES »


def test_left_sidebar_layout_is_recognized(tmp_path: Path) -> None:
    layout = pdf_layout.analyze(reference_pdf(tmp_path, "laterale_gauche"))
    assert len(layout["columns"]) == 2
    side, main = layout["columns"]
    assert side["fill"] == "#1F2D3D" and main["fill"] in (None, "#FFFFFF")
    assert len(layout["name"]["lines"]) == 2, "nom sur deux lignes"
    assert layout["target"]["text"].startswith("Alternance")
    assert layout["summary"]["at_top"] is True and layout["summary"]["column"] == main["index"]
    assert layout["summary"]["decoration"]["band"]["color"] == "#E8F4F8"
    assert layout["summary"]["decoration"]["left_bar"]["color"] == "#5BC0BE"
    contacts = layout["contacts"]
    assert contacts["section"] is not None and [c["kind"] for c in contacts["lines"]] == ["email", "phone", "city"]
    types = [s["type"] for s in layout["sections"]]
    assert types[:2] == ["contact", "language"]
    assert "skills" in types and "skill_group_extra" in types and "qualities" in types
    skills = next(s for s in layout["sections"] if s["type"] == "skills")
    assert skills["grouped_headings"] is True and skills["bullet"]["kind"] == "glyph" and skills["bullet"]["glyph"] == "▸"
    language = next(s for s in layout["sections"] if s["type"] == "language")
    assert len(language["item_runs"]) == 2 and language["item_separator"] == " — "
    project = next(s for s in layout["sections"] if s["type"] == "project")
    assert project["entry_style"]["meta_order"] == "org_first" and project["entry_style"]["meta_separator"] == " · "
    assert project["title"] == "PROJETS & EXPÉRIENCES ACADÉMIQUES"  # capitales par CSS dans le modèle


def test_right_sidebar_layout_is_recognized(tmp_path: Path) -> None:
    layout = pdf_layout.analyze(reference_pdf(tmp_path, "laterale_droite"))
    assert layout["page"]["background"] == "#16C0D8" and layout["frame"]["color"] == "#FFFFFF"
    main, side = layout["columns"]
    assert side["fill"] == "#F3F3F3"
    contacts = layout["contacts"]
    assert contacts["zone"]["color"] == "#1B2729" and contacts["icon"]["color"] == "#16C0D8"
    assert [c["kind"] for c in contacts["lines"]] == ["email", "city", "phone"]
    experience = next(s for s in layout["sections"] if s["type"] == "experience")
    assert experience["decoration"]["band"]["color"] == "#EBF8FA"
    assert experience["timeline"] is not None and experience["timeline"]["dot_color"] == "#555555"
    assert experience["entry_style"]["title"]["color"] == "#16C0D8"
    assert experience["entry_style"]["meta_separator"] == " à "
    assert layout["dates"]["meta"]["prefix"] == "De " and layout["dates"]["meta"]["joiner"] == " à "
    project = next(s for s in layout["sections"] if s["type"] == "project")
    assert project["entry_style"]["inline_period"] is True and project["entry_style"]["period_separator"] == " | "
    skills = next(s for s in layout["sections"] if s["type"] == "skills")
    assert skills["sub_heading"]["bold"] is True and skills["sub_uppercase"] is True and skills["bullet"]["kind"] == "dot"
    interests = next(s for s in layout["sections"] if s["type"] == "interests")
    assert [item["text"] for item in interests["static"]] == ["Escalade — en salle", "Lecture — romans"]
    assert next(s for s in layout["sections"] if s["type"] == "education")["title"] == "Diplômes et Formations"


# --- Rendu -----------------------------------------------------------------------------------------------


@pytest.mark.parametrize("name", list(LAYOUTS))
def test_rendering_keeps_the_layout_and_replaces_the_text(tmp_path: Path, name: str) -> None:
    reference = reference_pdf(tmp_path, name)
    layout = pdf_layout.analyze(reference)
    identity = {**IDENTITY, "full_name": "Dominique DURAND", "email": "dominique@example.org"}
    html = cv_layout_html(layout, composition(), identity, title="t", author="a")
    pdf, pages, _ = print_variants([html])
    assert pages == 1
    text = text_of(pdf)
    assert "Dominique" in text and "DURAND" in text and "dominique@example.org" in text
    assert "Camille" not in text and "Cyberdéfense" not in text and "fiches réflexes" not in text
    assert "Acme Sécurité" in text and "Laboratoire SIEM" in text, "contenu de la composition rendu"
    generated = pdf_layout.analyze(_write(tmp_path, pdf, name + "_rendu"))
    assert len(generated["columns"]) == len(layout["columns"])
    assert [c["fill"] for c in generated["columns"]] == [c["fill"] for c in layout["columns"]]
    assert generated["body"]["font"] == layout["body"]["font"]
    assert generated["name"]["size"] == pytest.approx(layout["name"]["size"], abs=1.2)
    assert generated["heading"]["color"] == layout["heading"]["color"]
    for section in layout["sections"]:
        if section["type"] in {"experience", "education", "skills", "language"}:
            match = next(s for s in generated["sections"] if s["type"] == section["type"])
            assert match["column"] == section["column"], section["type"]
            assert match["heading"]["color"] == section["heading"]["color"]


def _write(tmp_path: Path, pdf: bytes, name: str) -> Path:
    path = tmp_path / f"{name}.pdf"
    path.write_bytes(pdf)
    return path


def test_dates_follow_the_template_style(tmp_path: Path) -> None:
    layout = pdf_layout.analyze(reference_pdf(tmp_path, "laterale_droite"))
    html = cv_layout_html(layout, composition(), IDENTITY, title="t", author="a")
    pdf, _, _ = print_variants([html])
    text = text_of(pdf)
    assert "De sept. 2024 à aujourd'hui à Acme Sécurité" in text
    assert "09/2024" not in text


def test_static_sections_and_template_titles_are_kept(tmp_path: Path) -> None:
    layout = pdf_layout.analyze(reference_pdf(tmp_path, "laterale_droite"))
    html = cv_layout_html(layout, composition(), IDENTITY, title="t", author="a")
    text = text_of(print_variants([html])[0])
    assert "Diplômes et Formations" in text and "Projets & Expériences académiques" in text
    assert "Escalade — en salle" in text and "Rigueur · Curiosité" in text


def test_render_cv_uses_the_layout_and_writes_docx(tmp_path: Path) -> None:
    reference = reference_pdf(tmp_path, "laterale_droite")
    mapping = analyze_pdf_template(reference)
    assert mapping.layout is not None and not any("non reconnue" in issue for issue in mapping.issues)
    result = render_cv(composition() | {"target": {"contract": "Stage", "company": "Banque Exemple"}}, IDENTITY,
                       template={"kind": "personal-pdf", "id": "src-1"}, template_map=mapping, out_dir=tmp_path / "out",
                       base_name="Camille_MARTIN_CV_Test")
    assert result.pdf_path.is_file() and result.docx_path is not None and result.docx_path.is_file()
    docx_text = "\n".join(p.text for table in Document(str(result.docx_path)).tables for cell in table.rows[0].cells
                          for p in cell.paragraphs)
    assert "Camille MARTIN" in docx_text and "Acme Sécurité" in docx_text
    assert not any("deux pages" in warning for warning in result.warnings)


# --- Remplissage de la page ---------------------------------------------------------------------------------


def test_page_fit_fills_a_sparse_page_and_shrinks_a_full_one(tmp_path: Path) -> None:
    layout = pdf_layout.analyze(reference_pdf(tmp_path, "une_colonne"))
    boxes = column_boxes(layout)
    top, bottom = min(b["top"] for b in boxes), max(b["bottom"] for b in boxes)
    sparse = composition()
    sparse["sections"] = sparse["sections"][:2]
    html = cv_layout_html(layout, sparse, IDENTITY, title="t", author="a")
    pdf, pages, _ = print_variants([html])
    fills = page_fit.measure_fill(pdf, boxes, top, bottom)
    assert pages == 1 and fills[0] < 0.8
    fit = page_fit.next_fit(page_fit.Fit(), fills, pages)
    assert fit is not None and fit.space(0) > 1.0 and fit.scale >= 1.0
    denser = cv_layout_html(layout, sparse, IDENTITY, title="t", author="a", scale=fit.scale, space=fit.spaces)
    pdf2, _, _ = print_variants([denser])
    assert page_fit.measure_fill(pdf2, boxes, top, bottom)[0] > fills[0]
    assert page_fit.next_fit(page_fit.Fit(1.0, {0: 1.0}), {0: 0.5}, 2).space(0) < 1.0, "débordement : on resserre"
    assert page_fit.next_fit(page_fit.Fit(), {0: 1.04, 1: 0.9}, 1).space(0) < 1.0, "texte rogné sous la colonne"
    assert page_fit.next_fit(page_fit.Fit(), {0: 0.96}, 1) is None


def test_overflowing_content_is_lightened_until_it_fits(tmp_path: Path) -> None:
    reference = reference_pdf(tmp_path, "laterale_droite")
    heavy = composition()
    for section in heavy["sections"]:
        for item in section.get("items") or []:
            item["bullets"] = [dict(b, ref=f"{b['ref']}-{n}", text=f"{b['text']} Variante {n}.")
                               for n in range(4) for b in item["bullets"]]
    result = render_cv(heavy, IDENTITY, template={"kind": "personal-pdf", "id": "src-1"},
                       template_map=analyze_pdf_template(reference), out_dir=tmp_path / "out", base_name="lourd")
    assert any("Pour tenir sur une page" in warning for warning in result.warnings)
    assert result.composition is not None
    before = sum(len(i["bullets"]) for s in heavy["sections"] for i in s.get("items", []))
    after = sum(len(i["bullets"]) for s in result.composition["sections"] for i in s.get("items", []))
    assert after < before
    with pdfplumber.open(str(result.pdf_path)) as document:
        assert len(document.pages) == 1
        assert max(w["bottom"] for w in document.pages[0].extract_words()) <= float(document.pages[0].height)


def test_lighter_composition_removes_the_last_bullet_then_skills() -> None:
    original = composition()
    lighter, removed = page_fit.lighter(original)
    assert removed and lighter != original
    before = sum(len(item["bullets"]) for section in original["sections"] for item in section.get("items", []))
    after = sum(len(item["bullets"]) for section in lighter["sections"] for item in section.get("items", []))
    assert after == before - 1
    current = lighter
    for _ in range(60):
        step = page_fit.lighter(current)
        if step is None:
            break
        current = step[0]
    assert all(len(item["bullets"]) <= 1 for section in current["sections"] for item in section.get("items", []))


def test_date_styles_are_detected_and_applied() -> None:
    sentence = detect_date_style(["De mars 2024 à août 2024", "De sept. 2024 à 2027"])
    assert format_period_styled("2024-03", "2024-08", "fr", sentence) == "De mars 2024 à août 2024"
    assert format_period_styled("2024-09", "2027", "fr", sentence) == "De sept. 2024 à 2027"
    titled = detect_date_style(["Mars – Août 2024", "Sept. 2021 – Juil. 2024", "2025–2026"])
    assert format_period_styled("2024-03", "2024-08", "fr", titled) == "Mars – Août 2024"
    assert format_period_styled("2025", "2026", "fr", titled) == "2025–2026"
    assert format_period_styled("2021-09", "2024-07", "en", titled) == "Sep. 2021 – Jul. 2024"
    assert format_period_styled("2024-03", "2024-08", "fr", None) == "03/2024 – 08/2024"


def test_mobility_mention_is_rendered_in_the_header_and_expected_by_ats(tmp_path: Path) -> None:
    assert mobility_line({"location": "Nantes (44)", "analysis": {"city": "Nantes"}}, "fr") == "Mobilité : Nantes"
    assert mobility_line({"location": "Nantes"}, "en") == "Willing to relocate: Nantes"
    assert mobility_line({}, "fr") == ""
    reference = reference_pdf(tmp_path, "laterale_droite")
    mapping = analyze_pdf_template(reference)
    content = composition() | {"mobility": "Mobilité : Nantes"}
    result = render_cv(content, IDENTITY, template={"kind": "personal-pdf", "id": "src-1"}, template_map=mapping,
                       out_dir=tmp_path / "out", base_name="Camille_MARTIN_CV_Mobilite")
    text = text_of(result.pdf_path.read_bytes())
    assert "Mobilité : Nantes" in text
    report = ats_check(result.pdf_path, composition=content, identity=IDENTITY, offer_keywords=[], owned_keywords=[])
    assert not any(issue["field"] == "identity.mobility" for issue in report.issues)
    assert report.readability >= 95


def test_repeated_bullets_are_rendered_once() -> None:
    from jobradar.render.common import section_views

    content = composition()
    item = content["sections"][0]["items"][0]
    item["bullets"] = item["bullets"] + [dict(item["bullets"][0], ref="copie")]
    entry = section_views(content)[0].entries[0]
    assert len(entry.bullets) == len(set(entry.bullets))


def test_single_column_with_right_aligned_dates_is_not_split(tmp_path: Path) -> None:
    html = ONE_COLUMN.replace("<p class='title'>Analyste SOC junior</p>",
                              "<p class='title' style='display:flex;justify-content:space-between'>"
                              "<span>Analyste SOC junior</span><span>2025</span></p>")
    pdf, _, _ = print_variants([html])
    path = tmp_path / "dates.pdf"
    path.write_bytes(pdf)
    assert len(pdf_layout.analyze(path)["columns"]) == 1
    assert pdf_layout.column_text(path) is None


def test_template_mobility_line_follows_the_offer_location() -> None:
    from jobradar.render.layout_html import contact_lines
    from jobradar.render.pdf_layout import _contact_kind

    assert _contact_kind("Mobile à Nantes, France", None) == "mobility"
    assert _contact_kind("Mobile à Nantes, France", "") == "mobility"
    assert _contact_kind("Permis B", None) == "declaration"
    spec = {"lines": [{"kind": "email", "text": "a@b.fr"},
                      {"kind": "other", "text": "Mobile à Nantes, France", "icon": ""},  # ancien import
                      {"kind": "mobility", "text": "Permis B"}]}
    identity = {"email": "camille@exemple.fr", "city": "Meaux"}
    # Offre dans la zone : la ligne du modèle, qui nommerait un autre lieu, disparaît ; la déclaration reste.
    texts = [text for _, text, _ in contact_lines(spec, identity, "fr", keep_other=True)]
    assert not any("Nantes" in text for text in texts) and "Permis B" in texts
    # Offre hors zone à Paris : la mention vers le lieu du poste prend la place de la ligne du modèle.
    lines = contact_lines(spec, identity | {"mobility": "Mobilité : Paris"}, "fr", keep_other=True)
    assert ("mobility", "Mobilité : Paris", "") in lines
    assert not any("Nantes" in text for _, text, _ in lines)
