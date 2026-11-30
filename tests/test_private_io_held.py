import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from jobradar import private_io


def test_startup_cleanup_never_deletes_the_copies_of_a_live_jobradar_process() -> None:
    """Une suite de tests ou un second lancement ne doit jamais effacer le CV que le robot en cours dépose."""
    live_process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        live = Path(tempfile.mkdtemp(prefix=f"{private_io.HELD_PREFIX}{live_process.pid}-"))
        dead = Path(tempfile.mkdtemp(prefix=f"{private_io.HELD_PREFIX}999999999-"))
        own = Path(tempfile.mkdtemp(prefix=f"{private_io.HELD_PREFIX}{os.getpid()}-"))
        private_io.release_all_held(orphans=True)
        assert live.exists()
        assert not dead.exists() and not own.exists()
    finally:
        live_process.kill()
        shutil.rmtree(live, ignore_errors=True)


def test_startup_cleanup_deletes_old_orphans_even_if_their_pid_was_reused() -> None:
    reused = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        old = Path(tempfile.mkdtemp(prefix=f"{private_io.HELD_PREFIX}{reused.pid}-"))
        past = old.stat().st_mtime - private_io.HELD_MAX_AGE_S - 60
        os.utime(old, (past, past))
        private_io.release_all_held(orphans=True)
        assert not old.exists()
    finally:
        reused.kill()
        shutil.rmtree(old, ignore_errors=True)


def test_shortened_names_of_cv_and_letter_never_overwrite_each_other(monkeypatch) -> None:
    directory = Path(tempfile.mkdtemp())
    try:
        name = "Jean_Baptiste_Alexandre_de_La_Rochefoucauld_Tres_Long_{}_Entreprise.pdf"
        first = private_io._free_target(directory, name.format("CV"))
        first.write_bytes(b"cv")
        second = private_io._free_target(directory, name.format("Lettre"))
        assert first != second and len(second.name) <= private_io.UPLOAD_NAME_MAX
        assert second.suffix == ".pdf"
    finally:
        shutil.rmtree(directory, ignore_errors=True)
