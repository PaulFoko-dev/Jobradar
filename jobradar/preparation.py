"""Préparations CV/lettre exécutées côté serveur, et chaîne d'auto-candidature.

Une préparation est une tâche durable (table ``preparation_jobs``) traitée par un fil unique : la page qui
l'a demandée peut être fermée, le résultat reste en base et dans la session d'adaptation, et la page le
reprend à sa réouverture. Une tâche interrompue par un arrêt repart au démarrage suivant.

L'auto-candidature réutilise la même file (origine ``auto``) : préparation sans questions, rendu, contrôle
ATS, « prêt à envoyer », puis envoi assisté sans relecture. Chaque étape garde ses propres garde-fous ;
la moindre difficulté arrête la chaîne pour cette offre et produit une notification, sans nouvel essai.
"""
from __future__ import annotations

import json
import logging
import queue
import threading
import time
from collections.abc import Callable
from datetime import datetime, timezone
from datetime import time as day_time

from . import application_flow, archive, db, private_io, tailoring, workflow
from .config import settings

LOGGER = logging.getLogger(__name__)
Handler = Callable[[dict], None]
AUTO_MIN_READABILITY = 95
_SCHEDULE_LOCK = threading.Lock()
# Tenu pendant le lancement de l'envoi et pendant un arrêt : un arrêt ne peut pas se glisser entre la
# vérification « arrêtée ? » et la création de la tentative d'envoi.
_STOP_LOCK = threading.Lock()


class AutoStop(RuntimeError):
    """Arrêt volontaire de la chaîne automatique (le message est montré à l'utilisateur)."""


# ---------------------------------------------------------------- lancement et lecture


def start_manual(application_id: int, params: dict) -> dict:
    """Préparation demandée depuis la page : répond tout de suite, le travail continue sans elle."""
    tailoring.check_preparation(application_id, **params)
    job = db.create_preparation_job(application_id, origin="manual", params=params)
    wake()
    return view(job)


def view(job: dict | None) -> dict | None:
    """Tâche telle que la page la reçoit ; en ``done``, le résultat reflète la session enregistrée."""
    if job is None:
        return None
    out = {key: job.get(key) for key in ("id", "application_id", "origin", "status", "step", "error",
                                         "created_at_utc", "started_at_utc", "finished_at_utc", "consumed_at_utc",
                                         "attempt_id", "stopped_at_utc", "archived_at_utc")}
    for key in ("title", "company"):
        if key in job:
            out[key] = job[key]
    out["result"] = None
    if job["status"] == "done" and job["result"] is not None:
        out["result"] = dict(job["result"])
        try:
            session = tailoring.load_session(job["session_id"], job["application_id"])
            out["result"].update({key: session.get(key) for key in ("composition", "letter", "questions")})
            out["result"].update({key: session[key] for key in ("evidence", "explanation") if key in session})
        except (FileNotFoundError, tailoring.CompositionError):
            pass  # session effacée : le résultat d'origine reste affichable
    return out


def latest(application_id: int) -> dict | None:
    return view(db.latest_preparation_job(application_id))


# ---------------------------------------------------------------- exécution


def _run_manual(job: dict) -> None:
    result = tailoring.prepare(job["application_id"], **job["params"])
    db.update_preparation_job(job["id"], status="done", step="prepared", session_id=result["session"],
                              result=result)


def _ready_documents(job: dict, result: dict) -> dict[str, int]:
    """Rend, contrôle et marque prêts les documents ; arrête la chaîne si l'un n'est pas irréprochable."""
    db.update_preparation_job(job["id"], step="render")
    rendered = tailoring.render_documents(job["application_id"], result["composition"], result["letter"])
    ids = {}
    for document in rendered["documents"]:
        ats = document.get("ats") or {}
        if not ats.get("ready") or float(ats.get("readability", 0)) < AUTO_MIN_READABILITY:
            raise AutoStop(f"Le contrôle ATS du document « {document['kind']} » est sous "
                           f"{AUTO_MIN_READABILITY} % : relis-le avant tout envoi.")
        tailoring.mark_ready(document["id"])  # refuse aussi un document périmé
        ids[document["kind"]] = document["id"]
    return ids


def _offer_removed_before_preparation(application_id: int) -> bool:
    """Vérification légère de l'annonce avant de rédiger CV et lettre ; un doute laisse la préparation se faire."""
    from . import capture  # import local : module lourd (navigateur), inutile aux préparations manuelles

    application = db.get_application(application_id)
    url = application.get("url") or ""
    if application.get("offer_online") is False or (url and capture.is_offer_online(url) is False):
        db.set_archive_fields(application_id, {
            "offer_online": 0, "offer_checked_at_utc": db.utc_iso(db.utcnow(), "offer_checked_at")})
        return True
    return False


def _halted(job: dict) -> bool:
    """Arrêt demandé par l'utilisateur pendant la préparation : la tâche est close avant l'étape suivante."""
    if not db.get_preparation_job(job["id"]).get("stopped_at_utc"):
        return False
    db.update_preparation_job(job["id"], status="done", step="stopped")
    return True


def _run_auto(job: dict) -> None:
    application_id = job["application_id"]
    params = job["params"]
    if _halted(job):
        return
    if application_flow.already_applied_elsewhere(application_id):
        # Même formulaire déjà envoyé via une autre annonce : aucun doublon, aucune rédaction inutile.
        db.update_preparation_job(job["id"], status="done", step="duplicate")
        return
    if _offer_removed_before_preparation(application_id):
        # Offre retirée : aucune génération inutile et rien à faire pour l'utilisateur, donc aucune notification.
        db.update_preparation_job(job["id"], status="done", step="offer_removed")
        return
    open_attempt = next((attempt for attempt in db.list_application_attempts(application_id)
                         if attempt["status"] in {"queued", "running", "needs_user", "manual_open"}), None)
    if open_attempt is not None:
        # Une tentative attend déjà (champs à remplir, connexion…) : on la rattache au lieu de tout régénérer
        # pour finir sur « session déjà ouverte ». Elle se reprend depuis la page de l'auto-candidature.
        db.update_preparation_job(job["id"], status="done", step="queued_for_submission",
                                  attempt_id=open_attempt["id"])
        return
    db.update_preparation_job(job["id"], step="prepare")
    result = tailoring.prepare(application_id, kinds=params.get("kinds") or ["cv", "lettre"],
                               mobility=bool(params.get("mobility")))
    db.update_preparation_job(job["id"], session_id=result["session"], result=result)
    if _halted(job):
        return
    # Les questions éventuelles sont ignorées : rien n'est ajouté au CV sans réponse de l'utilisateur.
    ids = _ready_documents(job, result)
    options = application_flow.options(application_id)
    if not options["assisted"]["allowed"] or not options["assisted"]["implemented"]:
        reason = options["assisted"]["reason"] or "Ce formulaire n'est pas pris en charge par l'envoi assisté."
        db.update_preparation_job(job["id"], status="done", step="manual")
        _notify(job, "auto_apply_manual", f"Documents prêts. {reason}")
        return
    with _STOP_LOCK:
        if _halted(job):
            return
        db.update_preparation_job(job["id"], step="apply")
        started = application_flow.start(application_id, mode="assisted", cv_document_id=ids.get("cv"),
                                         letter_document_id=ids.get("lettre"), review_policy="never")
        db.update_preparation_job(job["id"], status="done", step="queued_for_submission",
                                  attempt_id=started["attempt"]["id"])


def process(job: dict) -> None:
    """Traite une tâche réservée ; une erreur est enregistrée sur la tâche, jamais relancée en boucle."""
    try:
        (_run_auto if job["origin"] == "auto" else _run_manual)(job)
    except Exception as exc:  # IA, validation, rendu, ATS, garde-fous de l'envoi
        if not isinstance(exc, AutoStop | tailoring.CompositionError | db.Conflict):
            LOGGER.exception("Préparation %s : échec inattendu", job["id"])
        message = str(exc) or type(exc).__name__
        failed = db.update_preparation_job(job["id"], status="failed", error=message[:1000])
        if job["origin"] == "auto" and not failed.get("stopped_at_utc"):
            _notify(failed, "auto_apply_failed", message)


def _notify(job: dict, kind: str, message: str) -> None:
    from . import notifications
    try:
        notifications.auto_apply(job, kind, message)
    except Exception:
        LOGGER.exception("Notification de l'auto-candidature %s impossible", job["id"])


# ---------------------------------------------------------------- auto-candidature


def _local_midnight_utc() -> datetime:
    zone = workflow.validate_timezone(settings().timezone)
    today = db.utcnow().astimezone(zone).date()
    return datetime.combine(today, day_time.min, tzinfo=zone).astimezone(timezone.utc)


def _safe_offer(offer: dict, *, out_of_zone_allowed: bool = False) -> bool:
    """Garde-fous communs à la sélection automatique et au choix manuel.

    Une offre hors zone n'est jamais prise d'office ; elle ne passe que choisie explicitement par l'utilisateur
    (bouton robot), le CV portant alors la mention de mobilité vers le lieu du poste."""
    return (offer.get("app_id") is None and not offer.get("auto_apply_at_utc")
            and offer["status"] != "ignored" and (out_of_zone_allowed or offer.get("in_zone") is not False)
            and offer.get("company_rule") != "excluded" and offer.get("already_applied") is None
            and workflow.nationality_requirement(
                f"{offer.get('title') or ''} {offer.get('description') or ''}"
            ) is None
            and (offer.get("deadline") or {}).get("state") != workflow.DeadlineState.EXPIREE.value
            and offer.get("online") != 0)  # annonce constatée retirée


def _recent_first(offers: list[dict]) -> list[dict]:
    """Les publications les plus récentes passent avant le score, puis avant la découverte locale."""
    return sorted(offers, key=lambda offer: (
        offer.get("published_at_utc") or offer.get("date_posted") or offer.get("first_seen") or "",
        offer.get("score") if offer.get("score") is not None else -1,
        offer["id"],
    ), reverse=True)


def eligible_offers(search: dict) -> list[dict]:
    """Offres automatiques sûres, de la plus récente à la plus ancienne."""
    minimum = search["auto_apply"]["min_score"]
    return _recent_first([offer for offer in db.list_offers(search["id"])
                          if offer["score"] is not None and offer["score"] > minimum and _safe_offer(offer)])


def _recent_item(raw: dict) -> dict:
    item = view(raw)
    attempt = db.get_application_attempt(raw["attempt_id"]) if raw.get("attempt_id") else None
    sent = application_flow.already_sent(raw["application_id"])
    held = bool(raw.get("stopped_at_utc") or raw.get("archived_at_utc"))  # plus jamais repris par le robot
    preparation_resumable = raw["status"] == "failed" and attempt is None and not held
    item.update(attempt=attempt, proofs={}, supervision=None, sent_by_hand=sent and attempt is not None
                and attempt["status"] != "submitted",
                preparation_resumable=preparation_resumable,
                resumable=not sent and not held and (preparation_resumable or resumable(attempt)),
                stopped=bool(raw.get("stopped_at_utc")), archived=bool(raw.get("archived_at_utc")),
                stoppable=not sent and not raw.get("stopped_at_utc") and _stoppable(raw, attempt))
    try:
        proof = archive.directory_of(raw["application_id"]) / "envoi"
    except db.NotFound:  # archive absente ou déplacée : l'état reste affichable, sans preuves
        return item
    item["proofs"] = {
        name: f"/api/applications/{raw['application_id']}/archive/file?path=envoi/{name}"
        for name in ("avant-envoi.png", "confirmation.png", "journal.md") if (proof / name).is_file()
    }
    try:
        supervision = json.loads(private_io.read_text(proof / "supervision.json"))
        if attempt and supervision.get("attempt_id") == attempt["id"]:
            item["supervision"] = {key: supervision.get(key) for key in ("page_kind", "understanding", "at", "waiting")}
    except (OSError, ValueError):
        pass
    return item


def activity(job_id: int) -> dict:
    """Journal lisible d'une auto-candidature, de la mise en file jusqu'aux actions du navigateur."""
    raw = db.get_preparation_job(job_id)
    if raw["origin"] != "auto":
        raise db.NotFound("Auto-candidature introuvable.")
    job = view(raw)
    attempt = db.get_application_attempt(raw["attempt_id"]) if raw.get("attempt_id") else None
    events = [{"at": job["created_at_utc"], "level": "info", "label": "Ajoutée à la file",
               "detail": "L'offre a été confiée au robot."}]
    if job.get("started_at_utc"):
        events.append({"at": job["started_at_utc"], "level": "info", "label": "Préparation démarrée",
                       "detail": "Analyse de l'offre et adaptation des documents."})
    if job.get("step"):
        labels = {"prepare": "Rédaction des documents", "render": "Création et contrôle des fichiers",
                  "apply": "Mise en file de l'envoi", "queued_for_submission": "Envoi assisté lancé",
                  "manual": "Envoi manuel requis", "prepared": "Documents préparés"}
        events.append({"at": job.get("finished_at_utc") or job.get("started_at_utc"), "level": "info",
                       "label": labels.get(job["step"], job["step"]), "detail": f"État : {job['status']}."})
    if job.get("error"):
        events.append({"at": job.get("finished_at_utc"), "level": "error", "label": "Préparation arrêtée",
                       "detail": job["error"]})
    if job.get("stopped_at_utc"):
        events.append({"at": job["stopped_at_utc"], "level": "warning", "label": "Arrêtée par toi",
                       "detail": "Le robot n'y touche plus : rien n'a été ni ne sera envoyé par lui."})
    if attempt:
        events.append({"at": attempt.get("created_at_utc"), "level": "info", "label": "Tentative d'envoi",
                       "detail": f"Mode {attempt['mode']} · fournisseur {attempt['provider']} · état {attempt['status']}."})
        intervention = attempt.get("intervention") or {}
        if intervention.get("message"):
            events.append({"at": attempt.get("updated_at_utc"), "level": "warning",
                           "label": "Intervention nécessaire", "detail": intervention["message"]})
        if attempt.get("error"):
            events.append({"at": attempt.get("updated_at_utc"), "level": "error",
                           "label": "Erreur d'envoi", "detail": attempt["error"]})
    journal = ""
    try:
        path = archive.directory_of(raw["application_id"]) / "envoi" / "journal.md"
        journal = private_io.read_text(path)[-100_000:] if path.is_file() else ""
    except (OSError, db.NotFound):
        pass
    return {"job_id": job_id, "application_id": raw["application_id"], "events": events, "journal": journal}


# Relancer ces arrêts referait la même chose : offre close, déjà envoyée, site à finir à la main
# ou validation explicite attendue (elle passe par « Valider l'envoi », pas par une reprise).
NOT_RESUMABLE = {"offer_removed", "already_confirmed", "manual_only_destination", "review_required"}


def resumable(attempt: dict | None) -> bool:
    return bool(attempt and attempt["status"] in {"needs_user", "failed"}
                and not attempt.get("submit_clicked_at_utc")
                and (attempt.get("intervention") or {}).get("kind") not in NOT_RESUMABLE)


def status(search_id: int) -> dict:
    search = db.get_search(search_id)
    if search is None:
        raise db.NotFound("Recherche introuvable.")
    today = db.auto_applied_offer_count(search_id, _local_midnight_utc())
    recent = [_recent_item(raw) for raw in db.recent_auto_preparations(search_id)]
    if any(item["status"] == "queued" for item in recent):
        wake()  # rattrape un signal manqué sans recréer ni doubler la tâche
    return {"settings": search["auto_apply"], "today": today,
            "remaining_today": max(0, search["auto_apply"]["daily_limit"] - today),
            "recent": recent}


def overview() -> dict:
    """État de l'auto-candidature de toutes les recherches, pour la page dédiée."""
    midnight = _local_midnight_utc()
    searches, recent = [], []
    for search in db.list_searches():
        today = db.auto_applied_offer_count(search["id"], midnight)
        searches.append({"id": search["id"], "name": search.get("name") or f"Recherche {search['id']}",
                         "settings": search["auto_apply"], "today": today,
                         "remaining_today": max(0, search["auto_apply"]["daily_limit"] - today)})
        for raw in db.recent_auto_preparations(search["id"], limit=200):
            recent.append(_recent_item(raw) | {"search_id": search["id"], "search_name": searches[-1]["name"]})
    recent.sort(key=lambda item: item["id"], reverse=True)
    latest, seen = [], set()  # une ligne par candidature : la préparation la plus récente
    for item in recent:
        if item["application_id"] not in seen:
            seen.add(item["application_id"])
            latest.append(item)
    if any(item["status"] == "queued" for item in latest):
        wake()  # une consultation de la page réveille aussi une file restée en attente
    return {"searches": searches, "recent": latest}


def retry_all() -> dict:
    """Relance chaque tentative arrêtée qui peut l'être ; les autres restent à finir à la main."""
    retried, seen = [], set()
    for item in overview()["recent"]:
        attempt = item["attempt"]
        if not item["resumable"]:
            continue
        if item.get("preparation_resumable"):
            try:
                retry_preparation(item["id"])
                retried.append(f"job:{item['id']}")
            except db.Conflict:
                pass
            continue
        if attempt["id"] in seen:
            continue
        seen.add(attempt["id"])
        try:
            application_flow.retry(attempt["id"])
            retried.append(attempt["id"])
        except db.Conflict:
            pass
    return {"retried": len(retried)}


def retry_preparation(job_id: int) -> dict:
    """Recrée une préparation automatique échouée ; l'ancienne reste consultable dans le journal."""
    job = db.get_preparation_job(job_id)
    if (job["origin"] != "auto" or job["status"] != "failed" or job.get("attempt_id") is not None
            or job.get("stopped_at_utc") or job.get("archived_at_utc")):
        raise db.Conflict("Cette préparation automatique ne peut pas être relancée.")
    created = db.create_preparation_job(job["application_id"], origin="auto", params=job["params"])
    wake()
    return view(created)


def _stoppable(job: dict, attempt: dict | None) -> bool:
    """Quelque chose reste à faire pour le robot : préparation en file ou en cours, ou envoi pas encore cliqué."""
    if attempt is not None:
        return attempt["status"] in db.ATTEMPT_STOPPABLE and not attempt.get("submit_clicked_at_utc")
    return job["status"] in db.PREPARATION_ACTIVE or job["status"] == "failed"


def _auto_job(job_id: int) -> dict:
    job = db.get_preparation_job(job_id)
    if job["origin"] != "auto":
        raise db.NotFound("Auto-candidature introuvable.")
    return job


def stop(job_id: int) -> dict:
    """Arrête une auto-candidature : plus de préparation ni d'envoi par le robot, ni reprise par « Tout reprendre ».

    Si le formulaire est en cours de remplissage, le robot s'arrête au plus tard juste avant le clic d'envoi.
    Une candidature dont l'envoi a déjà été cliqué ne peut plus être arrêtée.
    """
    with _STOP_LOCK:
        job = _auto_job(job_id)
        if application_flow.already_sent(job["application_id"]):
            raise db.Conflict("Cette candidature est déjà envoyée ou abandonnée : il n'y a plus rien à arrêter.")
        attempt = db.get_application_attempt(job["attempt_id"]) if job.get("attempt_id") else None
        if attempt is not None and attempt["status"] in db.ATTEMPT_STOPPABLE:
            stopped = db.stop_application_attempt(attempt["id"], {
                "kind": "stopped_by_user", "action": "skip",
                "message": "Arrêtée par toi : le robot ne l'enverra pas."})
            if not stopped:
                raise db.Conflict("Le robot a déjà cliqué sur « Envoyer » : la candidature est peut-être partie, "
                                  "elle ne peut plus être arrêtée. Vérifie la confirmation dans le journal.")
        elif attempt is not None and (attempt["status"] == "submitted" or attempt.get("submit_clicked_at_utc")):
            raise db.Conflict("Cette candidature est déjà envoyée : il n'y a plus rien à arrêter.")
        db.stop_preparation_job(job_id)
    LOGGER.info("Auto-candidature %s arrêtée par l'utilisateur", job_id)
    return _recent_item(db.get_preparation_job(job_id))


def set_archived(job_id: int, archived: bool = True) -> dict:
    """Retire une auto-candidature de la page (elle reste dans le suivi) ; une candidature encore active est
    d'abord arrêtée, pour que rien ne parte sans être visible."""
    job = _auto_job(job_id)
    if archived:
        attempt = db.get_application_attempt(job["attempt_id"]) if job.get("attempt_id") else None
        if (not job.get("stopped_at_utc") and not application_flow.already_sent(job["application_id"])
                and _stoppable(job, attempt)):
            stop(job_id)
    db.set_auto_preparations_archived(job["application_id"], archived)
    return _recent_item(db.get_preparation_job(job_id))


def schedule(search_id: int) -> list[int]:
    """Confie à la file les offres éligibles de la recherche, dans la limite du plafond du jour."""
    with _SCHEDULE_LOCK:
        search = db.get_search(search_id)
        if search is None or not search["auto_apply"]["enabled"]:
            return []
        remaining = search["auto_apply"]["daily_limit"] - db.auto_applied_offer_count(search_id,
                                                                                       _local_midnight_utc())
        created = []
        for offer in eligible_offers(search)[:max(0, remaining)]:
            if not db.mark_offer_auto_applied(offer["id"]):
                continue
            application = archive.on_created(db.create_application({"offer_id": offer["id"]}))
            try:
                job = db.create_preparation_job(application["id"], origin="auto", params={"offer_id": offer["id"]})
            except db.Conflict:
                continue
            created.append(job["id"])
    if created:
        LOGGER.info("Auto-candidature : %s offre(s) confiée(s) à la file (recherche %s)", len(created), search_id)
        wake()
    return created


def schedule_offer(offer_id: int) -> dict:
    """Ajoute immédiatement à la file une offre choisie explicitement par l'utilisateur."""
    with _SCHEDULE_LOCK:
        offer = db.get_offer(offer_id)
        if offer is None:
            raise db.NotFound("Offre introuvable.")
        search = db.get_search(offer["search_id"])
        if search is None:
            raise db.NotFound("Recherche introuvable.")
        if offer.get("auto_apply_at_utc") or offer.get("app_id") is not None:
            raise db.Conflict("Cette offre est déjà dans la file ou dans le suivi.")
        if not _safe_offer(offer, out_of_zone_allowed=True):
            raise db.Conflict("Cette offre ne peut pas être confiée au robot (offre expirée, masquée, "
                              "entreprise exclue ou candidature déjà envoyée).")
        used = db.auto_applied_offer_count(search["id"], _local_midnight_utc())
        if used >= search["auto_apply"]["daily_limit"]:
            raise db.Conflict("Le plafond quotidien d'auto-candidatures est atteint.")
        if not db.mark_offer_auto_applied(offer_id):
            raise db.Conflict("Cette offre est déjà dans la file automatique.")
        application = archive.on_created(db.create_application({"offer_id": offer_id}))
        job = db.create_preparation_job(application["id"], origin="auto",
                                        params={"offer_id": offer_id, "selected_by_user": True,
                                                "mobility": offer.get("in_zone") is False})
    LOGGER.info("Auto-candidature : offre %s choisie manuellement et confiée à la file", offer_id)
    wake()
    return {"queued": True, "job_id": job["id"], "application_id": application["id"]}


def configure(search_id: int, *, enabled: bool, min_score: int, daily_limit: int) -> dict:
    db.set_auto_apply(search_id, enabled=enabled, min_score=min_score, daily_limit=daily_limit)
    scheduled = schedule(search_id) if enabled else []
    return status(search_id) | {"scheduled": len(scheduled)}


# ---------------------------------------------------------------- file


POLL_INTERVAL_S = 60


class PreparationQueue:
    """Un seul fil : une préparation à la fois (l'IA et le rendu sont coûteux)."""

    def __init__(self, handler: Handler | None = None) -> None:
        self._handler = handler or process
        self._wake = queue.Queue()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._work, name="jobradar-preparations", daemon=True)

    def start(self) -> int:
        recovered = db.recover_preparation_jobs()
        self._thread.start()
        self.wake()
        return recovered

    def wake(self) -> None:
        if not self._stop.is_set():
            self._wake.put(object())

    def stop(self, timeout_s: float = 5) -> None:
        """N'attend pas la fin d'une préparation : elle repartira au prochain démarrage."""
        self._stop.set()
        self._wake.put(None)
        self._thread.join(timeout_s)

    def wait_idle(self, timeout_s: float = 10) -> bool:
        deadline = time.monotonic() + timeout_s
        while self._wake.unfinished_tasks and time.monotonic() < deadline:
            time.sleep(0.01)
        return not self._wake.unfinished_tasks

    def _work(self) -> None:
        while not self._stop.is_set():
            try:
                token = self._wake.get(timeout=POLL_INTERVAL_S)
            except queue.Empty:
                # Sans signal : les préparations confiées par un autre processus (actualisation quotidienne
                # `cli refresh`) ne réveillent pas ce fil ; un passage régulier les prend en charge.
                self._drain()
                continue
            try:
                if token is None or self._stop.is_set():
                    continue
                self._drain()
            finally:
                self._wake.task_done()

    def _drain(self) -> None:
        while not self._stop.is_set():
            job = db.claim_next_preparation_job()
            if job is None:
                break
            try:
                self._handler(job)
            except Exception:
                LOGGER.exception("Fil des préparations : échec pour la tâche %s", job["id"])


_QUEUE: PreparationQueue | None = None


def start_queue(handler: Handler | None = None) -> PreparationQueue:
    global _QUEUE
    stop_queue()
    _QUEUE = PreparationQueue(handler)
    _QUEUE.start()
    return _QUEUE


def stop_queue() -> None:
    global _QUEUE
    if _QUEUE is not None:
        _QUEUE.stop()
        _QUEUE = None


def wake() -> None:
    if _QUEUE is not None:
        _QUEUE.wake()


def run_pending() -> int:
    """Pour ``cli refresh`` sans serveur : traite ici les préparations en attente."""
    count = 0
    while (job := db.claim_next_preparation_job()) is not None:
        process(job)
        count += 1
    return count
