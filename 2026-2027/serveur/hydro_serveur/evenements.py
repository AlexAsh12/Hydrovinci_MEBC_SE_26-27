"""Lecture des evenements : lignes JSON et fichiers de la boite noire."""
import gzip
import hashlib
import json
import re
import zlib
from pathlib import Path

NOM_VALIDE = re.compile(r"^boite_(\d{6})_[0-9-]+\.jsonl(\.gz)?$")
SORTES_TYPEES = ("imu", "mouv", "vitesse", "gps", "bms", "temp", "power")
MS_MAX = 2**53   # borne de up et ts (ms) : au-dela, plus une heure plausible ni un nombre exact


def _ms(v) -> bool:
    """Vrai pour un entier (pas un bool) de [0, MS_MAX[ : un up ou un ts utilisable."""
    return isinstance(v, int) and not isinstance(v, bool) and 0 <= v < MS_MAX


def lire_ligne(ligne: str | bytes) -> dict | None:
    """Objet JSON avec un champ "t" chaine, sinon None. Ne leve jamais."""
    try:
        obj = json.loads(ligne)
    except (ValueError, RecursionError):  # JSON casse, octets non UTF-8, ou trop imbrique
        return None
    if isinstance(obj, dict) and isinstance(obj.get("t"), str):
        return obj
    return None


def _ouvrir(chemin: Path):
    if chemin.suffix == ".gz":
        return gzip.open(chemin, "rb")
    return open(chemin, "rb")


def lire_fichier(chemin: Path) -> list[dict]:
    """Evenements du fichier, dans l'ordre ; ignore les lignes abimees et celles dont "up"
    n'est pas un entier de [0, MS_MAX[. Un "ts" qui n'en est pas un est retire, la ligne reste
    (l'heure la redonne a partir de up).

    Un .gz tronque rend ce qui a pu etre lu.
    """
    chemin = Path(chemin)
    evenements = []
    try:
        with _ouvrir(chemin) as f:
            for ligne in f:
                ev = lire_ligne(ligne)
                if ev is None:
                    continue
                if not _ms(ev.get("up")):
                    continue
                if "ts" in ev and not _ms(ev["ts"]):
                    del ev["ts"]
                evenements.append(ev)
    except (EOFError, OSError, zlib.error):
        pass
    return evenements


def premiere_ligne(chemin: Path) -> bytes:
    """Premiere ligne decompressee, sans fin de ligne ; b"" si le fichier est vide."""
    with _ouvrir(Path(chemin)) as f:
        ligne = f.readline()
    if ligne.endswith(b"\n"):
        ligne = ligne[:-1]
        if ligne.endswith(b"\r"):
            ligne = ligne[:-1]
    return ligne


def empreinte(chemin: Path) -> str:
    """sha256 hexadecimal des octets du fichier tel quel."""
    h = hashlib.sha256()
    with open(chemin, "rb") as f:
        for bloc in iter(lambda: f.read(1 << 20), b""):
            h.update(bloc)
    return h.hexdigest()
