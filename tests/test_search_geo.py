"""Traduction des zones de recherche pour les sites étrangers."""
from jobradar.sources import geo, jobspy_src


def zone(label, kind="country", search_term=None):
    return {"label": label, "search_term": search_term or label, "kind": kind, "radius_km": 0}


def test_country_detection_from_french_labels():
    assert geo.country_of(zone("Allemagne")) == "de"
    assert geo.country_of(zone("France (pays entier)", search_term="France")) == "fr"
    assert geo.country_of(zone("République tchèque")) == "cz"
    assert geo.country_of(zone("Berlin, Allemagne", "city")) == "de"
    assert geo.country_of(zone("Meaux et alentours", "city", "Meaux")) == "fr"


def test_locations_are_translated_for_linkedin_and_indeed():
    berlin = zone("Berlin, Allemagne", "city")
    assert geo.english_location(berlin) == "Berlin, Germany"
    assert geo.english_location(zone("Pays-Bas")) == "Netherlands"
    assert geo.english_location(zone("Meaux et alentours", "city", "Meaux")) == "Meaux"
    assert geo.indeed_country(zone("Pays-Bas")) == "Netherlands"
    assert geo.indeed_country(zone("Estonie")) is None


def test_linkedin_groups_eu_countries_into_one_zone():
    zones = geo.linkedin_zones([zone("France"), zone("Allemagne"), zone("Espagne"), zone("Italie"),
                                zone("Berlin, Allemagne", "city")])
    labels = [z["linkedin_location"] for z in zones]
    assert labels == ["France", "Berlin, Germany", "European Union"]
    assert zones[-1]["grouped"] == 3


def test_linkedin_keeps_countries_when_few():
    zones = geo.linkedin_zones([zone("France"), zone("Allemagne")])
    assert [z["linkedin_location"] for z in zones] == ["France", "Germany"]


def test_only_english_queries_abroad():
    queries = ["stage cybersécurité", "stage analyste SOC", "cybersecurity internship", "SOC analyst internship"]
    assert geo.queries_for(zone("Allemagne"), queries) == ["cybersecurity internship", "SOC analyst internship"]
    assert geo.queries_for(zone("Belgique"), queries) == queries
    assert geo.queries_for(zone("Allemagne"), ["stage cybersécurité"]) == ["stage cybersécurité"]
    assert not geo.is_french_query("pentest")
    assert geo.is_french_query("cybersécurité")


def test_indeed_skips_countries_without_indeed(monkeypatch):
    logs = []
    zones = jobspy_src._zones("indeed", {"locations": [zone("France"), zone("Allemagne"), zone("Estonie"),
                                                       zone("Berlin, Allemagne", "city")]}, logs.append)
    assert [(z["indeed_country"], z["indeed_location"]) for z in zones] == [
        ("France", "France"), ("Germany", ""), ("Germany", "Berlin")]
    assert any("Estonie" in line for line in logs)


def test_saturated_indeed_query_fetches_more(monkeypatch):
    calls = []

    def fake_scrape(site, q, loc, wanted, days, log):
        calls.append(wanted)
        return [{"url": f"u{i}"} for i in range(min(wanted, 60))]

    monkeypatch.setattr(jobspy_src, "_scrape", fake_scrape)
    monkeypatch.setattr(jobspy_src, "polite_pause", lambda *a: None)
    out = jobspy_src.collect("indeed", {"locations": [zone("France")], "search_queries": ["stage SOC"]},
                             {"results_per_query": 25}, set(), lambda m: None)
    assert calls == [25, 75] and len(out) == 60


def test_blocked_linkedin_pauses_once_then_stops(monkeypatch):
    import logging
    calls, logs = [], []

    def blocked_scrape(site, q, loc, wanted, days, log):
        calls.append(q)
        logging.getLogger("jobspy.linkedin").error("response status code 429 (blocked: use a proxy)")
        return []

    monkeypatch.setattr(jobspy_src, "_scrape", blocked_scrape)
    monkeypatch.setattr(jobspy_src, "polite_pause", lambda *a: None)
    monkeypatch.setattr(jobspy_src.time, "sleep", lambda s: None)
    crit = {"locations": [zone("France")], "search_queries": ["stage SOC", "stage pentest", "stage CERT"]}
    assert jobspy_src.collect("linkedin", crit, {"results_per_query": 25}, set(), logs.append) == []
    assert calls == ["stage SOC", "stage SOC"]  # un nouvel essai, puis arrêt : les autres requêtes ne partent pas
    assert any("arrêt de linkedin" in line for line in logs)


def test_linkedin_recovers_after_one_block(monkeypatch):
    import logging
    calls = []

    def flaky_scrape(site, q, loc, wanted, days, log):
        calls.append(q)
        if len(calls) == 1:
            logging.getLogger("jobspy.linkedin").error("response status code 429")
            return []
        return [{"url": q}]

    monkeypatch.setattr(jobspy_src, "_scrape", flaky_scrape)
    monkeypatch.setattr(jobspy_src, "polite_pause", lambda *a: None)
    monkeypatch.setattr(jobspy_src.time, "sleep", lambda s: None)
    crit = {"locations": [zone("France")], "search_queries": ["stage SOC", "stage pentest"]}
    out = jobspy_src.collect("linkedin", crit, {"results_per_query": 25}, set(), lambda m: None)
    assert [o["url"] for o in out] == ["stage SOC", "stage pentest"]


def test_company_careers_zone_filter_understands_foreign_locations():
    from jobradar.sources import ats
    crit = {"locations": [zone("France"), zone("Allemagne"), zone("Amsterdam, Pays-Bas", "city")]}
    assert ats._in_zone("Berlin, Germany", crit)
    assert ats._in_zone("München, Deutschland", crit)
    assert ats._in_zone("Amsterdam, Netherlands", crit)
    assert ats._in_zone("Lyon, France", crit)
    assert not ats._in_zone("Austin, TX, United States", crit)
