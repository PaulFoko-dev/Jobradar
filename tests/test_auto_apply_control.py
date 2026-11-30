"""Auto-candidature pilotée par l'utilisateur : arrêter à tout moment, archiver pour ne plus l'afficher."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from jobradar import application_flow, application_queue, db, preparation, tailoring

ROOT = Path(__file__).parents[1]


@pytest.fixture
def quiet(monkeypatch):
    """Rien ne démarre seul : chaque test fait avancer la file explicitement."""
    monkeypatch.setattr(preparation, "wake", lambda: None)
    monkeypatch.setattr(application_queue, "wake", lambda: None)


def _auto(make_offer, *, attempt_status: str | None = None, clicked: bool = False) -> tuple[dict, dict | None]:
    application = db.create_application({"offer_id": make_offer()})
    job = db.create_preparation_job(application["id"], origin="auto", params={})
    if attempt_status is None:
        return job, None
    document = db.create_document(application["id"], "cv", 1, {"kind": "cv"}, {},
                                  {"readability": 100, "ready": True}, [])
    db.set_document_status(document["id"], "pret")
    attempt = db.create_application_attempt(application["id"], mode="assisted", status="running",
                                            cv_document_id=document["id"], letter_document_id=None,
                                            target_url="https://exemple.test/offre", provider="generic")
    if clicked:
        db.mark_submit_clicked(attempt["id"])
    if attempt_status != "running":
        db.transition_application_attempt(attempt["id"], expected={"running"}, status=attempt_status,
                                          intervention={"kind": "no_progress", "message": "Bloquée"})
    job = db.update_preparation_job(job["id"], status="done", step="queued_for_submission", attempt_id=attempt["id"])
    return job, db.get_application_attempt(attempt["id"])


def _item(client, job_id: int) -> dict:
    return next(item for item in client.get("/api/auto-apply").json()["recent"] if item["id"] == job_id)


def test_arret_d_une_preparation_en_attente_elle_ne_demarre_jamais(client, make_offer, quiet, monkeypatch):
    monkeypatch.setattr(tailoring, "prepare", lambda *a, **k: pytest.fail("aucune rédaction après l'arrêt"))
    job, _ = _auto(make_offer)
    assert _item(client, job["id"])["stoppable"]

    response = client.post(f"/api/auto-apply/jobs/{job['id']}/stop")

    assert response.status_code == 200, response.text
    assert preparation.run_pending() == 0
    stopped = db.get_preparation_job(job["id"])
    assert (stopped["status"], stopped["step"]) == ("done", "stopped") and stopped["stopped_at_utc"]
    item = _item(client, job["id"])
    assert item["stopped"] and not item["stoppable"] and not item["resumable"]
    events = client.get(f"/api/auto-apply/jobs/{job['id']}/activity").json()["events"]
    assert "Arrêtée par toi" in [event["label"] for event in events]


def test_arret_pendant_la_redaction_rien_n_est_lance(make_offer, quiet, monkeypatch):
    """L'appel IA en cours ne s'interrompt pas, mais l'envoi n'est jamais lancé ensuite."""
    job, _ = _auto(make_offer)
    started = []

    def prepare(application_id, **_):
        preparation.stop(job["id"])  # clic sur « Arrêter » pendant la rédaction
        return {"session": "00000000-0000-4000-8000-000000000001", "composition": {}, "letter": {}, "questions": {}}

    monkeypatch.setattr(tailoring, "prepare", prepare)
    monkeypatch.setattr(application_flow, "start", lambda *a, **k: started.append(a) or {"attempt": {"id": 1}})
    monkeypatch.setattr(preparation, "_ready_documents", lambda *a: pytest.fail("aucun document finalisé"))

    assert preparation.run_pending() == 1
    assert started == []
    final = db.get_preparation_job(job["id"])
    assert (final["status"], final["step"]) == ("done", "stopped")


def test_arret_d_un_envoi_en_file_ou_en_cours_le_robot_ne_peut_plus_cliquer(client, make_offer, quiet):
    queued_job, _ = _auto(make_offer, attempt_status="needs_user")
    db.transition_application_attempt(queued_job["attempt_id"], expected={"needs_user"}, status="queued")
    running_job, running = _auto(make_offer, attempt_status="running")

    for job in (queued_job, running_job):
        assert client.post(f"/api/auto-apply/jobs/{job['id']}/stop").status_code == 200
        attempt = db.get_application_attempt(job["attempt_id"])
        assert attempt["status"] == "cancelled" and attempt["intervention"]["kind"] == "stopped_by_user"
    with pytest.raises(db.Conflict):
        db.mark_submit_clicked(running["id"])  # le fil du navigateur s'arrête avant « Envoyer »
    assert db.claim_next_application_attempt() is None
    assert client.post("/api/auto-apply/retry").json() == {"retried": 0}


def test_arret_refuse_une_fois_l_envoi_clique(client, make_offer, quiet):
    job, attempt = _auto(make_offer, attempt_status="running", clicked=True)
    assert not _item(client, job["id"])["stoppable"]

    response = client.post(f"/api/auto-apply/jobs/{job['id']}/stop")

    assert response.status_code == 409 and "Envoyer" in response.json()["detail"]
    assert db.get_application_attempt(attempt["id"])["status"] == "running"
    assert db.get_preparation_job(job["id"])["stopped_at_utc"] is None


def test_arret_d_une_candidature_a_finir_la_sort_de_tout_reprendre(client, make_offer, quiet):
    job, attempt = _auto(make_offer, attempt_status="needs_user")
    assert _item(client, job["id"])["resumable"]

    client.post(f"/api/auto-apply/jobs/{job['id']}/stop")

    assert client.post("/api/auto-apply/retry").json() == {"retried": 0}
    assert client.post(f"/api/application-attempts/{attempt['id']}/retry").status_code == 409


def test_preparation_echouee_arretee_n_est_plus_relancable(client, make_offer, quiet):
    job, _ = _auto(make_offer)
    db.update_preparation_job(job["id"], status="failed", error="Quota IA")
    client.post(f"/api/auto-apply/jobs/{job['id']}/stop")

    assert not _item(client, job["id"])["resumable"]
    assert client.post(f"/api/auto-apply/jobs/{job['id']}/retry").status_code == 409


def test_archiver_masque_arrete_si_besoin_et_se_defait(client, make_offer, quiet):
    done_job, _ = _auto(make_offer)
    db.update_preparation_job(done_job["id"], status="done", step="manual")
    active_job, _ = _auto(make_offer, attempt_status="running")

    for job in (done_job, active_job):
        response = client.post(f"/api/auto-apply/jobs/{job['id']}/archive")
        assert response.status_code == 200 and response.json()["archived"]
    assert db.get_application_attempt(active_job["attempt_id"])["status"] == "cancelled"  # rien ne part en cachette
    assert not db.get_preparation_job(done_job["id"])["stopped_at_utc"]  # terminée : rien à arrêter
    assert _item(client, done_job["id"])["archived"]

    response = client.post(f"/api/auto-apply/jobs/{done_job['id']}/unarchive")
    assert response.status_code == 200 and not response.json()["archived"]
    assert not _item(client, done_job["id"])["archived"]


def test_archiver_une_candidature_envoyee_ne_change_pas_l_envoi(client, make_offer, quiet):
    job, attempt = _auto(make_offer, attempt_status="running", clicked=True)
    db.transition_application_attempt(attempt["id"], expected={"running"}, status="submitted")

    assert client.post(f"/api/auto-apply/jobs/{job['id']}/archive").status_code == 200
    assert db.get_application_attempt(attempt["id"])["status"] == "submitted"
    assert _item(client, job["id"])["archived"]


def test_redemarrage_clot_une_preparation_arretee_au_lieu_de_la_relancer(make_offer, quiet):
    stopped, _ = _auto(make_offer)
    other, _ = _auto(make_offer)
    for job in (stopped, other):
        db.claim_next_preparation_job()
    preparation.stop(stopped["id"])  # en cours : l'arrêt attend la fin de l'étape… puis JobRadar est coupé

    assert db.recover_preparation_jobs() == 1
    assert db.get_preparation_job(stopped["id"])["step"] == "stopped"
    assert db.get_preparation_job(other["id"])["status"] == "queued"


def test_routes_inconnues_ou_manuelles(client, make_offer):
    application = db.create_application({"offer_id": make_offer()})
    manual = db.create_preparation_job(application["id"], origin="manual", params={})
    assert client.post(f"/api/auto-apply/jobs/{manual['id']}/stop").status_code == 404
    assert client.post("/api/auto-apply/jobs/999999/archive").status_code == 404


# ---------------------------------------------------------------- page


def _run_page_logic(jobs: list[dict], filter_value: str) -> list[int]:
    node = shutil.which("node")
    if not node:
        pytest.skip("node absent")
    script = (ROOT / "jobradar/static/app.js").read_text(encoding="utf-8")
    group = re.search(r"function autoApplyGroup\(.*?\n}\n", script, re.S).group(0)
    rule = re.search(r"\(filter === \"all\" \? .*?=== filter\)", script).group(0)
    program = f"""
      {group}
      const filter = {json.dumps(filter_value)};
      const jobs = {json.dumps(jobs)};
      console.log(JSON.stringify(jobs.filter(job => {rule}).map(job => job.id)));
    """
    return json.loads(subprocess.run([node, "-e", program], capture_output=True, text=True, check=True).stdout)


def test_page_masque_les_archivees_et_regroupe_les_arretees() -> None:
    jobs = [{"id": 1, "status": "queued"}, {"id": 2, "status": "done", "stopped": True},
            {"id": 3, "status": "done", "archived": True, "stopped": True},
            {"id": 4, "status": "done", "attempt": {"status": "submitted"}, "archived": True}]
    assert _run_page_logic(jobs, "all") == [1, 2]
    assert _run_page_logic(jobs, "stopped") == [2]
    assert _run_page_logic(jobs, "archived") == [3, 4]
    assert _run_page_logic(jobs, "running") == [1]

    index = (ROOT / "jobradar/static/index.html").read_text(encoding="utf-8")
    page = (ROOT / "jobradar/static/app.js").read_text(encoding="utf-8")
    assert '<button data-v="stopped">Arrêtées</button><button data-v="archived">Archivées</button>' in index
    assert "data-aa-stop" in page and "data-aa-archive" in page and "data-aa-unarchive" in page
