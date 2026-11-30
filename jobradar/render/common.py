"""Fonctions partagées par le rendu et le contrôle ATS."""

from __future__ import annotations

import html
import os
import re
import tempfile
import unicodedata
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from .models import RenderError

SECTION_TITLES = {
    "fr": {
        "experience": "Expérience professionnelle",
        "project": "Projets",
        "education": "Formation",
        "certification": "Certifications",
        "language": "Langues",
        "skills": "Compétences",
        "summary": "Profil",
    },
    "en": {
        "experience": "Professional Experience",
        "project": "Projects",
        "education": "Education",
        "certification": "Certifications",
        "language": "Languages",
        "skills": "Skills",
        "summary": "Summary",
    },
}

SECTION_ALIASES = {
    "experience": (
        "expérience professionnelle",
        "expériences professionnelles",
        "expérience",
        "expériences",
        "parcours professionnel",
        "expérience en entreprise",
        "professional experience",
        "work experience",
        "employment history",
        "experience",
    ),
    "project": (
        "projets",
        "projet",
        "projets personnels",
        "projets académiques",
        "réalisations",
        "projets & expériences académiques",
        "projets et expériences académiques",
        "projets académiques & personnels",
        "projets académiques et personnels",
        "projets personnels & académiques",
        "projets personnels et académiques",
        "expériences académiques",
        "projets & réalisations",
        "projets et réalisations",
        "projects",
        "project",
        "personal projects",
        "academic projects",
        "projects & academic experience",
        "academic projects & experience",
    ),
    "education": ("formation", "formations", "études", "cursus", "diplômes", "diplômes et formations",
                  "diplômes & formations", "formations et diplômes", "formations & diplômes", "formation et diplômes",
                  "parcours académique", "éducation", "education", "academic background", "education & training"),
    "certification": ("certification", "certifications", "certificats", "certificates", "licenses and certifications"),
    "language": ("langue", "langues", "languages", "language"),
    "skills": (
        "compétence",
        "compétences",
        "compétences techniques",
        "savoir-faire",
        "compétences clés",
        "compétences techniques et outils",
        "compétences techniques & outils",
        "hard skills",
        "skills",
        "technical skills",
        "core skills",
        "key skills",
    ),
    # Rubriques conservées telles quelles (hors composition) : coordonnées, qualités, centres d'intérêt.
    "contact": ("contact", "contacts", "coordonnées", "me contacter", "contact details", "contact information"),
    "qualities": ("soft skills", "qualités", "qualités professionnelles", "qualités personnelles", "savoir-être",
                  "atouts", "personal skills", "interpersonal skills", "strengths"),
    "interests": ("centres d'intérêt", "centre d'intérêt", "intérêts", "loisirs", "hobbies", "interests",
                  "hobbies & interests", "activités"),
    "summary": ("profil", "profil professionnel", "résumé", "à propos", "summary", "profile", "about me"),
}

# Types de section qu'une composition de CV peut contenir (le résumé est un champ à part).
CV_SECTION_TYPES = ("experience", "project", "education", "certification", "language", "skills")

_ALIAS_INDEX: dict[str, str] = {}

_INVALID_FILENAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_WINDOWS_RESERVED = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{number}" for number in range(1, 10)),
    *(f"LPT{number}" for number in range(1, 10)),
}

_MONTHS_FR = ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre",
              "novembre", "décembre")
_MONTHS_EN = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
              "November", "December")

_PROJECT_SETTINGS = {
    "fr": {"école": "Projet d'école", "ecole": "Projet d'école", "perso": "Projet personnel", "ctf": "CTF",
           "stage": "Projet de stage"},
    "en": {"école": "School project", "ecole": "School project", "perso": "Personal project", "ctf": "CTF",
           "stage": "Internship project"},
}


def string_value(value: object) -> str:
    if value is None or isinstance(value, bool):
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, int | float):
        return str(value)
    return ""


def escaped(value: object) -> str:
    return html.escape(string_value(value), quote=True)


def normalize(value: object) -> str:
    """Forme de comparaison : sans accents, minuscules, ponctuation réduite à des espaces."""
    text = re.sub(r"[^\w]+", " ", string_value(value))  # ponctuation Unicode (tirets, guillemets…) -> espace
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text.casefold()).split())


def normalize_keyword(value: object) -> str:
    """Comme `normalize`, mais garde « + » et « # » (C++, C#) pour ne pas confondre les langages."""
    text = unicodedata.normalize("NFKD", string_value(value)).encode("ascii", "ignore").decode("ascii")
    return " ".join(re.sub(r"[^a-z0-9+#]+", " ", text.casefold()).split())


_RELOCATION_RE = re.compile(
    r"\b(?:mobile|mobilit[ée]|relocat\w*|d[ée]m[ée]nag\w*|willing to (?:re)?locate|open to relocation)\b", re.I)


def is_relocation(text: object) -> bool:
    """Ligne d'en-tête déclarant une mobilité géographique (« Mobile à Nantes, France », « Mobilité : Lyon »).
    Elle dépend de l'offre : elle n'est jamais recopiée du modèle, seule la mention vers le lieu du poste est écrite."""
    value = compact_text(text)
    return bool(value) and len(value.split()) <= 12 and bool(_RELOCATION_RE.search(value))


def compact_text(value: object) -> str:
    return " ".join(string_value(value).split())


def language_of(document: dict) -> str:
    return "en" if document.get("language") == "en" else "fr"


def colon(language: str) -> str:
    """Deux-points typographique : espace avant en français, aucune en anglais."""
    return ": " if language == "en" else " : "


def section_title(section_type: str, language: str) -> str:
    return SECTION_TITLES.get(language, SECTION_TITLES["fr"]).get(section_type, section_type.title())


def identify_section(title: str) -> str | None:
    if not _ALIAS_INDEX:
        for section_type, aliases in SECTION_ALIASES.items():
            for alias in aliases:
                _ALIAS_INDEX.setdefault(normalize(alias), section_type)
    return _ALIAS_INDEX.get(normalize(title))


def format_date(value: object) -> str:
    text = compact_text(value)
    match = re.fullmatch(r"(\d{4})(?:-(\d{2}))?", text)
    if not match:
        return text
    year, month = match.groups()
    return f"{month}/{year}" if month else year


_MONTHS_ABBR_FR = ("janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc.")
_MONTHS_ABBR_EN = ("Jan.", "Feb.", "Mar.", "Apr.", "May", "Jun.", "Jul.", "Aug.", "Sep.", "Oct.", "Nov.", "Dec.")
_MONTH_WORD_RE = re.compile(
    r"\b(janv(?:ier)?|f[ée]vr(?:ier)?|mars|avr(?:il)?|mai|juin|juil(?:let)?|ao[uû]t|sept(?:embre)?|oct(?:obre)?|"
    r"nov(?:embre)?|d[ée]c(?:embre)?|jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|"
    r"aug(?:ust)?|sep(?:tember)?|nov(?:ember)?|dec(?:ember)?)\.?(?=\s|$|[,;)])",
    re.IGNORECASE,
)
_SHORT_MONTHS = {"mars", "mai", "juin", "aout", "août", "may", "june", "july"}


def detect_date_style(samples: list[str]) -> dict:
    """Façon d'écrire les périodes dans un modèle : « De mars 2024 à août 2024 », « Mars – Août 2024 », « 2025–2026 »,
    « 03/2024 – 08/2024 »… Le style par défaut (sans modèle) est numérique."""
    style: dict = {"months": "numeric", "case": "lower", "abbreviated": True, "prefix": "", "joiner": " – ",
                   "year_joiner": " – ", "same_year_once": False}
    months = [m for sample in samples for m in _MONTH_WORD_RE.findall(sample)]
    if months:
        style["months"] = "name"
        informative = [m for m in months if m.rstrip(".").casefold() not in _SHORT_MONTHS]
        style["abbreviated"] = any(m.endswith(".") or len(m) <= 4 for m in informative) if informative else True
        style["case"] = "title" if any(m[0].isupper() for m in months) else "lower"
    for sample in samples:
        prefix = re.match(r"^\s*(de|du|from)\s+", sample, re.IGNORECASE)
        if prefix:
            style["prefix"] = prefix.group(1) + " "
        joiner = re.search(r"(?:\d{4}|[a-zéû]\.?)\s*(à|au|to|–|—|-)\s*(?=\d|[A-Za-zéû])", sample, re.IGNORECASE)
        if joiner and _MONTH_WORD_RE.search(sample):
            token = joiner.group(1)
            spaced = " " in joiner.group(0)
            style["joiner"] = f" {token} " if (token.isalpha() or spaced) else token
        years = re.search(r"(?:19|20)\d{2}(\s*)([–—\-]|à|to)(\s*)(?:19|20)\d{2}", sample, re.IGNORECASE)
        if years and not _MONTH_WORD_RE.search(sample):
            token = years.group(2)
            style["year_joiner"] = f" {token} " if (token.isalpha() or years.group(1) or years.group(3)) else token
        if re.search(r"[a-zéû]\.?\s*(?:–|—|-|à|to)\s*[a-zéû]+\.?\s+(?:19|20)\d{2}", sample, re.IGNORECASE) \
                and not re.search(r"\d{4}\s*(?:–|—|-|à|to)", sample):
            style["same_year_once"] = True
    return style


def _month_name(month: int, language: str, style: dict) -> str:
    names = (_MONTHS_EN if language == "en" else _MONTHS_FR)
    short = (_MONTHS_ABBR_EN if language == "en" else _MONTHS_ABBR_FR)
    text = short[month - 1] if style.get("abbreviated", True) else names[month - 1]
    return text[0].upper() + text[1:] if style.get("case") == "title" else text.lower()


def format_period_styled(start: object, end: object, language: str, style: dict | None) -> str:
    """Période écrite comme dans le modèle de l'utilisateur ; sans style ou en style numérique, ``format_period``."""
    if not style or style.get("months") != "name":
        if style and style.get("year_joiner") and style["year_joiner"] != " – ":
            start_text, end_text = format_date(start), format_date(end)
            if re.fullmatch(r"\d{4}", start_text) and re.fullmatch(r"\d{4}", end_text):
                return f"{start_text}{style['year_joiner']}{end_text}"
        return format_period(start, end, language)
    parsed = []
    for value in (start, end):
        text = compact_text(value)
        match = re.fullmatch(r"(\d{4})(?:-(\d{2}))?", text)
        parsed.append((int(match.group(1)), int(match.group(2)) if match.group(2) else None) if match else text or None)
    first, second = parsed
    if first is None and second is None:
        return ""
    if isinstance(first, tuple) and isinstance(second, tuple) and first[1] is None and second[1] is None:
        return f"{first[0]}{style.get('year_joiner', ' – ')}{second[0]}" if first[0] != second[0] else str(first[0])

    def render(item: object, with_year: bool = True) -> str:
        if item is None:
            label = current_label(language)
            return label if style.get("case") == "title" else label.lower()
        if not isinstance(item, tuple):
            return str(item)
        year, month = item
        if month is None:
            return str(year)
        return f"{_month_name(month, language, style)} {year}" if with_year else _month_name(month, language, style)

    joiner = style.get("joiner", " – ")
    if first is None:
        return style.get("prefix", "") + render(second)
    same_year = (isinstance(first, tuple) and isinstance(second, tuple) and first[0] == second[0]
                 and first[1] is not None and second[1] is not None)
    if same_year and style.get("same_year_once"):
        return f"{style.get('prefix', '')}{render(first, False)}{joiner}{render(second)}"
    if first == second:
        return style.get("prefix", "") + render(first)
    return f"{style.get('prefix', '')}{render(first)}{joiner}{render(second)}"


def current_label(language: str) -> str:
    return "Present" if language == "en" else "Aujourd'hui"


def format_period(start: object, end: object, language: str) -> str:
    """« 09/2024 – 02/2025 », « 09/2024 – Aujourd'hui » ; vide si aucune date n'est connue."""
    start_text = format_date(start)
    end_text = format_date(end)
    if not start_text:
        return end_text
    if not end_text:
        end_text = current_label(language)
    if end_text == start_text:
        return start_text
    return f"{start_text} – {end_text}"


def project_setting_label(setting: object, language: str) -> str:
    key = compact_text(setting).casefold()
    if not key or key == "autre":
        return ""
    return _PROJECT_SETTINGS.get(language, _PROJECT_SETTINGS["fr"]).get(key, compact_text(setting))


def display_url(url: str) -> str:
    """Adresse affichée sans protocole ni « www. », plus lisible et toujours reconnue par les ATS."""
    text = re.sub(r"^[a-z][a-z0-9+.-]*://", "", url.strip(), flags=re.IGNORECASE)
    text = re.sub(r"^www\.", "", text, flags=re.IGNORECASE)
    return text.rstrip("/")


@dataclass(frozen=True)
class Entry:
    """Élément d'une section prêt à être mis en page, quel que soit le modèle."""

    title: str
    subtitle: str = ""
    period: str = ""
    details: list[str] = field(default_factory=list)
    bullets: list[str] = field(default_factory=list)
    tech: list[str] = field(default_factory=list)  # technologies et lien d'un projet ou d'un poste
    start: str = ""  # dates brutes (AAAA ou AAAA-MM), pour les modèles qui écrivent les périodes autrement
    end: str = ""
    links: dict[str, str] = field(default_factory=dict)  # texte affiché -> adresse, pour les liens cliquables


@dataclass(frozen=True)
class SectionView:
    type: str
    title: str
    entries: list[Entry] = field(default_factory=list)
    lines: list[tuple[str, str]] = field(default_factory=list)  # (libellé, texte) pour compétences et langues
    items: list[tuple[str, str]] = field(default_factory=list)  # langues : (nom, niveau), une par ligne
    groups: list[tuple[str, list[str]]] = field(default_factory=list)  # compétences : (intitulé, compétences)


def _texts(values: object) -> list[str]:
    if not isinstance(values, list):
        return []
    return [text for text in (compact_text(value) for value in values) if text]


def _bullets(item: dict) -> list[str]:
    bullets = item.get("bullets")
    if not isinstance(bullets, list):
        return []
    texts = [text for text in (compact_text(b.get("text")) for b in bullets if isinstance(b, dict)) if text]
    return list(dict.fromkeys(texts))  # une puce répétée mot pour mot n'est rendue qu'une fois


def _entry(section_type: str, item: dict, language: str) -> Entry | None:
    fields = item.get("fields") if isinstance(item.get("fields"), dict) else {}
    if section_type in {"experience", "project"}:
        title = compact_text(fields.get("title"))
        structure = compact_text(fields.get("organization"))
        if section_type == "project" and not structure:
            structure = project_setting_label(fields.get("setting"), language)
        subtitle = " · ".join(part for part in (structure, compact_text(fields.get("location"))) if part)
        tech: list[str] = []
        technologies = _texts(fields.get("technologies"))
        if technologies:
            tech.append(f"Technologies{colon(language)}{', '.join(technologies)}")
        link = compact_text(fields.get("link"))
        links: dict[str, str] = {}
        if link:
            tech.append(f"{'Link' if language == 'en' else 'Lien'}{colon(language)}{display_url(link)}")
            if re.match(r"^(https?://|www\.)", link, re.IGNORECASE):
                links[display_url(link)] = link if link.casefold().startswith("http") else f"https://{link}"
        period = format_period(fields.get("start"), fields.get("end"), language)
        return Entry(title, subtitle, period, [], _bullets(item), tech, compact_text(fields.get("start")),
                     compact_text(fields.get("end")), links) if title or subtitle else None
    if section_type == "education":
        title = compact_text(fields.get("degree") or fields.get("title"))
        school = compact_text(fields.get("school") or fields.get("organization"))
        subtitle = " · ".join(part for part in (school, compact_text(fields.get("location"))) if part)
        details = [compact_text(fields.get("details"))] if compact_text(fields.get("details")) else []
        period = format_period(fields.get("start"), fields.get("end"), language)
        return Entry(title, subtitle, period, details, _bullets(item), [], compact_text(fields.get("start")),
                     compact_text(fields.get("end"))) if title or subtitle else None
    if section_type == "certification":
        title = compact_text(fields.get("name") or fields.get("title"))
        issuer = compact_text(fields.get("issuer") or fields.get("organization"))
        date = format_date(fields.get("date") or fields.get("start"))
        return Entry(title, issuer, date, [], _bullets(item)) if title else None
    return None


def section_views(composition: dict) -> list[SectionView]:
    """Traduit les sections d'une composition en blocs neutres, dans l'ordre de la composition."""
    language = language_of(composition)
    views: list[SectionView] = []
    sections = composition.get("sections")
    for section in sections if isinstance(sections, list) else []:
        if not isinstance(section, dict):
            continue
        section_type = string_value(section.get("type"))
        if section_type not in CV_SECTION_TYPES:
            continue
        title = section_title(section_type, language)
        if section_type == "skills":
            lines: list[tuple[str, str]] = []
            grouped: list[tuple[str, list[str]]] = []
            groups = section.get("groups")
            for group in groups if isinstance(groups, list) else []:
                if not isinstance(group, dict):
                    continue
                skills = group.get("skills")
                texts = [compact_text(s.get("text")) for s in skills if isinstance(s, dict)] if isinstance(skills, list) else []
                texts = [text for text in texts if text]
                if texts:
                    lines.append((compact_text(group.get("label")), ", ".join(texts)))
                    grouped.append((compact_text(group.get("label")), texts))
            if lines:
                views.append(SectionView(section_type, title, lines=lines, groups=grouped))
            continue
        items = section.get("items")
        items = [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []
        if section_type == "language":
            parts = []
            pairs: list[tuple[str, str]] = []
            for item in items:
                fields = item.get("fields") if isinstance(item.get("fields"), dict) else {}
                name = compact_text(fields.get("name") or fields.get("title"))
                level = compact_text(fields.get("level"))
                if name:
                    parts.append(f"{name}{colon(language)}{level}" if level else name)
                    pairs.append((name, level))
            if parts:
                views.append(SectionView(section_type, title, lines=[("", " · ".join(parts))], items=pairs))
            continue
        entries = [entry for entry in (_entry(section_type, item, language) for item in items) if entry is not None]
        if entries:
            views.append(SectionView(section_type, title, entries=entries))
    return views


def identity_lines(identity: dict, language: str) -> tuple[str, list[str], list[str]]:
    """Nom, coordonnées (ville, e-mail, téléphone) et liens affichables.

    Le téléphone est précédé de « Tél. » : règle ATS, jamais de pictogramme seul.
    """
    name = compact_text(identity.get("full_name"))
    contacts: list[str] = []
    city = compact_text(identity.get("city"))
    if city:
        contacts.append(city)
    email = compact_text(identity.get("email"))
    if email:
        contacts.append(email)
    phone = compact_text(identity.get("phone"))
    if phone:
        contacts.append(f"{'Phone' if language == 'en' else 'Tél.'} {phone}")
    mobility = compact_text(identity.get("mobility"))  # « Mobilité : Nantes » (offre hors zone)
    if mobility:
        contacts.append(mobility)
    links: list[str] = []
    for link in identity.get("links") if isinstance(identity.get("links"), list) else []:
        if not isinstance(link, dict) or not compact_text(link.get("url")):
            continue
        label = compact_text(link.get("label"))
        url = display_url(compact_text(link.get("url")))
        links.append(f"{label}{colon(language)}{url}" if label else url)
    return name, contacts, links


def identity_parts(identity: dict, language: str) -> tuple[str, list[str]]:
    name, contacts, links = identity_lines(identity, language)
    return name, contacts + links


def letter_date(language: str, city: str, today: date | None = None) -> str:
    """Lieu et date de la lettre, au jour du rendu : « Paris, le 23 octobre 2026 »."""
    today = today or date.today()
    if language == "en":
        return f"{_MONTHS_EN[today.month - 1]} {today.day}, {today.year}"
    day = "1er" if today.day == 1 else str(today.day)
    text = f"le {day} {_MONTHS_FR[today.month - 1]} {today.year}"
    return f"{city}, {text}" if city else text[0].upper() + text[1:]


def letter_recipient(letter: dict) -> list[str]:
    """Lignes du destinataire, facultatives (clé « recipient » : liste de lignes)."""
    return _texts(letter.get("recipient"))


def document_title(composition: dict, name: str) -> str:
    if composition.get("kind") == "lettre":
        subject = compact_text(composition.get("subject"))
        return subject or ("Cover letter" if language_of(composition) == "en" else "Lettre de motivation")
    headline = compact_text(composition.get("headline"))
    return " — ".join(part for part in (name, headline) if part) or "CV"


def safe_base_name(base_name: str) -> str:
    if not isinstance(base_name, str):
        raise RenderError("Le nom de fichier doit être une chaîne de caractères.")
    name = base_name.strip()
    if not name or name in {".", ".."} or _INVALID_FILENAME.search(name) or name.endswith((".", " ")):
        raise RenderError("Le nom de fichier n'est pas portable sous Windows.")
    if name.split(".", 1)[0].upper() in _WINDOWS_RESERVED:
        raise RenderError("Le nom de fichier est réservé sous Windows.")
    if len(name) > 180:
        raise RenderError("Le nom de fichier est trop long.")
    return name


def ensure_output_dir(out_dir: Path) -> Path:
    try:
        directory = Path(out_dir)
        directory.mkdir(parents=True, exist_ok=True)
        if not directory.is_dir():
            raise OSError
        return directory
    except OSError as exc:
        raise RenderError("Le dossier de sortie ne peut pas être créé.") from exc


def atomic_write_files(files: dict[Path, bytes]) -> None:
    """Écrit chaque fichier dans un temporaire du même dossier, puis les met en place ensemble.

    Si l'écriture d'un fichier échoue, aucun fichier final n'est remplacé.
    """
    staged: list[tuple[Path, Path]] = []
    try:
        for destination, content in files.items():
            descriptor, name = tempfile.mkstemp(prefix=f".{destination.name}.", suffix=".tmp", dir=destination.parent)
            temporary = Path(name)
            staged.append((temporary, destination))
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
        for temporary, destination in staged:
            os.replace(temporary, destination)
    except OSError as exc:
        raise RenderError("Les fichiers du document ne peuvent pas être écrits.") from exc
    finally:
        for temporary, _ in staged:
            temporary.unlink(missing_ok=True)
