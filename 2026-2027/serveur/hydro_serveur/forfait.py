"""Forfait 4G du bateau : ce qu'il reste, d'apres les octets que le bateau compte lui-meme.

Le bateau envoie dans chaque evenement "reseau" le total passe par la 4G depuis toujours
("octets_4g"). L'operateur, lui, ne repond pas a un programme : l'equipe donne donc la taille
du forfait, son jour de renouvellement et, pour se recaler, le reste lu sur le compte."""
import json
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

GO = 10**9                        # les operateurs comptent en Go de 1000 Mo
FORFAIT_MAX_GO = 2000
JOURS = range(1, 29)              # 29, 30 et 31 n'existent pas chaque mois
CLE = "forfait_4g"                # reglage de la console


@dataclass(frozen=True)
class Forfait:
    total_go: float
    jour: int                             # jour du mois ou le forfait repart
    releve_ms: int | None = None          # heure du reste lu sur le compte
    releve_octets: int | None = None      # ce reste
    releve_compteur: int | None = None    # compteur du bateau a ce moment


def lire(texte: str | None) -> Forfait | None:
    return None if texte is None else Forfait(**json.loads(texte))


def ecrire(f: Forfait) -> str:
    return json.dumps(asdict(f))


def renouvellement(jour: int, maintenant: int, fuseau: str) -> tuple[int, int]:
    """(dernier, prochain) renouvellement, a minuit heure locale, en ms UTC."""
    ici = datetime.fromtimestamp(maintenant / 1000, ZoneInfo(fuseau))
    dernier = ici.replace(day=jour, hour=0, minute=0, second=0, microsecond=0)
    if dernier > ici:
        dernier = (dernier.replace(day=1) - timedelta(days=1)).replace(day=jour)
    prochain = (dernier.replace(day=1) + timedelta(days=32)).replace(day=jour)
    return tuple(round(d.timestamp() * 1000) for d in (dernier, prochain))


def compteur(conn, avant_ms: int | None = None) -> tuple[int, int] | None:
    """(heure, octets) du dernier compteur recu (avant avant_ms) ; None si le bateau n'en a
    jamais envoye."""
    r = conn.execute(
        "SELECT ts, json_extract(json, '$.octets_4g') AS n FROM evenements "
        "WHERE t = 'reseau' AND ts <= ? AND json_extract(json, '$.octets_4g') IS NOT NULL "
        "ORDER BY ts DESC LIMIT 1", (2**62 if avant_ms is None else avant_ms,)).fetchone()
    return None if r is None or not isinstance(r["n"], int) else (r["ts"], r["n"])


def premier_compteur(conn, apres_ms: int) -> tuple[int, int] | None:
    r = conn.execute(
        "SELECT ts, json_extract(json, '$.octets_4g') AS n FROM evenements "
        "WHERE t = 'reseau' AND ts >= ? AND json_extract(json, '$.octets_4g') IS NOT NULL "
        "ORDER BY ts LIMIT 1", (apres_ms,)).fetchone()
    return None if r is None or not isinstance(r["n"], int) else (r["ts"], r["n"])


def _passe(avant: int, apres: int) -> int:
    """Octets passes entre deux compteurs ; plus petit : compteur du bateau reparti de zero."""
    return apres - avant if apres >= avant else apres


def bilan(conn, f: Forfait, maintenant: int, fuseau: str) -> dict:
    """Ce qu'il reste. "reste_octets" est None tant que le bateau n'a envoye aucun compteur."""
    dernier, prochain = renouvellement(f.jour, maintenant, fuseau)
    total = round(f.total_go * GO)
    resultat = {"total_octets": total, "jour": f.jour, "renouvellement_ms": prochain,
                "releve_ms": f.releve_ms, "reste_octets": None, "mesure_ms": None}
    actuel = compteur(conn)
    if actuel is None:
        return resultat
    if f.releve_ms is not None and f.releve_ms >= dernier:
        reste = f.releve_octets - _passe(f.releve_compteur, actuel[1])
    else:
        depart = compteur(conn, dernier) or premier_compteur(conn, dernier)
        reste = total - _passe(depart[1], actuel[1])
    return {**resultat, "reste_octets": max(0, reste), "mesure_ms": actuel[0]}
