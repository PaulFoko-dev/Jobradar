"""Indeed et LinkedIn via la bibliothèque python-jobspy (pages publiques, sans connexion)."""
import json
import logging
import math
import time

import httpx
from jobspy import scrape_jobs

from . import geo
from .common import HEADERS, html_to_text, polite_pause


def _job_postings(value):
    """Parcourt les formes JSON-LD usuelles (objet, liste et ``@graph``)."""
    if isinstance(value, list):
        for item in value:
            yield from _job_postings(item)
    elif isinstance(value, dict):
        kind = value.get("@type")
        if kind == "JobPosting" or isinstance(kind, list) and "JobPosting" in kind:
            yield value
        yield from _job_postings(value.get("@graph"))


def parse_structured_job(html: str, url: str) -> dict | None:
    """Extrait une annonce canonique seulement si la page déclare un ``JobPosting``.

    Cette condition empêche une page de connexion ou un formulaire de candidature de remplacer
    à tort les informations recueillies sur LinkedIn.
    """
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    for script in soup.select('script[type="application/ld+json"]'):
        try:
            values = _job_postings(json.loads(script.string or script.get_text()))
        except (json.JSONDecodeError, TypeError):
            continue
        for posting in values:
            organization = posting.get("hiringOrganization") or {}
            location = posting.get("jobLocation") or {}
            if isinstance(location, list):
                location = location[0] if location else {}
            address = location.get("address") or {} if isinstance(location, dict) else {}
            employment = posting.get("employmentType")
            description = html_to_text(posting.get("description"))
            if not description:
                continue
            return {
                "title": html_to_text(posting.get("title")) or None,
                "company": _plain(organization.get("name")) if isinstance(organization, dict) else None,
                "logo": _logo_url(organization.get("logo")) if isinstance(organization, dict) else None,
                "location": ", ".join(filter(None, (address.get("addressLocality"),
                                                       address.get("postalCode")))) or None,
                "contract": (", ".join(map(str, employment)) if isinstance(employment, list)
                             else _plain(employment)),
                "date_posted": str(posting.get("datePosted") or "")[:10] or None,
                "description": description,
                "url": url,
            }
    return None


def _plain(value) -> str | None:
    """Valeur JSON-LD stockable telle quelle : texte seulement, jamais un objet."""
    return (value.strip() or None) if isinstance(value, str) else None


def _logo_url(logo) -> str | None:
    """« logo » JSON-LD : adresse directe, ImageObject {"url": …} ou liste de l'un ou l'autre."""
    if isinstance(logo, list):
        logo = logo[0] if logo else None
    if isinstance(logo, dict):
        logo = logo.get("url") or logo.get("contentUrl")
    return _plain(logo)


def fetch_direct_job_details(url: str) -> dict | None:
    """Suit le lien « Postuler » et lit l'annonce employeur canonique, si elle est structurée."""
    r = httpx.get(url, headers=HEADERS, timeout=20, follow_redirects=True)
    if r.status_code != 200:
        return None
    return parse_structured_job(r.text, str(r.url))


def _str(v) -> str | None:
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return None
    s = str(v).strip()
    return s or None


def _zones(site: str, criteria: dict, log) -> list[dict]:
    """Zones interrogées sur ce site, chacune avec sa localisation et son pays traduits."""
    locations = criteria.get("locations", [])
    if site == "linkedin":
        return geo.linkedin_zones(locations)
    zones = []
    for loc in locations:
        country = geo.indeed_country(loc)
        if not country:
            log(f"{site} : pas de site Indeed pour {loc['label']}, zone ignorée")
            continue
        # Indeed cherche dans tout le pays quand la ville est vide.
        location = loc["search_term"] if geo.is_france(loc) else (geo.city_of(loc) or "")
        zones.append(dict(loc, indeed_country=country, indeed_location=location))
    return zones


BLOCK_PAUSE_S = 60


class _BlockWatch(logging.Handler):
    """Repère le refus « 429 » que JobSpy journalise sans lever d'erreur (il renvoie alors 0 offre)."""

    def __init__(self):
        super().__init__(logging.ERROR)
        self.blocked = False

    def emit(self, record):
        if "429" in record.getMessage():
            self.blocked = True


def collect(site: str, criteria: dict, cfg: dict, known_urls: set, log) -> list[dict]:
    days = int(criteria.get("posted_within_days") or 30)
    base = int(cfg["results_per_query"])
    out = []
    watch = _BlockWatch()
    jobspy_logger = logging.getLogger(f"jobspy.{site}")
    jobspy_logger.addHandler(watch)
    try:
        for loc in _zones(site, criteria, log):
            # Une zone regroupant plusieurs pays mérite plus de résultats qu'une ville.
            wanted = base * min(4, loc["grouped"]) if loc.get("grouped") else base
            for q in geo.queries_for(loc, criteria.get("search_queries", [])):
                rows = _scrape_watched(site, q, loc, wanted, days, log, watch)
                if rows == "stop":
                    log(f"{site} : le site bloque toujours les requêtes (429), arrêt de {site} pour cette "
                        "exécution ; les autres sources continuent")
                    return out
                out += _saturate(site, q, loc, wanted, days, log, rows)
    finally:
        jobspy_logger.removeHandler(watch)
    return out


def _scrape_watched(site, q, loc, wanted, days, log, watch):
    """Une requête ; en cas de blocage, une pause puis un seul nouvel essai. « stop » si le blocage persiste."""
    for attempt in (1, 2):
        watch.blocked = False
        rows = _scrape(site, q, loc, wanted, days, log)
        if not watch.blocked:
            return rows
        if attempt == 1:
            log(f"{site} « {q} » @ {loc['label']} : bloqué par le site (429), pause de {BLOCK_PAUSE_S} s")
            time.sleep(BLOCK_PAUSE_S)
    return "stop"


def _saturate(site, q, loc, wanted, days, log, rows) -> list[dict]:
    """Offres d'une requête ; sur Indeed, une requête tronquée au plafond est relancée plus loin."""
    if rows is None:
        return []
    saturated = False
    if site == "indeed" and len(rows) >= wanted:
        more = _scrape(site, q, loc, wanted * 3, days, log)
        if more is not None and len(more) > len(rows):
            rows, saturated = more, True
    log(f"{site} « {q} » @ {loc['label']} : {len(rows)} offres" + (" (recherche élargie)" if saturated else ""))
    polite_pause()
    return rows


def _scrape(site: str, q: str, loc: dict, wanted: int, days: int, log) -> list[dict] | None:
    kind_city = loc.get("kind") == "city"
    try:
        df = scrape_jobs(
            site_name=[site],
            search_term=q,
            location=loc["linkedin_location"] if site == "linkedin" else loc["indeed_location"],
            distance=max(10, round(int(loc.get("radius_km") or 0) * 0.62)) if kind_city else 50,
            results_wanted=wanted,
            country_indeed=loc.get("indeed_country") or "France",
            hours_old=days * 24,
            description_format="markdown",
            verbose=0,
        )
    except Exception as e:  # le site peut bloquer ou changer de format
        log(f"{site} « {q} » @ {loc['label']} : erreur {type(e).__name__}: {str(e)[:120]}")
        polite_pause()
        return None
    rows = []
    for _, r in df.iterrows():
        url = _str(r.get("job_url"))
        title = _str(r.get("title"))
        if not url or not title:
            continue
        rows.append({
            "title": title,
            "company": _str(r.get("company")),
            "location": _str(r.get("location")),
            "contract": _str(r.get("job_type")),
            "date_posted": _str(r.get("date_posted")),
            "description": _str(r.get("description")) or "",
            "url": url,
            "apply_url": _str(r.get("job_url_direct")),
            "logo": _str(r.get("company_logo")),
            "source": site,
        })
    return rows


def fetch_linkedin_details(url: str) -> tuple[str, str | None]:
    """LinkedIn ne renvoie ni description ni logo dans la recherche : on les lit sur l'API invité."""
    job_id = url.rstrip("/").split("/")[-1].split("?")[0]
    r = httpx.get(
        f"https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{job_id}",
        headers=HEADERS, timeout=20, follow_redirects=True,
    )
    if r.status_code != 200:
        return "", None
    from bs4 import BeautifulSoup

    s = BeautifulSoup(r.text, "html.parser")
    node = s.select_one(".show-more-less-html__markup") or s.select_one(".description__text")
    criteria = " | ".join(li.get_text(" ", strip=True) for li in s.select(".description__job-criteria-item"))
    text = html_to_text(str(node)) if node else ""
    img = s.select_one("img.artdeco-entity-image, .top-card-layout__entity-image-container img")
    logo = img and (img.get("data-delayed-url") or img.get("src"))
    return (text + ("\n\n" + criteria if criteria else "")).strip(), (logo if logo and logo.startswith("http") else None)
