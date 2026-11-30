"""Corrections de relecture : reprise d'un onglet, garde d'envoi, enrichissement et zones."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from jobradar import ai, application_browser, application_flow, application_supervisor, db, pipeline, private_io
from jobradar.sources import ats


@pytest.fixture
def page():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        yield browser.new_page()
        browser.close()


def _filled(page, name: str) -> bool:
    snap = page.evaluate(application_supervisor.SNAPSHOT_JS, 80)
    return bool(next(item for item in snap["elements"] if item["name"] == name).get("filled"))


def test_une_valeur_par_defaut_ou_ecrite_par_le_robot_reste_corrigeable(page) -> None:
    page.set_content('<form><input name=tel value="+33 "><input name=site value="https://">'
                     '<input name=ville><input name=nom value="Dupont"></form>')
    page.locator("[name=ville]").fill("Pariss")
    page.locator("[name=ville]").evaluate(application_browser.MARK_ROBOT_FILL_JS)
    assert not _filled(page, "tel") and not _filled(page, "site")  # indicatif et préfixe du site
    assert not _filled(page, "ville")  # saisie précédente du robot : l'IA peut la corriger
    assert _filled(page, "nom")  # pré-rempli par le site depuis le CV : intouchable
    page.locator("[name=ville]").fill("Lyon")  # modifié par l'utilisateur après le robot
    assert _filled(page, "ville")


def test_un_cv_deja_joint_n_est_pas_redepose(page, tmp_path: Path) -> None:
    page.set_content('<div data-test="resume-preview">CV.pdf</div><button data-test="resume-delete">x</button>')
    assert application_browser._resume_already_attached(page)
    assert application_browser._upload_through_chooser(page, str(tmp_path / "cv.pdf")) is None  # rien cliqué
    page.set_content("<input type=file>")
    cv = tmp_path / "cv.pdf"
    cv.write_bytes(b"%PDF-1.4")
    assert not application_browser._resume_already_attached(page)
    page.locator("input[type=file]").set_input_files(str(cv))
    assert application_browser._resume_already_attached(page)


def test_hors_du_formulaire_postuler_n_est_pas_un_bouton_d_envoi(page) -> None:
    page.set_content("<header><button>Postuler</button></header><form></form>")
    assert application_browser._labelled_submit(page, application_browser.PAGE_SUBMIT_LABEL_RE) is None
    page.set_content("<form></form><footer><button>Envoyer</button></footer>")
    assert application_browser._labelled_submit(page, application_browser.PAGE_SUBMIT_LABEL_RE) is not None


def test_les_copies_dechiffrees_d_un_onglet_repris_sont_gardees(tmp_path: Path, monkeypatch) -> None:
    source = tmp_path / "CV.pdf"
    source.write_bytes(b"%PDF-1.4 chiffre")
    monkeypatch.setattr(private_io, "is_sealed", lambda _path: True)
    monkeypatch.setattr(private_io, "read_bytes", lambda path: Path(path).read_bytes())
    try:
        first = private_io.hold_plain_copies("tentative-test", {"cv": str(source)})
        again = private_io.hold_plain_copies("tentative-test", {"cv": str(source)})
        assert again == first and Path(first["cv"]).is_file()  # l'onglet ouvert lit toujours ce fichier
        other = tmp_path / "CV2.pdf"
        other.write_bytes(b"%PDF-1.4 autre")
        replaced = private_io.hold_plain_copies("tentative-test", {"cv": str(other)})
        assert replaced != first and not Path(first["cv"]).exists()  # autres documents : nouvelles copies
    finally:
        private_io.release_held("tentative-test")


def _attempt(make_offer) -> dict:
    application = db.create_application({"offer_id": make_offer()})
    document = db.create_document(application["id"], "cv", 1, {"kind": "cv"}, {}, {"readability": 100, "ready": True}, [])
    db.set_document_status(document["id"], "pret")
    return db.create_application_attempt(application["id"], mode="assisted", status="running",
                                         cv_document_id=document["id"],
                                         letter_document_id=None, target_url="https://exemple.test/offre",
                                         provider="generic")


def test_aucun_clic_d_etape_apres_un_arret_et_envoi_constate_malgre_l_arret(make_offer) -> None:
    attempt = _attempt(make_offer)
    db.ensure_attempt_running(attempt["id"])
    assert db.stop_application_attempt(attempt["id"], {"kind": "stopped_by_user"})
    with pytest.raises(db.Conflict):
        db.ensure_attempt_running(attempt["id"])
    # Le « Continuer » cliqué juste avant l'arrêt a envoyé la candidature : elle doit finir « envoyée ».
    db.record_submission_after_stop(attempt["id"])
    current = db.get_application_attempt(attempt["id"])
    assert current["status"] == "running" and current["submit_clicked_at_utc"]
    db.transition_application_attempt(attempt["id"], expected={"running"}, status="submitted")


def test_reponse_ia_refusee_renvoie_une_erreur_lisible(client, monkeypatch) -> None:
    def refused(*_a):
        raise ValueError("Message de motivation rejeté : trop court.")

    monkeypatch.setattr(application_flow, "suggest_answer", refused)
    response = client.post("/api/application-attempts/1/suggest", json={"selector": "#q"})
    assert response.status_code == 422 and "rejeté" in response.json()["detail"]


def test_zone_reconnue_par_mots_entiers() -> None:
    criteria = {"locations": [{"label": "Royaume-Uni"}]}
    assert ats._in_zone("London, UK", criteria) and ats._in_zone("Manchester, United Kingdom", criteria)
    assert not ats._in_zone("Milwaukee, WI", criteria) and not ats._in_zone("Dukes County", criteria)


def test_l_annonce_employeur_est_lue_depuis_le_lien_enregistre(search_id, monkeypatch) -> None:
    db.upsert_offer(search_id, {
        "title": "Stage SOC", "company": "Acme", "location": "Paris", "description": "Court.",
        "url": "https://www.linkedin.com/jobs/view/1", "source": "linkedin", "dedup_key": "k1",
        "links": [{"source": "linkedin", "url": "https://www.linkedin.com/jobs/view/1"},
                  {"source": "candidature directe", "url": "https://acme.example/jobs/1", "apply": True}]})
    read = []
    monkeypatch.setattr(pipeline, "fetch_direct_job_details",
                        lambda url: read.append(url) or {"description": "Mission SOC détaillée. " * 20})
    monkeypatch.setattr(pipeline, "polite_pause", lambda *_a: None)
    monkeypatch.setattr(pipeline, "_enrich_linkedin", lambda _o: pytest.fail("l'annonce employeur suffit"))
    monkeypatch.setattr(ai, "score_offers", lambda crit, batch, *a, **k: [])
    cfg = {"max_offers_scored_per_run": 10, "ai_provider": "codex", "scoring_batch_size": 4, "scoring_parallel": 1}
    pipeline._score(search_id, {"contract_types": ["stage"]}, cfg, {"scored": 0, "pending": 0, "errors": 0})
    assert read == ["https://acme.example/jobs/1"]
    (offer,) = db.list_offers(search_id)
    assert offer["description"].startswith("Mission SOC")
    assert [link["url"] for link in offer["links"]].count("https://acme.example/jobs/1") == 1
    assert json.dumps(offer["links"])  # liens restés lisibles
