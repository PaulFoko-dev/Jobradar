"""File d'attente des recherches : une seule s'exécute, les suivantes attendent leur tour."""
import threading

import pytest

from jobradar import pipeline


@pytest.fixture
def fake_runs(monkeypatch):
    """Remplace l'exécution réelle : chaque recherche attend qu'on la libère."""
    order, gates = [], {}

    def fake_run_search(search_id, score_only=False, **_):
        order.append(search_id)
        gates.setdefault(search_id, threading.Event()).wait(5)

    monkeypatch.setattr(pipeline, "run_search", fake_run_search)
    monkeypatch.setattr(pipeline, "_queue", [])
    monkeypatch.setattr(pipeline, "_worker_current", None)
    yield order, gates
    # Libère tout ce qui attend, puis laisse le fil finir la file : il ne doit pas déborder sur le test suivant.
    for _ in range(500):
        with pipeline._queue_lock:
            pending = [sid for sid, _ in pipeline._queue]
        for sid in pending + list(gates) + [pipeline._worker_current]:
            if sid is not None:
                gates.setdefault(sid, threading.Event()).set()
        if pipeline._worker_current is None:
            break
        threading.Event().wait(0.01)


def _release(gates, sid):
    gates.setdefault(sid, threading.Event()).set()


def _wait_until(predicate):
    for _ in range(500):
        if predicate():
            return
        threading.Event().wait(0.01)
    raise AssertionError("condition jamais atteinte")


def test_second_search_is_queued_then_runs_in_order(fake_runs):
    order, gates = fake_runs
    assert pipeline.run_in_background(1)["started"] is True
    _wait_until(lambda: order == [1])

    queued = pipeline.run_in_background(2)
    assert queued == {"started": False, "queued": True, "position": 1}
    assert pipeline.run_in_background(3)["position"] == 2
    assert pipeline.STATE["queue"] == [2, 3] and pipeline.STATE["busy"] is True

    _release(gates, 1)
    _wait_until(lambda: order == [1, 2])
    assert pipeline.STATE["queue"] == [3]
    _release(gates, 2)
    _release(gates, 3)
    _wait_until(lambda: pipeline._worker_current is None)
    assert order == [1, 2, 3] and pipeline.STATE["busy"] is False


def test_same_search_cannot_be_queued_twice(fake_runs):
    order, _ = fake_runs
    pipeline.run_in_background(1)
    _wait_until(lambda: order == [1])
    pipeline.run_in_background(2)
    with pytest.raises(RuntimeError):
        pipeline.run_in_background(1)
    with pytest.raises(RuntimeError):
        pipeline.run_in_background(2)


def test_dequeue_removes_waiting_search(fake_runs):
    order, gates = fake_runs
    pipeline.run_in_background(1)
    _wait_until(lambda: order == [1])
    pipeline.run_in_background(2)
    assert pipeline.is_active(1) and not pipeline.is_active(2)
    assert pipeline.dequeue(2) is True
    _release(gates, 1)
    _wait_until(lambda: pipeline._worker_current is None)
    assert order == [1]


def test_offers_are_saved_source_by_source(search_id, monkeypatch):
    """Une source qui échoue (ou un arrêt) ne fait pas perdre les offres des sources précédentes."""
    from jobradar import db
    from jobradar.matching import DedupIndex

    def first(crit, cfg, known, log):
        return [{"title": "Stage analyste SOC", "company": "Acme", "location": "Paris", "contract": "Stage",
                 "date_posted": None, "description": "", "url": "https://example.test/1", "source": "a"}]

    def broken(*_a):
        raise RuntimeError("site indisponible")

    monkeypatch.setattr(pipeline, "SOURCES", {"a": first, "b": broken})
    run_id = db.start_run(search_id)
    stats = {"collected": 0, "filtered": 0, "new": 0, "scored": 0, "pending": 0, "errors": 0}
    pipeline._collect(search_id, {"contract_types": ["stage"]}, {"sources": {"a": True, "b": True}},
                      DedupIndex(), stats, run_id)
    assert [o["url"] for o in db.list_offers(search_id)] == ["https://example.test/1"]
    assert stats["new"] == 1 and stats["errors"] == 1
    assert db.close_interrupted_runs() == 1  # l'exécution restée « en cours » est close au redémarrage


def test_rescore_replaces_analyses_in_place_and_resumes(search_id, monkeypatch):
    """La ré-analyse ne vide jamais une analyse avant d'avoir la nouvelle, et saute celles déjà refaites."""
    from jobradar import ai, db

    ids = []
    for n in range(3):
        db.upsert_offer(search_id, {"title": f"Stage SOC {n}", "company": "Acme", "location": "Paris",
                                    "url": f"https://example.test/{n}", "source": "t", "description": "",
                                    "links": [], "dedup_key": f"k{n}"})
    for offer in db.list_offers(search_id):
        db.save_analysis(offer["id"], {"score": 90, "summary": "ancienne"})
        ids.append(offer["id"])
    calls = []

    def fake_score(crit, offers, candidate=None):
        calls.append([o["id"] for o in offers])
        if len(calls) == 1:
            raise ai.QuotaError("quota")
        return [{"id": o["id"], "domain_score": 30, "score": 60, "score_cap": 100, "summary": "nouvelle"}
                for o in offers]

    monkeypatch.setattr(ai, "score_offers", fake_score)
    monkeypatch.setattr(ai, "_profile_for_scoring", lambda: None)
    monkeypatch.setattr(pipeline, "load_config", lambda: {"scoring_batch_size": 3, "scoring_parallel": 1})
    first = pipeline.rescore(search_id, log=lambda m: None)
    assert first["rescored"] == 0
    assert {o["analysis"]["summary"] for o in db.list_offers(search_id)} == {"ancienne"}  # rien de perdu
    second = pipeline.rescore(search_id, log=lambda m: None)
    assert second["rescored"] == 3
    assert {o["analysis"]["summary"] for o in db.list_offers(search_id)} == {"nouvelle"}
    assert pipeline.rescore(search_id, log=lambda m: None)["todo"] == 0  # déjà faites : sautées


def test_search_waits_for_one_running_in_another_process(search_id, monkeypatch):
    """Le serveur et `cli refresh` partagent un verrou de fichier : la seconde recherche attend la première."""
    import fcntl
    import multiprocessing

    from jobradar import config

    monkeypatch.setattr(pipeline, "PROCESS_LOCK_POLL_S", 0.05)
    ready, release = multiprocessing.Event(), multiprocessing.Event()

    def other_process(path):
        with open(path, "a") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            ready.set()
            release.wait(5)

    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    holder = multiprocessing.get_context("fork").Process(target=other_process,
                                                        args=(str(config.DATA_DIR / "recherche.lock"),))
    holder.start()
    try:
        assert ready.wait(5)
        got = []
        waiter = threading.Thread(target=lambda: got.append(pipeline._wait_process_lock()))
        waiter.start()
        waiter.join(0.4)
        assert waiter.is_alive() and pipeline.STATE["phase"] == "waiting"  # bloquée tant que l'autre tourne
        release.set()
        waiter.join(5)
        assert got and got[0] is not None
        pipeline._release_process_lock(got[0])
    finally:
        release.set()
        holder.join(5)


def test_startup_closes_only_runs_whose_process_is_gone(search_id, monkeypatch):
    import os

    from jobradar import db

    alive = db.start_run(search_id)
    orphan = db.start_run(search_id)
    with db.connect() as c:
        c.execute("UPDATE runs SET pid=? WHERE id=?", (os.getppid(), alive))   # processus vivant (le parent)
        c.execute("UPDATE runs SET pid=? WHERE id=?", (2 ** 22 + 12345, orphan))  # processus inexistant
    assert db.close_interrupted_runs() == 1
    with db.connect() as c:
        status = dict(c.execute("SELECT id, status FROM runs").fetchall())
    assert status[alive] == "running" and status[orphan] == "interrupted"
