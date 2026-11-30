import json

from jobradar import pipeline
from jobradar.sources.jobspy_src import parse_structured_job


def _job_page(**overrides) -> str:
    posting = {
        "@context": "https://schema.org",
        "@type": "JobPosting",
        "title": "Stage Consultant cybersécurité",
        "hiringOrganization": {"@type": "Organization", "name": "Sia"},
        "description": "<p>Rejoignez l'&eacute;quipe cybersécurité de Sia.</p>",
        "employmentType": "INTERN",
        **overrides,
    }
    return f'<script type="application/ld+json">{json.dumps(posting)}</script>'


def test_parse_annonce_canonique_du_site_employeur() -> None:
    offer = parse_structured_job(_job_page(), "https://careers.sia-partners.com/job/42")

    assert offer["company"] == "Sia"
    assert offer["title"] == "Stage Consultant cybersécurité"
    assert "Rejoignez l'&eacute;quipe" not in offer["description"]
    assert "Sia" in offer["description"]


def test_page_de_candidature_non_structuree_necrase_rien() -> None:
    assert parse_structured_job("<h1>Postuler</h1><form></form>", "https://example.test/apply") is None


def test_linkedin_est_corrige_par_la_page_ouverte_au_clic_sur_postuler(monkeypatch) -> None:
    linkedin = {
        "title": "Stage cybersécurité", "company": "PPT Consulting",
        "description": "Description de l'intermédiaire", "location": "Paris", "contract": "Stage",
        "url": "https://www.linkedin.com/jobs/view/123", "apply_url": "https://tracking.test/apply/123",
    }
    canonical = parse_structured_job(_job_page(), "https://careers.sia-partners.com/job/42")
    monkeypatch.setattr(pipeline, "fetch_direct_job_details", lambda _url: canonical)

    assert pipeline._enrich_direct_application(linkedin) is True
    assert linkedin["company"] == "Sia"
    assert linkedin["description"] == "Rejoignez l'équipe cybersécurité de Sia."
    assert linkedin["apply_url"] == "https://careers.sia-partners.com/job/42"


def test_logo_image_object_devient_une_adresse_stockable() -> None:
    page = _job_page(hiringOrganization={"@type": "Organization", "name": "Sia",
                                         "logo": {"@type": "ImageObject", "url": "https://sia.test/logo.png"}},
                     employmentType=["INTERN", "FULL_TIME"])
    offer = parse_structured_job(page, "https://careers.sia-partners.com/job/42")

    assert offer["logo"] == "https://sia.test/logo.png"
    assert offer["contract"] == "INTERN, FULL_TIME"
    assert parse_structured_job(_job_page(hiringOrganization={"name": {"x": 1}, "logo": 42}),
                                "https://x.test")["logo"] is None
