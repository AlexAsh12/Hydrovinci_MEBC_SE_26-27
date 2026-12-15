"""Import des fichiers de la boite noire dans complet.db.

La boite noire est la seule donnee irremplacable : un fichier archive n'est
jamais modifie ni efface, l'import ne cree pas de doublon, et les lignes de
la boite remplacent celles du direct sur la meme periode.
"""
import hashlib
import logging
import os
import re
import shutil
import sqlite3
import zlib
from dataclasses import dataclass
from pathlib import Path

from .base import effacer, effacer_fichier, inserer
from .evenements import NOM_VALIDE, empreinte, lire_fichier, premiere_ligne
from .horloge import InfoFichier, allumages, decalage_groupe, decalage_propre

journal = logging.getLogger(__name__)

# Erreurs propres a une ligne : elle est sautee. Une autre erreur (disque plein, base
# verrouillee : sqlite3.OperationalError) arrete l'import et annule sa transaction.
_ERREURS_DE_LIGNE = (ValueError, TypeError, OverflowError, sqlite3.InterfaceError,
                     sqlite3.ProgrammingError, sqlite3.DataError, sqlite3.IntegrityError)


class ErreurImport(Exception):
    pass


@dataclass
class Resultat:
    fichier_id: int
    statut: str                      # "importe" | "deja_la" | "remplace" | "a_dater"
    plages: list[tuple[int, int]]    # periodes (ms UTC) reecrites, tous fichiers du groupe compris


def _suffixe(nom: str) -> str:
    return ".jsonl.gz" if nom.endswith(".gz") else ".jsonl"


def _sync_dossier(dossier: Path) -> None:
    """Rend durable le renommage (POSIX seulement : Windows n'ouvre pas un dossier)."""
    if os.name == "nt":
        return
    fd = os.open(dossier, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _archiver(chemin: Path, dossier_archive: Path, sha: str) -> str:
    """Copie le fichier dans l'archive sans jamais rien ecraser ; rend le nom archive."""
    dossier_archive.mkdir(parents=True, exist_ok=True)
    suffixe = _suffixe(chemin.name)
    candidats = [chemin.name, f"{chemin.name[:-len(suffixe)]}_{sha[:8]}{suffixe}"]
    for nom in candidats:
        cible = dossier_archive / nom
        if not cible.exists():
            tmp = dossier_archive / (nom + ".tmp")
            with open(chemin, "rb") as src, open(tmp, "wb") as dst:
                shutil.copyfileobj(src, dst)
                dst.flush()
                os.fsync(dst.fileno())
            if empreinte(tmp) != sha:
                tmp.unlink()
                raise ErreurImport("copie d'archive differente de l'original")
            os.replace(tmp, cible)
            _sync_dossier(dossier_archive)
            return nom
        if empreinte(cible) == sha:
            return nom
    raise ErreurImport("archive : nom deja pris par un autre contenu")


def _fiches(conn) -> list[InfoFichier]:
    return [InfoFichier(r["id"], r["numero"], r["up_debut"], r["up_fin"],
                        r["decalage_propre"], r["decalage_main"])
            for r in conn.execute("SELECT * FROM fichiers")]


def _inserer_lignes(conn, evenements: list[dict], fichier_id: int, archive: str) -> None:
    """Insere les lignes d'un fichier une par une : une ligne refusee est sautee sans arreter
    les autres ni la transaction ; un seul message par fichier."""
    sautees, premiere = 0, None
    for ev in evenements:
        try:
            inserer(conn, [ev], "boite", fichier_id)
        except _ERREURS_DE_LIGNE as e:
            sautees += 1
            premiere = premiere or e
    if sautees:
        journal.warning("%s : %d ligne(s) non enregistree(s), la premiere : %s : %s",
                        archive, sautees, type(premiere).__name__, premiere)


def _regrouper(conn, fichier_id: int, forces: set[int], dossier_archive: Path):
    """Recalcule l'heure du groupe (allumage) du fichier et reecrit ce qui a change.

    Rend la liste des plages (ts_min, ts_max) reecrites, par numero."""
    groupe = next((g for g in allumages(_fiches(conn)) if any(f.id == fichier_id for f in g)))
    decalage, origine = decalage_groupe(groupe)
    plages = []
    for f in groupe:
        ancien = conn.execute("SELECT decalage, archive FROM fichiers WHERE id = ?",
                              (f.id,)).fetchone()
        if f.id not in forces and ancien["decalage"] == decalage:
            continue
        effacer_fichier(conn, f.id)
        if decalage is None:
            conn.execute("UPDATE fichiers SET decalage = NULL, origine = NULL, "
                         "ts_debut = NULL, ts_fin = NULL WHERE id = ?", (f.id,))
            continue
        evenements = [{**e, "ts": e["up"] + decalage}
                      for e in lire_fichier(dossier_archive / ancien["archive"])]
        if not evenements:
            raise ErreurImport("archive illisible : " + ancien["archive"])
        ts_min = min(e["ts"] for e in evenements)
        ts_max = max(e["ts"] for e in evenements)
        effacer(conn, ts_min, ts_max, source="direct")
        _inserer_lignes(conn, evenements, f.id, ancien["archive"])
        conn.execute("UPDATE fichiers SET decalage = ?, origine = ?, ts_debut = ?, ts_fin = ? "
                     "WHERE id = ?", (decalage, origine, ts_min, ts_max, f.id))
        plages.append((ts_min, ts_max))
    return plages


def importer(conn, chemin: Path, dossier_archive: Path, maintenant_ms: int) -> Resultat:
    chemin, dossier_archive = Path(chemin), Path(dossier_archive)
    # un fichier d'archive renomme par _archiver porte "_<sha8>" avant ".jsonl"
    m = NOM_VALIDE.match(re.sub(r"_[0-9a-f]{8}(\.jsonl(\.gz)?)$", r"\1", chemin.name))
    if not m:
        raise ErreurImport("nom de fichier refuse")
    evenements = lire_fichier(chemin)
    if not evenements:
        raise ErreurImport("fichier vide ou illisible")
    try:
        cle = hashlib.sha256(premiere_ligne(chemin)).hexdigest()
    except (EOFError, OSError, zlib.error) as e:
        raise ErreurImport("fichier vide ou illisible") from e
    sha = empreinte(chemin)
    ups = [e["up"] for e in evenements]
    up_debut, up_fin = min(ups), max(ups)

    with conn:
        vu = conn.execute("SELECT id, sha256, up_fin FROM fichiers WHERE cle = ?",
                          (cle,)).fetchone()
        if vu is not None and vu["sha256"] == sha:
            return Resultat(vu["id"], "deja_la", [])
        archive = _archiver(chemin, dossier_archive, sha)
        if vu is not None and up_fin < vu["up_fin"]:
            # ancien fichier partiel arrive apres le complet : archive, base inchangee
            return Resultat(vu["id"], "deja_la", [])
        valeurs = (chemin.name, archive, sha, int(m.group(1)), up_debut, up_fin,
                   decalage_propre(evenements))
        if vu is None:
            cur = conn.execute(
                "INSERT INTO fichiers (cle, nom, archive, sha256, numero, up_debut, up_fin, "
                "decalage_propre, importe_ms) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (cle, *valeurs, maintenant_ms))
            fichier_id, statut = cur.lastrowid, "importe"
        else:
            fichier_id, statut = vu["id"], "remplace"
            conn.execute(
                "UPDATE fichiers SET nom = ?, archive = ?, sha256 = ?, numero = ?, up_debut = ?, "
                "up_fin = ?, decalage_propre = ?, importe_ms = ? WHERE id = ?",
                (*valeurs, maintenant_ms, fichier_id))
        plages = _regrouper(conn, fichier_id, {fichier_id}, dossier_archive)
        if conn.execute("SELECT decalage FROM fichiers WHERE id = ?",
                        (fichier_id,)).fetchone()["decalage"] is None:
            statut = "a_dater"
    return Resultat(fichier_id, statut, plages)


def dater(conn, fichier_id: int, debut_ms: int, dossier_archive: Path) -> list[tuple[int, int]]:
    """Date a la main un fichier sans heure ; rend les plages reecrites."""
    fiche = conn.execute("SELECT up_debut FROM fichiers WHERE id = ?", (fichier_id,)).fetchone()
    if fiche is None:
        raise ErreurImport("fichier inconnu")
    with conn:
        groupe = next(g for g in allumages(_fiches(conn)) if any(f.id == fichier_id for f in g))
        if decalage_groupe(groupe)[1] == "horloge":
            raise ErreurImport("fichier deja date par l'horloge du bateau")
        conn.execute("UPDATE fichiers SET decalage_main = ? WHERE id = ?",
                     (debut_ms - fiche["up_debut"], fichier_id))
        return _regrouper(conn, fichier_id, {fichier_id}, Path(dossier_archive))


def fichiers(conn) -> list[dict]:
    """Fiches des fichiers importes, par numero."""
    return [{"id": r["id"], "nom": r["nom"], "numero": r["numero"], "ts_debut": r["ts_debut"],
             "ts_fin": r["ts_fin"], "origine": r["origine"], "a_dater": r["decalage"] is None}
            for r in conn.execute("SELECT * FROM fichiers ORDER BY numero")]
