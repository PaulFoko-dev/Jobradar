"""Pays d'une zone de recherche, et adaptation des zones et requêtes à chaque site.

Les zones sont rédigées en français par l'IA (« Allemagne », « Berlin, Allemagne »). Les sites
étrangers ne les comprennent pas : LinkedIn renvoie alors des offres américaines pour « Allemagne »,
Indeed (réglé sur la France) n'en renvoie aucune. Ce module traduit les zones pour chaque site.
"""
import re

from .common import norm

# code ISO -> (noms reconnus, nom anglais compris par LinkedIn, pays Indeed de JobSpy)
COUNTRIES: dict[str, tuple[tuple[str, ...], str, str | None]] = {
    "fr": (("france", "france entiere", "france pays entier", "france national"), "France", "France"),
    "de": (("allemagne", "germany", "deutschland"), "Germany", "Germany"),
    "nl": (("pays bas", "netherlands", "nederland", "hollande"), "Netherlands", "Netherlands"),
    "be": (("belgique", "belgium", "belgie"), "Belgium", "Belgium"),
    "lu": (("luxembourg",), "Luxembourg", "Luxembourg"),
    "es": (("espagne", "spain", "espana"), "Spain", "Spain"),
    "pt": (("portugal",), "Portugal", "Portugal"),
    "it": (("italie", "italy", "italia"), "Italy", "Italy"),
    "ie": (("irlande", "ireland"), "Ireland", "Ireland"),
    "pl": (("pologne", "poland", "polska"), "Poland", "Poland"),
    "cz": (("republique tcheque", "tchequie", "czech republic", "czechia"), "Czechia", "Czech Republic"),
    "at": (("autriche", "austria", "osterreich"), "Austria", "Austria"),
    "se": (("suede", "sweden", "sverige"), "Sweden", "Sweden"),
    "dk": (("danemark", "denmark"), "Denmark", "Denmark"),
    "fi": (("finlande", "finland"), "Finland", "Finland"),
    "hu": (("hongrie", "hungary"), "Hungary", "Hungary"),
    "ro": (("roumanie", "romania"), "Romania", "Romania"),
    "gr": (("grece", "greece"), "Greece", "Greece"),
    "bg": (("bulgarie", "bulgaria"), "Bulgaria", None),
    "hr": (("croatie", "croatia"), "Croatia", None),
    "sk": (("slovaquie", "slovakia"), "Slovakia", None),
    "si": (("slovenie", "slovenia"), "Slovenia", None),
    "lt": (("lituanie", "lithuania"), "Lithuania", None),
    "lv": (("lettonie", "latvia"), "Latvia", None),
    "ee": (("estonie", "estonia"), "Estonia", None),
    "mt": (("malte", "malta"), "Malta", None),
    "cy": (("chypre", "cyprus"), "Cyprus", None),
    "ch": (("suisse", "switzerland", "schweiz"), "Switzerland", "Switzerland"),
    "gb": (("royaume uni", "united kingdom", "angleterre", "uk"), "United Kingdom", "UK"),
    "no": (("norvege", "norway"), "Norway", "Norway"),
}
EU = {"fr", "de", "nl", "be", "lu", "es", "pt", "it", "ie", "pl", "cz", "at", "se", "dk", "fi", "hu", "ro", "gr",
      "bg", "hr", "sk", "si", "lt", "lv", "ee", "mt", "cy"}
FRENCH_SPEAKING = {"fr", "be", "lu", "ch"}
_BY_NAME = {name: code for code, (names, _, _) in COUNTRIES.items() for name in names}
# Une seule requête LinkedIn « European Union » remplace une liste de pays au-delà de ce nombre.
GROUP_MIN_COUNTRIES = 3

_FRENCH_WORDS = re.compile(
    r"\b(stage|stagiaire|alternance|alternant|apprenti|ingenieur|analyste|securite|reseaux?|administrateur|"
    r"technicien|systemes|informatique|auditeur|consultant|cybersecurite|virtualisation|donnees|developpeur)\b")


def country_of(loc: dict) -> str:
    """Code ISO du pays d'une zone ; « fr » pour une ville sans pays précisé (cas historique)."""
    for text in (loc.get("label"), loc.get("search_term")):
        parts = [norm(p) for p in str(text or "").split(",")]
        for part in reversed(parts):
            cleaned = re.sub(r"\b(pays entier|national|entiere?)\b", "", part).strip()
            if part in _BY_NAME or cleaned in _BY_NAME:
                return _BY_NAME.get(part) or _BY_NAME[cleaned]
    return "fr"


def is_france(loc: dict) -> bool:
    return country_of(loc) == "fr"


def city_of(loc: dict) -> str | None:
    """« Berlin » pour « Berlin, Allemagne » ; None pour une zone qui couvre tout un pays."""
    if loc.get("kind") == "country":
        return None
    first = str(loc.get("search_term") or loc.get("label") or "").split(",")[0].strip()
    return None if norm(first) in _BY_NAME else first or None


def english_location(loc: dict) -> str:
    """Zone comprise par LinkedIn : « Berlin, Germany », « Germany »."""
    code = country_of(loc)
    city = city_of(loc)
    if code == "fr" and city:
        return loc.get("search_term") or city  # comportement historique pour la France
    country = COUNTRIES[code][1]
    return f"{city}, {country}" if city else country


def indeed_country(loc: dict) -> str | None:
    """Pays Indeed de la zone, None si Indeed n'existe pas dans ce pays."""
    return COUNTRIES[country_of(loc)][2]


def is_french_query(query: str) -> bool:
    return bool(_FRENCH_WORDS.search(norm(query)))


def queries_for(loc: dict, queries: list[str]) -> list[str]:
    """Hors des pays francophones, seules les requêtes en anglais ont une chance de trouver des offres."""
    if not loc.get("grouped") and country_of(loc) in FRENCH_SPEAKING:
        return queries
    english = [q for q in queries if not is_french_query(q)]
    return english or queries


def linkedin_zones(locations: list[dict]) -> list[dict]:
    """Zones LinkedIn : les pays de l'UE hors France sont regroupés en une zone « European Union ».

    Interroger LinkedIn pays par pays multiplie les requêtes (et les blocages 429) pour des
    résultats qui se recoupent ; une recherche à l'échelle de l'UE couvre les mêmes offres.
    """
    abroad = [loc for loc in locations
              if loc.get("kind") == "country" and country_of(loc) in EU and country_of(loc) != "fr"]
    if len(abroad) < GROUP_MIN_COUNTRIES:
        return [dict(loc, linkedin_location=english_location(loc)) for loc in locations]
    kept = [dict(loc, linkedin_location=english_location(loc)) for loc in locations if loc not in abroad]
    return kept + [{"label": f"Union européenne ({len(abroad)} pays)", "search_term": "European Union",
                    "kind": "country", "radius_km": 0, "linkedin_location": "European Union",
                    "grouped": len(abroad)}]
