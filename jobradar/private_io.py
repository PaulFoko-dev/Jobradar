"""Fichiers privés chiffrés au repos : profil (``data/profil``) et archives des candidatures (``candidatures/``).

Dès que le coffre existe, toute écriture sous ces dossiers est chiffrée (``vault.encrypt_bytes``) et toute lecture
déchiffre de façon transparente un fichier qui porte l'en-tête du coffre ; un fichier encore en clair est lu tel quel
(migration progressive, données antérieures au coffre). Les fichiers produits directement par le navigateur
(captures, PDF) sont scellés après coup par ``seal_tree``. Un document à déposer dans un formulaire est déchiffré
dans un dossier temporaire privé (0700), supprimé dès la fin de la candidature ; si l'onglet est laissé à
l'utilisateur pour finir, la copie est gardée (``hold_plain_copies``) jusqu'à l'envoi, l'annulation, 12 h au plus
ou l'arrêt du serveur : le site ne lit souvent le fichier qu'au moment de l'envoi.
"""
from __future__ import annotations

import contextlib
import os
import shutil
import tempfile
import threading
import time
from collections.abc import Iterator
from pathlib import Path

from . import config

PURPOSE = "jobradar-fichier-prive"
MAGIC = b"JRV1"
SKIPPED_SUFFIXES = (".tmp", ".lock", ".part")


def protected_roots() -> list[Path]:
    return [config.DATA_DIR / "profil", config.archive_dir()]


def is_protected(path: Path) -> bool:
    resolved = Path(os.path.abspath(path))
    return any(resolved == root or root in resolved.parents
               for root in (Path(os.path.abspath(item)) for item in protected_roots()))


def _vault_active() -> bool:
    from . import vault

    return vault._path().is_file()


def seal(path: Path, content: bytes) -> bytes:
    """Contenu à écrire : chiffré sous un dossier protégé dès que le coffre existe (VaultLocked s'il est fermé)."""
    if content.startswith(MAGIC) or not is_protected(path) or not _vault_active():
        return content
    from . import vault

    return vault.encrypt_bytes(content, PURPOSE)


def open_content(content: bytes) -> bytes:
    if not content.startswith(MAGIC):
        return content
    from . import vault

    return vault.decrypt_bytes(content, PURPOSE)


def read_bytes(path: Path) -> bytes:
    return open_content(Path(path).read_bytes())


def read_text(path: Path, encoding: str = "utf-8") -> str:
    return read_bytes(path).decode(encoding)


def is_sealed(path: Path) -> bool:
    try:
        with open(path, "rb") as handle:
            return handle.read(len(MAGIC)) == MAGIC
    except OSError:
        return False


def seal_file(path: Path) -> bool:
    """Chiffre un fichier en clair sur place, vérifie le déchiffrement, puis remplace l'original."""
    from . import profile

    if path.is_symlink() or not path.is_file() or path.name.endswith(SKIPPED_SUFFIXES) or is_sealed(path):
        return False
    plain = path.read_bytes()
    sealed = seal(path, plain)
    if sealed is plain:
        return False
    if open_content(sealed) != plain:  # vérification avant d'effacer le clair
        raise RuntimeError(f"Vérification du chiffrement échouée : {path.name}")
    profile.atomic_write(path, sealed)
    return True


def seal_tree(root: Path | None = None) -> int:
    """Scelle tous les fichiers en clair d'un dossier protégé (par défaut : tous). Reprenable à tout moment."""
    if not _vault_active():
        return 0
    count = 0
    for base in [root] if root is not None else protected_roots():
        if base is None or not Path(base).is_dir() or not is_protected(Path(base)):
            continue
        for directory, _dirs, files in os.walk(base):
            for name in files:
                count += seal_file(Path(directory) / name)
    return count


@contextlib.contextmanager
def plain_copies(files: dict[str, str]) -> Iterator[dict[str, str]]:
    """Copies déchiffrées des documents à déposer, dans un dossier 0700 supprimé en sortie, même en cas d'erreur."""
    if not any(is_sealed(Path(path)) for path in files.values()):
        yield dict(files)
        return
    directory = Path(tempfile.mkdtemp(prefix="jobradar-envoi-"))
    os.chmod(directory, 0o700)
    try:
        copies = {}
        for key, path in files.items():
            target = directory / Path(path).name  # le site voit le vrai nom du fichier
            target.write_bytes(read_bytes(Path(path)))
            os.chmod(target, 0o600)
            copies[key] = str(target)
        yield copies
    finally:
        shutil.rmtree(directory, ignore_errors=True)


# Copies déchiffrées gardées pour un onglet confié à l'utilisateur : clé (ex. « tentative-41 ») -> (dossier, date).
_HELD: dict[str, tuple[Path, float]] = {}
_HELD_LOCK = threading.Lock()
HELD_PREFIX = "jobradar-onglet-"  # distinct des copies de la durée d'un dépôt
HELD_MAX_AGE_S = 12 * 3600


def hold_plain_copies(key: str, files: dict[str, str]) -> dict[str, str]:
    """Copies déchiffrées qui survivent à la session du robot, pour un onglet laissé ouvert à l'utilisateur.

    Les copies précédentes de la même clé sont d'abord supprimées. À libérer par ``release_held``."""
    release_held(key)
    if not any(is_sealed(Path(path)) for path in files.values()):
        return dict(files)
    directory = Path(tempfile.mkdtemp(prefix=HELD_PREFIX))
    os.chmod(directory, 0o700)
    copies = {}
    try:
        for name, path in files.items():
            target = directory / Path(path).name  # le site voit le vrai nom du fichier
            target.write_bytes(read_bytes(Path(path)))
            os.chmod(target, 0o600)
            copies[name] = str(target)
    except BaseException:
        shutil.rmtree(directory, ignore_errors=True)
        raise
    with _HELD_LOCK:
        _HELD[key] = (directory, time.time())
    return copies


def release_held(key: str) -> None:
    with _HELD_LOCK:
        held = _HELD.pop(key, None)
    if held is not None:
        shutil.rmtree(held[0], ignore_errors=True)


def release_stale_held(still_needed) -> None:
    """Supprime les copies dont l'onglet n'a plus besoin (``still_needed(clé)`` faux) ou trop anciennes."""
    with _HELD_LOCK:
        keys = list(_HELD)
    for key in keys:
        with _HELD_LOCK:
            held = _HELD.get(key)
        if held is None:
            continue
        expired = time.time() - held[1] > HELD_MAX_AGE_S
        try:
            needed = bool(still_needed(key))
        except Exception:  # noqa: BLE001 - dans le doute, la copie est supprimée
            needed = False
        if expired or not needed:
            release_held(key)


def release_all_held(*, orphans: bool = False) -> None:
    """Arrêt de la file : le navigateur se ferme, plus aucun onglet ne lira ces copies. Au démarrage
    (``orphans``), les dossiers laissés par un arrêt brutal précédent sont aussi supprimés."""
    with _HELD_LOCK:
        keys = list(_HELD)
    for key in keys:
        release_held(key)
    if not orphans:
        return
    for orphan in Path(tempfile.gettempdir()).glob(f"{HELD_PREFIX}*"):
        try:
            if orphan.is_dir() and orphan.stat().st_uid == os.getuid():
                shutil.rmtree(orphan, ignore_errors=True)
        except OSError:
            continue
