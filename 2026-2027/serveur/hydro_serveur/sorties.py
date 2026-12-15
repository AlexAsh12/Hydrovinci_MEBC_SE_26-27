"""Sorties : detection des periodes ou le bateau bouge, nom, edition, publication.

Une sortie automatique (manuelle = 0) est recalculee a chaque mise a jour ; des qu'une
personne la touche (modifier, publier) elle passe manuelle = 1 et n'est plus redecoupee.
Chaque fonction qui ecrit est une operation complete et valide sa transaction.
"""

import math
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from .base import lire

SEUIL_MS = 0.5144                # 1 noeud, en m/s
PAUSE_MS = 15 * 60 * 1000
DUREE_MIN_MS = 2 * 60 * 1000
RAYON_TERRE_M = 6_371_000

_COLONNES = "id, debut_ms, fin_ms, nom, manuelle, publiee, distance_m, vmax_ms"


class ErreurSortie(Exception):
    """Sortie inconnue ou bornes incoherentes."""


def detecter(points: list[tuple[int, float]]) -> list[tuple[int, int]]:
    """Intervalles (debut, fin) ou la vitesse depasse le seuil, coupes apres PAUSE_MS."""
    groupes: list[list[int]] = []
    for ts, vit in points:
        if vit <= SEUIL_MS:
            continue
        if groupes and ts - groupes[-1][1] <= PAUSE_MS:
            groupes[-1][1] = ts
        else:
            groupes.append([ts, ts])
    return [(d, f) for d, f in groupes if f - d >= DUREE_MIN_MS]


def _haversine(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * RAYON_TERRE_M * math.asin(math.sqrt(a))


def resumer(points: list[tuple[int, float, float, float]]) -> tuple[float, float]:
    """(distance_m, vmax_ms) pour des points (ts, lat, lon, vit) dans l'ordre."""
    distance = sum(_haversine(a[1], a[2], b[1], b[2]) for a, b in zip(points, points[1:]))
    vmax = max((p[3] for p in points), default=0.0)
    return distance, vmax


def nom_auto(debut_ms: int, fuseau: str, prefixe: str = "Sortie du") -> str:
    t = datetime.fromtimestamp(debut_ms / 1000, tz=timezone.utc).astimezone(ZoneInfo(fuseau))
    return f"{prefixe} {t:%d/%m/%Y %H:%M}"


def _fini(v) -> bool:
    """Vrai pour un nombre fini : une ligne ancienne de la base (d'avant R23) peut porter du
    texte, un infini ou un entier demesure."""
    if isinstance(v, bool):
        return False
    if isinstance(v, int):
        return abs(v) <= 2**53
    return isinstance(v, float) and math.isfinite(v)


def _points_vitesse(conn, a: int, b: int) -> list[tuple[int, float]]:
    return [(e["ts"], e["vit"]) for e in lire(conn, a, b, ["gps"])
            if e.get("fix") == 1 and _fini(e.get("vit"))]


def _points_trace(conn, a: int, b: int) -> list[tuple[int, float, float, float]]:
    return [(e["ts"], e["lat"], e["lon"], e["vit"] if _fini(e.get("vit")) else 0.0)
            for e in lire(conn, a, b, ["gps"])
            if e.get("fix") == 1 and _fini(e.get("lat")) and _fini(e.get("lon"))]


def _resume_de(conn, debut_ms: int, fin_ms: int) -> tuple[float, float]:
    return resumer(_points_trace(conn, debut_ms, fin_ms))


def _touche(a1: int, a2: int, b1: int, b2: int) -> bool:
    return a1 <= b2 and b1 <= a2


def mettre_a_jour(conn, debut_ms: int, fin_ms: int, fuseau: str) -> None:
    """Recalcule les sorties automatiques autour de [debut_ms, fin_ms]."""
    with conn:
        bas, haut = debut_ms - PAUSE_MS, fin_ms + PAUSE_MS
        autos = [dict(r) for r in conn.execute(
            "SELECT id, debut_ms, fin_ms, nom FROM sorties "
            "WHERE manuelle = 0 AND debut_ms <= ? AND fin_ms >= ? ORDER BY debut_ms", (haut, bas))]
        for s in autos:
            bas, haut = min(bas, s["debut_ms"]), max(haut, s["fin_ms"])
        manuelles = [(r["debut_ms"], r["fin_ms"]) for r in conn.execute(
            "SELECT debut_ms, fin_ms FROM sorties WHERE manuelle = 1 AND debut_ms <= ? AND fin_ms >= ?",
            (haut, bas))]
        intervalles = [(d, f) for d, f in detecter(_points_vitesse(conn, bas, haut))
                       if not any(_touche(d, f, m1, m2) for m1, m2 in manuelles)]
        reprises: set[int] = set()
        for d, f in intervalles:
            reprise = next((s for s in autos
                            if s["id"] not in reprises and _touche(d, f, s["debut_ms"], s["fin_ms"])), None)
            distance, vmax = _resume_de(conn, d, f)
            if reprise is None:
                conn.execute("INSERT INTO sorties (debut_ms, fin_ms, nom, manuelle, publiee, distance_m, vmax_ms) "
                             "VALUES (?, ?, ?, 0, 0, ?, ?)", (d, f, nom_auto(d, fuseau), distance, vmax))
            else:
                reprises.add(reprise["id"])
                conn.execute("UPDATE sorties SET debut_ms = ?, fin_ms = ?, distance_m = ?, vmax_ms = ? WHERE id = ?",
                             (d, f, distance, vmax, reprise["id"]))
        for s in autos:
            if s["id"] not in reprises:
                conn.execute("DELETE FROM sorties WHERE id = ?", (s["id"],))


def _existante(conn, sortie_id: int) -> dict:
    ligne = conn.execute(f"SELECT {_COLONNES} FROM sorties WHERE id = ?", (sortie_id,)).fetchone()
    if ligne is None:
        raise ErreurSortie(f"sortie inconnue : {sortie_id}")
    return dict(ligne)


def modifier(conn, sortie_id: int, *, nom: str | None = None,
             debut_ms: int | None = None, fin_ms: int | None = None) -> None:
    """Change nom et/ou bornes ; la sortie devient manuelle et son resume est recalcule."""
    with conn:
        s = _existante(conn, sortie_id)
        nom = s["nom"] if nom is None else nom
        debut = s["debut_ms"] if debut_ms is None else debut_ms
        fin = s["fin_ms"] if fin_ms is None else fin_ms
        if fin <= debut:
            raise ErreurSortie("la fin doit etre apres le debut")
        distance, vmax = _resume_de(conn, debut, fin)
        conn.execute("UPDATE sorties SET nom = ?, debut_ms = ?, fin_ms = ?, manuelle = 1, "
                     "distance_m = ?, vmax_ms = ? WHERE id = ?", (nom, debut, fin, distance, vmax, sortie_id))


def publier(conn, sortie_id: int, publiee: bool) -> None:
    with conn:
        _existante(conn, sortie_id)
        conn.execute("UPDATE sorties SET publiee = ?, manuelle = 1 WHERE id = ?", (1 if publiee else 0, sortie_id))


def creer_direct(conn, debut_ms: int, fin_ms: int, fuseau: str) -> int | None:
    """Sortie publiee couvrant un Direct public ; None s'il n'y a aucun point GPS valide."""
    with conn:
        points = _points_trace(conn, debut_ms, fin_ms)
        if not points:
            return None
        distance, vmax = resumer(points)
        curseur = conn.execute(
            "INSERT INTO sorties (debut_ms, fin_ms, nom, manuelle, publiee, distance_m, vmax_ms) "
            "VALUES (?, ?, ?, 1, 1, ?, ?)",
            (debut_ms, fin_ms, nom_auto(debut_ms, fuseau, "Direct du"), distance, vmax))
        return curseur.lastrowid


def lister(conn) -> list[dict]:
    return [dict(r) for r in conn.execute(f"SELECT {_COLONNES} FROM sorties ORDER BY debut_ms")]
