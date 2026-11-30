"""Exécution d'une recherche : nettoyage → collecte → filtrage → dédoublonnage → enrichissement → analyse IA.

Une offre n'est marquée « analysée » que lorsque l'IA a renvoyé son analyse. Si l'analyse échoue
(quota atteint, délai dépassé, erreur), l'offre reste en attente et sera reprise à l'exécution suivante.
"""
import json
import threading
import time
import traceback
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime

from . import ai, config, db, notifications
from .config import load_config
from .matching import UNKNOWN_CONTRACT, DedupIndex, dedup_key, recency_adjustment, relevance, scoring_order
from .sources import SOURCES
from .sources.common import polite_pause
from .sources.jobspy_src import fetch_direct_job_details, fetch_linkedin_details
from .workflow import normalize_company

_lock = threading.Lock()
STATE = {"running": False, "search_id": None, "phase": "idle", "message": "", "progress": 0.0, "log": [], "queue": [], "busy": False}
PROVIDER_LABEL = {"claude": "Claude Code", "codex": "Codex"}


def _set(**kw):
    STATE.update(kw)


def _log(msg: str):
    line = f"{datetime.now():%H:%M:%S} {msg}"
    STATE["log"] = (STATE["log"] + [line])[-300:]
    print(line, flush=True)


def _enrich_linkedin(o: dict):
    """Lit la description et le logo d'une offre LinkedIn (absents des résultats de recherche)."""
    try:
        desc, logo = fetch_linkedin_details(o["url"])
        o["description"] = desc or o.get("description") or ""
        o["logo"] = o.get("logo") or logo
    except Exception:
        pass
    polite_pause(1)


def _direct_application_url(o: dict) -> str | None:
    if o.get("apply_url") and o["apply_url"] != o.get("url"):
        return o["apply_url"]
    for link in o.get("links") or []:
        if link.get("apply") and link.get("url") != o.get("url"):
            return link.get("url")
    return None


def _enrich_direct_application(o: dict) -> bool:
    """Préfère l'annonce employeur ouverte par « Postuler » à la fiche d'un intermédiaire."""
    url = _direct_application_url(o)
    if not url:
        return False
    try:
        details = fetch_direct_job_details(url)
    except Exception:
        return False
    finally:
        polite_pause(1)  # une requête par nouvelle offre LinkedIn : jamais en rafale sur les sites employeurs
    if not details:
        return False
    # Un JobPosting complet sur le site de destination est la source canonique. Les champs absents
    # restent ceux de LinkedIn ; le logo LinkedIn n'est conservé que si le site employeur n'en donne pas.
    for field in ("title", "company", "location", "contract", "date_posted", "description"):
        if details.get(field):
            o[field] = details[field]
    o["logo"] = details.get("logo") or o.get("logo")
    o["apply_url"] = details.get("url") or url
    return True


ONLINE_CHECK_MIN_SCORE = 50
ONLINE_CHECK_PER_RUN = 25
# Agrégateurs qui gardent longtemps les annonces ou bloquent les vérifications : jamais seuls juges d'un retrait.
AGGREGATOR_HOSTS = ("indeed.", "linkedin.com", "hellowork.com", "welcometothejungle.com", "jobteaser.com")


def check_offers_online(search_id: int) -> dict:
    """Annonces retirées parmi les offres pertinentes (au plus une vérification par jour et par offre).

    Une offre est retirée si au moins une de ses pages répond « retirée » (404, page « offre expirée ») et
    qu'aucune ne répond « en ligne ». Un agrégateur seul ne suffit pas à conclure : il garde souvent les annonces.
    """
    from . import capture  # import local : module lourd, utile seulement pendant un scan

    removed = checked = 0
    for offer in db.offers_to_check_online(search_id, ONLINE_CHECK_MIN_SCORE, ONLINE_CHECK_PER_RUN):
        urls = list(dict.fromkeys([offer["url"], *(link.get("url") for link in offer["links"] if link.get("url"))]))
        verdicts = {}
        for url in urls:
            try:
                verdicts[url] = capture.is_offer_online(url, timeout_s=10)
            except Exception:  # noqa: BLE001 - une vérification impossible reste « indéterminée »
                verdicts[url] = None
        offline = [url for url, verdict in verdicts.items() if verdict is False]
        decisive = [url for url in offline if not any(host in url for host in AGGREGATOR_HOSTS)]
        if any(verdict is True for verdict in verdicts.values()):
            db.set_offer_online(offer["id"], True)
        elif decisive or (offline and len(offline) == len(urls)):
            db.set_offer_online(offer["id"], False)
            removed += 1
        else:
            db.set_offer_online(offer["id"], None)
        checked += 1
    if removed:
        _log(f"Annonces retirées : {removed} offre(s) masquée(s) des résultats ({checked} vérifiée(s))")
    return {"checked": checked, "removed": removed}


def _merge_duplicate_applications() -> None:
    """Candidatures en double (même offre, autre annonce) fusionnées avant le nettoyage des offres."""
    from . import application_flow  # import local : évite une dépendance circulaire au chargement

    try:
        merged = application_flow.merge_duplicate_applications()
    except Exception as exc:  # coffre fermé, base occupée : le scan continue, la fusion reprendra plus tard
        _log(f"Fusion des candidatures en double reportée : {exc}")
        return
    if merged:
        _log("Candidatures en double fusionnées : " + ", ".join(f"n°{drop} → n°{keep}" for drop, keep in merged))


def cleanup(search_id: int, crit: dict) -> DedupIndex:
    """Applique les règles de pertinence et de dédoublonnage aux offres déjà en base.
    Ne touche jamais aux offres suivies, en favori, ou jugées pertinentes par l'IA (score ≥ 50)."""
    offers = sorted(db.list_offers(search_id), key=lambda o: (o["score"] is None, -(o["score"] or 0)))
    index, removed, merged = DedupIndex(), 0, 0
    for o in offers:
        followed = bool(o.get("app_id")) and o.get("app_status") != "abandon"
        protected = followed or o["status"] == "fav" or (o["score"] or 0) >= 50
        reason = relevance(o, crit)
        if reason and reason != UNKNOWN_CONTRACT and not protected:
            db.delete_offer(o["id"])
            removed += 1
            continue
        found = index.find(o)
        # Un doublon est fusionné même bien noté : seules une candidature en cours ou un favori le gardent à part.
        if found and found[1] and not (followed or o["status"] == "fav"):
            db.merge_offer_into(found[1], o)
            merged += 1
            continue
        key = dedup_key(o)
        if found is None and key != o["dedup_key"]:
            db.set_dedup_key(o["id"], key)
        index.add(o, key if found is None else found[0], o["id"])
    if removed or merged:
        _log(f"Nettoyage : {removed} offres hors critères retirées, {merged} doublons fusionnés")
    return index


def _collect(search_id: int, crit: dict, cfg: dict, index: DedupIndex, stats: dict, run_id: int | None = None):
    """Collecte source par source ; les offres de chaque source sont filtrées et enregistrées aussitôt.

    Un arrêt en cours de route (redémarrage, blocage d'un site) ne perd ainsi que la source en cours.
    """
    known = {o["url"] for o in db.list_offers(search_id)}
    enabled = [s for s, on in cfg["sources"].items() if on and s in SOURCES]
    reasons = Counter()
    for i, name in enumerate(enabled):
        _set(phase="collect", message=f"Collecte : {name}", progress=0.5 * i / max(1, len(enabled)))
        try:
            raw = SOURCES[name](crit, cfg, known, _log)
        except Exception as e:
            stats["errors"] += 1
            _log(f"{name} : échec {type(e).__name__}: {e}")
            continue
        stats["collected"] += len(raw)
        new_before = stats["new"]
        _store(search_id, crit, raw, known, index, stats, reasons)
        known.update(o["url"] for o in raw)
        if raw:
            _log(f"{name} : {len(raw)} offres, {stats['new'] - new_before} nouvelles enregistrées")
        stats["filtered"] = sum(reasons.values())
        if run_id:
            db.save_run_progress(run_id, stats, "\n".join(STATE["log"]))
    detail = ", ".join(f"{n} {r}" for r, n in reasons.most_common())
    _log(f"{stats['collected']} offres collectées, {stats['filtered']} écartées ({detail or 'aucune'}), "
         f"{stats['new']} nouvelles")


def _store(search_id: int, crit: dict, raw: list[dict], known: set, index: DedupIndex, stats: dict,
           reasons: Counter):
    """Filtre, dédoublonne et enregistre les offres d'une source."""
    for o in raw:
        is_new_linkedin = "linkedin.com" in o["url"] and o["url"] not in known
        if is_new_linkedin:
            _enrich_direct_application(o)
        reason = relevance(o, crit)
        if reason == UNKNOWN_CONTRACT and is_new_linkedin:
            _enrich_linkedin(o)  # le type de contrat est souvent dans la description
            reason = relevance(o, crit)
        if reason:
            reasons[reason] += 1
            continue
        o["links"] = [{"source": o["source"], "url": o["url"]}]
        if o.get("apply_url") and o["apply_url"] != o["url"]:
            o["links"].append({"source": "candidature directe", "url": o["apply_url"], "apply": True})
        found = index.find(o)
        o["dedup_key"] = found[0] if found else dedup_key(o)
        if not found:
            index.add(o, o["dedup_key"])
        if db.upsert_offer(search_id, o):
            stats["new"] += 1


def _pending_scoring(search_id: int) -> list[dict]:
    """Offres à analyser, sans celles des entreprises exclues (économie de quota IA)."""
    excluded = db.excluded_company_keys()
    return [o for o in db.offers_to_score(search_id, 100_000)
            if normalize_company(o["company"] or "") not in excluded]


def _score(search_id: int, crit: dict, cfg: dict, stats: dict) -> list[dict]:
    """Analyse les offres en attente ; renvoie les offres analysées à cette exécution."""
    pending = _pending_scoring(search_id)
    todo = sorted(pending, key=lambda o: scoring_order(o, crit))[: cfg["max_offers_scored_per_run"]]
    if not todo:
        return []
    _set(phase="enrich", message="Lecture des descriptions manquantes", progress=0.55)
    for o in todo:
        if len(o["description"] or "") < 200 and "linkedin.com" in o["url"]:
            # Ligne brute de la base : le lien « candidature directe » n'est que dans ``links_json``.
            links = json.loads(o.get("links_json") or "[]")
            o["links"] = links
            _enrich_direct_application(o)
            if len(o["description"] or "") < 200:
                _enrich_linkedin(o)
            # L'offre stockée reste celle qui est analysée : tous les champs enrichis sont enregistrés,
            # lien de candidature directe compris.
            if o.get("apply_url") and o["apply_url"] != o["url"] and \
                    o["apply_url"] not in {link.get("url") for link in links}:
                links.append({"source": "candidature directe", "url": o["apply_url"], "apply": True})
            with db.connect() as c:
                c.execute("""UPDATE offers SET title=?, company=?, location=?, contract=?, date_posted=?,
                             description=?, logo=COALESCE(logo, ?), links_json=? WHERE id=?""",
                          (o["title"], o.get("company"), o.get("location"), o.get("contract"),
                           o.get("date_posted"), o["description"], o.get("logo"),
                           json.dumps(links, ensure_ascii=False), o["id"]))

    label = PROVIDER_LABEL.get(cfg["ai_provider"], cfg["ai_provider"])
    size = cfg["scoring_batch_size"]
    batches = [todo[i:i + size] for i in range(0, len(todo), size)]
    _set(phase="score", message=f"Analyse par {label} : 0/{len(todo)} offres", progress=0.6)
    _log(f"Analyse de {len(todo)} offres par {label} ({len(batches)} lots, {len(pending) - len(todo)} reportées)")
    done, quota_hit, analyzed = 0, False, []
    with ThreadPoolExecutor(max_workers=cfg["scoring_parallel"]) as pool:
        futures = {pool.submit(ai.score_offers, crit, b): b for b in batches}
        for f in as_completed(futures):
            batch = futures[f]
            done += len(batch)
            if f.cancelled():
                continue
            try:
                by_id = {o["id"]: o for o in batch}
                for res in f.result():
                    if res["id"] in by_id:
                        adjustment, reason = recency_adjustment(by_id[res["id"]])
                        cap = int(res.get("score_cap") or 100)  # un plafond (autre métier…) tient malgré la récence
                        res["score"] = max(0, min(cap, int(res.get("score") or 0) + adjustment))
                        if reason and isinstance(res.get("score_breakdown"), list):
                            res["score_breakdown"].append(f"Récence : {adjustment:+d}")
                        if reason:
                            key = "match_reasons" if adjustment > 0 else "mismatch_reasons"
                            reasons = res.setdefault(key, [])
                            if reason not in reasons:
                                reasons.append(reason)
                        db.save_analysis(res["id"], res)
                        stats["scored"] += 1
                        analyzed.append(by_id[res["id"]] | res)
            except ai.QuotaError as e:
                stats["errors"] += 1
                if not quota_hit:
                    quota_hit = True
                    _log(f"{e} — arrêt de l'analyse, les offres restantes seront reprises à la prochaine exécution")
                    for other in futures:
                        other.cancel()  # les lots pas encore démarrés ne partent pas
            except Exception as e:
                stats["errors"] += 1
                _log(f"Analyse d'un lot échouée (reprise à la prochaine exécution) : {e}")
            _set(message=f"Analyse par {label} : {done}/{len(todo)} offres", progress=0.6 + 0.4 * done / len(todo))
    stats["pending"] = len(_pending_scoring(search_id))
    return analyzed


def rescore(search_id: int, *, log=print, limit: int | None = None) -> dict:
    """Ré-analyse en place les offres d'une recherche avec la méthode de score actuelle.

    Une analyse n'est remplacée qu'une fois la nouvelle obtenue : un arrêt (quota, erreur) laisse l'ancienne en
    place, et une reprise saute les offres déjà ré-analysées (``domain_score`` présent). Aucun nettoyage, aucune
    auto-candidature : seules les analyses changent.
    """
    search = db.get_search(search_id)
    if not search:
        raise RuntimeError("Recherche introuvable")
    crit, cfg = search["criteria"], load_config()
    excluded = db.excluded_company_keys()
    todo = [o for o in db.list_offers(search_id)
            if (o.get("analysis") or {}).get("domain_score") is None  # pas encore analysée avec la méthode actuelle
            and normalize_company(o.get("company") or "") not in excluded]
    todo = sorted(todo, key=lambda o: scoring_order(o, crit))[:limit]
    candidate = ai._profile_for_scoring()
    size = cfg["scoring_batch_size"]
    batches = [todo[i:i + size] for i in range(0, len(todo), size)]
    stats = {"todo": len(todo), "rescored": 0, "errors": 0}
    log(f"Ré-analyse « {search['name']} » : {len(todo)} offres en {len(batches)} lots")
    with ThreadPoolExecutor(max_workers=cfg["scoring_parallel"]) as pool:
        futures = {pool.submit(ai.score_offers, crit, batch, candidate): batch for batch in batches}
        for done, future in enumerate(as_completed(futures), 1):
            if future.cancelled():
                continue
            batch = {o["id"]: o for o in futures[future]}
            try:
                for res in future.result():
                    if res.get("id") not in batch:
                        continue
                    adjustment, reason = recency_adjustment(batch[res["id"]])
                    cap = int(res.get("score_cap") or 100)
                    res["score"] = max(0, min(cap, int(res.get("score") or 0) + adjustment))
                    if reason:
                        res.setdefault("score_breakdown", []).append(f"Récence : {adjustment:+d}")
                        key = "match_reasons" if adjustment > 0 else "mismatch_reasons"
                        if reason not in res.setdefault(key, []):
                            res[key].append(reason)
                    db.save_analysis(res["id"], res)
                    stats["rescored"] += 1
            except ai.QuotaError as exc:
                stats["errors"] += 1
                log(f"{exc} — ré-analyse interrompue, à reprendre plus tard (les offres faites sont gardées)")
                for other in futures:
                    other.cancel()
            except Exception as exc:
                stats["errors"] += 1
                log(f"Lot non ré-analysé ({type(exc).__name__}: {exc}) ; il sera repris à la prochaine ré-analyse")
            if done % 5 == 0:
                log(f"  {stats['rescored']}/{len(todo)} offres ré-analysées")
    log(f"Ré-analyse « {search['name']} » terminée : {stats['rescored']}/{len(todo)} offres, {stats['errors']} erreur(s)")
    return stats


def log_email(result: dict, log=None) -> None:
    """Journalise le résultat de ``notifications.deliver_email_digest`` (aucun secret dans le message)."""
    log = log or _log
    if result["sent"]:
        log(f"E-mail récapitulatif envoyé ({result['sent']} alerte(s))")
    elif result["error"]:
        log(f"E-mail non envoyé : {result['error']} Nouvel essai à la prochaine exécution.")


def _notify(analyzed: list[dict], send_email: bool = True):
    """Alertes et rappels de fin d'exécution ; un échec ici ne compromet jamais la recherche."""
    try:
        created = notifications.alert_high_score_offers(analyzed)
        if created:
            _log(f"{len(created)} offre(s) très pertinente(s) signalée(s)")
            notifications.deliver_desktop(created, notifications.offers_desktop_text(created))
        notifications.refresh_notifications()
        if send_email:
            log_email(notifications.deliver_email_digest())
    except Exception as e:
        _log(f"Notifications : échec {type(e).__name__}: {e}")


def _auto_apply(search_id: int) -> None:
    """Auto-candidature de fin d'exécution ; un échec ici ne compromet jamais la recherche."""
    try:
        from . import preparation
        scheduled = preparation.schedule(search_id)
        if scheduled:
            _log(f"Auto-candidature : {len(scheduled)} offre(s) confiée(s) à la préparation automatique")
    except Exception as e:
        _log(f"Auto-candidature : échec {type(e).__name__}: {e}")


PROCESS_LOCK_POLL_S = 10


def _wait_process_lock():
    """Verrou partagé entre processus : le serveur et l'actualisation quotidienne (`cli refresh`) ne lancent
    jamais deux recherches en même temps (requêtes en double, blocages des sites, nettoyages concurrents).

    Une recherche demandée pendant qu'une autre tourne ailleurs attend sa fin. Sans ``fcntl`` (Windows), seul
    le verrou du processus s'applique.
    """
    try:
        import fcntl
    except ImportError:
        return None
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    handle = open(config.DATA_DIR / "recherche.lock", "a")
    waited = False
    while True:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return handle
        except BlockingIOError:
            if not waited:
                _log("Une recherche tourne déjà dans un autre processus (actualisation quotidienne ou serveur) : "
                     "celle-ci démarrera à sa fin")
                waited = True
            _set(phase="waiting", message="En attente de la fin d'une recherche lancée ailleurs…")
            time.sleep(PROCESS_LOCK_POLL_S)


def _release_process_lock(handle) -> None:
    if handle is not None:
        handle.close()  # libère le verrou fcntl


def run_search(search_id: int, score_only: bool = False, *, send_email: bool = True) -> dict:
    """Exécute une recherche complète. Une seule exécution à la fois.

    ``send_email=False`` laisse l'appelant envoyer un seul récapitulatif pour
    plusieurs recherches (``cli refresh``).
    """
    if not _lock.acquire(blocking=False):
        raise RuntimeError("Une recherche est déjà en cours.")
    run_id, process_lock = None, None
    stats = {"collected": 0, "filtered": 0, "new": 0, "scored": 0, "pending": 0, "errors": 0}
    try:
        _set(running=True, search_id=search_id, phase="collect", progress=0.0, log=[], message="Démarrage…")
        process_lock = _wait_process_lock()
        _set(phase="collect", message="Démarrage…")
        search = db.get_search(search_id)
        if not search:
            raise RuntimeError("Recherche introuvable")
        crit = search["criteria"]
        cfg = load_config()
        run_id = db.start_run(search_id)

        _merge_duplicate_applications()
        index = cleanup(search_id, crit)
        if not score_only:
            _collect(search_id, crit, cfg, index, stats, run_id)
        analyzed = _score(search_id, crit, cfg, stats)
        if not score_only:
            try:
                check_offers_online(search_id)
            except Exception as exc:  # réseau indisponible : les offres restent affichées, rien n'est perdu
                _log(f"Vérification des annonces reportée : {exc}")

        db.mark_search_run(search_id)
        _notify(analyzed, send_email)
        _auto_apply(search_id)
        _log(f"Terminé : {stats['new']} nouvelles offres, {stats['scored']} analysées, "
             f"{stats['pending']} en attente d'analyse")
        _set(phase="done", message="Terminé", progress=1.0)
        db.finish_run(run_id, "done", stats, "\n".join(STATE["log"]))
        return stats
    except Exception as e:
        _log(f"Erreur : {e}")
        traceback.print_exc()
        _set(phase="error", message=str(e))
        if run_id:
            db.finish_run(run_id, "error", stats, "\n".join(STATE["log"]))
        raise
    finally:
        _release_process_lock(process_lock)
        STATE["running"] = False
        _lock.release()


_queue: list[tuple[int, bool]] = []  # recherches demandées pendant qu'une autre tourne, dans l'ordre
_queue_lock = threading.Lock()
_worker_current: int | None = None  # recherche traitée par le fil d'exécution, None s'il est à l'arrêt


def _publish_queue():
    STATE["queue"] = [sid for sid, _ in _queue]
    STATE["busy"] = _worker_current is not None  # vrai aussi entre deux recherches de la file


def run_in_background(search_id: int, score_only: bool = False) -> dict:
    """Lance la recherche, ou la place en file d'attente si une autre est en cours.

    Les recherches s'exécutent une par une (les sites limitent le nombre de requêtes et
    l'analyse IA partage le même quota) : la suivante démarre dès que la précédente finit.
    """
    global _worker_current
    with _queue_lock:
        if _worker_current is not None:
            if _worker_current == search_id or any(sid == search_id for sid, _ in _queue):
                raise RuntimeError("Cette recherche est déjà en cours ou en file d'attente.")
            _queue.append((search_id, score_only))
            _publish_queue()
            return {"started": False, "queued": True, "position": len(_queue)}
        _worker_current = search_id
        _publish_queue()
    threading.Thread(target=_worker, args=(search_id, score_only), daemon=True).start()
    return {"started": True, "queued": False, "position": 0}


def dequeue(search_id: int) -> bool:
    """Retire une recherche de la file d'attente (sans effet sur celle en cours)."""
    with _queue_lock:
        before = len(_queue)
        _queue[:] = [item for item in _queue if item[0] != search_id]
        _publish_queue()
        return len(_queue) != before


def is_active(search_id: int) -> bool:
    """Vrai si la recherche est en cours d'exécution."""
    return _worker_current == search_id


def _worker(search_id: int, score_only: bool):
    global _worker_current
    while True:
        try:
            run_search(search_id, score_only)
        except Exception:
            pass  # l'erreur est déjà consignée dans STATE et dans l'historique d'exécution
        with _queue_lock:
            if not _queue:
                _worker_current = None
                _publish_queue()
                return
            search_id, score_only = _queue.pop(0)
            _worker_current = search_id
            _publish_queue()
