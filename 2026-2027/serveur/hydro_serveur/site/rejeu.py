"""Sorties publiees et trace du direct, lues dans public.db en lecture seule.

public.db ne contient que les champs autorises ; chaque requete ne lit en plus que les bornes
d'une sortie presente dans la table `sorties`, ou le direct en cours. Une sortie retiree n'est
plus lisible des la requete suivante."""
import json
import math
import sqlite3
from contextlib import closing
from pathlib import Path

from ..base import ouvrir_lecture
from ..public import nombre

TRANCHE_MS = 300_000
TRACE_POINTS = 1500
ECART_TRACE_MS = 15_000        # trou plus long : la ligne est coupee
TS_MAX = 2**62
# table -> (colonnes, ecart minimal en ms entre deux mesures envoyees)
TABLES = {
    "gps": (("lat", "lon", "cap"), 400),
    "vitesse": (("ms",), 400),
    "imu": (("roulis", "tangage", "cap"), 190),
    "batteries": (("liste", "max"), 5000),
}
# nom, lat_sud, lat_nord, lon_ouest, lon_est
LIEUX = (("Monaco", 43.60, 43.86, 7.25, 7.60),
         ("Lac de Côme", 45.70, 46.28, 8.95, 9.60),
         ("Nanterre", 48.84, 48.97, 2.08, 2.225),
         ("Paris", 48.81, 48.905, 2.225, 2.475))
_SORTIES = "SELECT id, debut_ms, fin_ms, nom, distance_m, vmax_ms FROM sorties"


def lieu(lat, lon) -> str | None:
    if nombre(lat) and nombre(lon):
        for nom, s, n, o, e in LIEUX:
            if s <= lat <= n and o <= lon <= e:
                return nom
    return None


def _decrire(conn: sqlite3.Connection, s: sqlite3.Row) -> dict:
    p = conn.execute("SELECT lat, lon FROM gps WHERE ts BETWEEN ? AND ? ORDER BY ts LIMIT 1",
                     (s["debut_ms"], s["fin_ms"])).fetchone()
    return {"id": s["id"], "nom": s["nom"], "debut_ms": s["debut_ms"], "fin_ms": s["fin_ms"],
            "distance_m": s["distance_m"], "vmax_ms": s["vmax_ms"],
            "lieu": lieu(*p) if p else None}


def _sortie(conn: sqlite3.Connection, ident: int) -> sqlite3.Row | None:
    return conn.execute(_SORTIES + " WHERE id = ?", (ident,)).fetchone()


def _trace(conn: sqlite3.Connection, debut_ms: int, fin_ms: int) -> list:
    """[ts, lat, lon] dans l'ordre, environ TRACE_POINTS au plus ; None marque un trou."""
    lignes = conn.execute("SELECT ts, lat, lon FROM gps WHERE ts BETWEEN ? AND ? ORDER BY ts",
                          (debut_ms, fin_ms)).fetchall()
    pas = max(1, math.ceil(len(lignes) / TRACE_POINTS))
    points: list = []
    avant = None
    for i, (ts, lat, lon) in enumerate(lignes):
        trou = avant is not None and ts - avant > ECART_TRACE_MS
        avant = ts
        if trou:
            points.append(None)
        if trou or i % pas == 0 or i == len(lignes) - 1:
            points.append([ts, lat, lon])
    return points


def lister(base: Path) -> list[dict]:
    """Sorties publiees, la plus recente d'abord."""
    with closing(ouvrir_lecture(base)) as conn:
        return [_decrire(conn, s)
                for s in conn.execute(_SORTIES + " ORDER BY debut_ms DESC").fetchall()]


def trouver(base: Path, ident: int) -> tuple | None:
    """Ligne de la sortie si elle est publiee ; change si l'equipe la renomme ou la recoupe."""
    with closing(ouvrir_lecture(base)) as conn:
        s = _sortie(conn, ident)
        return None if s is None else tuple(s)


def dans_la_sortie(sortie: tuple, n: int) -> bool:
    _, debut_ms, fin_ms, *_ = sortie
    return debut_ms + n * TRANCHE_MS <= fin_ms


def lire_sortie(base: Path, ident: int) -> dict | None:
    with closing(ouvrir_lecture(base)) as conn:
        s = _sortie(conn, ident)
        if s is None:
            return None
        return {**_decrire(conn, s), "tranche_ms": TRANCHE_MS,
                "trace": _trace(conn, s["debut_ms"], s["fin_ms"])}


def balises(base: Path) -> list[dict]:
    """Balises du parcours, si l'equipe les montre au public."""
    with closing(ouvrir_lecture(base)) as conn:
        return [dict(b) for b in conn.execute("SELECT nom, lat, lon, couleur FROM balises")]


def trace_direct(base: Path, depuis_ms: int) -> list:
    with closing(ouvrir_lecture(base)) as conn:
        return _trace(conn, depuis_ms, TS_MAX)


def lire_tranche(base: Path, ident: int, n: int) -> dict | None:
    """Mesures de la n-ieme tranche de TRANCHE_MS ; None hors de la sortie. Colonnes
    paralleles : {"gps": {"ts": [...], "lat": [...], ...}, ...}."""
    with closing(ouvrir_lecture(base)) as conn:
        s = _sortie(conn, ident)
        if s is None:
            return None
        debut = s["debut_ms"] + n * TRANCHE_MS
        if debut > s["fin_ms"]:
            return None
        fin = min(debut + TRANCHE_MS - 1, s["fin_ms"])
        sortie = {}
        for table, (colonnes, ecart) in TABLES.items():
            series = {c: [] for c in ("ts", *colonnes)}
            avant = -math.inf
            for ligne in conn.execute(f"SELECT ts, {', '.join(colonnes)} FROM {table} "
                                      "WHERE ts BETWEEN ? AND ? ORDER BY ts", (debut, fin)):
                if ligne["ts"] - avant < ecart:
                    continue
                avant = ligne["ts"]
                series["ts"].append(ligne["ts"])
                for c in colonnes:
                    series[c].append(json.loads(ligne[c]) if c == "liste" else ligne[c])
            sortie[table] = series
        return sortie
