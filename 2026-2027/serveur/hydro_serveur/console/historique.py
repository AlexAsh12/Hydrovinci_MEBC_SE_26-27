"""Historique de la console : series, trace GPS et export CSV, lus dans complet.db.

Toutes les fonctions prennent une connexion en lecture seule ; les routes en ouvrent une
par requete (ou par lot pour l'export), dans un fil a part, et la referment.
"""
import asyncio
import csv
import io
import math
import sqlite3
from datetime import datetime
from typing import Callable, Iterator
from zoneinfo import ZoneInfo

from starlette.requests import Request
from starlette.responses import JSONResponse, StreamingResponse
from starlette.routing import Route

from .. import base

POINTS_MAX = 5000
PERIODE_MAX_MS = 400 * 24 * 3600_000
POINTS_DEFAUT = 1000
CHAMPS_MAX = 20
LOT_CSV = 2000          # lignes par lot de l'export
NON_NUMERIQUES = base.LISTES | base.TEXTES


def champs() -> list[str]:
    """Champs numeriques "sorte.colonne", tries."""
    return sorted(f"{sorte}.{col}" for sorte, cols in base.COLONNES.items()
                  for col in cols if col not in NON_NUMERIQUES)


def _borner(debut_ms: int, fin_ms: int, points: int) -> tuple[int, int, int]:
    """Plafonne la periode (fin gardee, debut remonte) et le nombre de points."""
    return max(debut_ms, fin_ms - PERIODE_MAX_MS), fin_ms, max(1, min(points, POINTS_MAX))


def _separer(champs_demandes: list[str]) -> dict[str, list[str]]:
    """Champs regroupes par table ; ValueError si l'un n'est pas un champ numerique connu.
    Les noms viennent de la liste blanche, ils sont donc sans danger dans le SQL."""
    connus = set(champs())
    par_table: dict[str, list[str]] = {}
    for champ in champs_demandes:
        if champ not in connus:
            raise ValueError(f"champ inconnu : {champ}")
        sorte, col = champ.split(".")
        if col not in par_table.setdefault(sorte, []):
            par_table[sorte].append(col)
    return par_table


def series(conn, debut_ms: int, fin_ms: int, champs: list[str], points: int) -> dict:
    """Courbes par champ : {"ts": [...], "min": [...], "moy": [...], "max": [...]}.

    Si aucun champ n'a plus de `points` mesures dans la periode : valeurs brutes (min = moy =
    max). Sinon regroupement SQL par tranches de `pas = ceil((fin - debut + 1) / points)` ms ;
    le "ts" d'une tranche est son debut. Les valeurs NULL sont ignorees."""
    debut_ms, fin_ms, points = _borner(debut_ms, fin_ms, points)
    resultat = {}
    for sorte, cols in _separer(champs).items():
        comptes = conn.execute(
            f"SELECT {', '.join(f'COALESCE(SUM({c} IS NOT NULL), 0)' for c in cols)} "
            f"FROM {sorte} WHERE ts BETWEEN ? AND ?", (debut_ms, fin_ms)).fetchone()
        brut = max(comptes) <= points
        if brut:
            lignes = conn.execute(
                f"SELECT ts, {', '.join(cols)} FROM {sorte} WHERE ts BETWEEN ? AND ? "
                f"ORDER BY ts", (debut_ms, fin_ms))
        else:
            pas = -(-(fin_ms - debut_ms + 1) // points)
            agregats = ", ".join(f"MIN({c}), AVG({c}), MAX({c})" for c in cols)
            lignes = conn.execute(
                f"SELECT (ts - ?) / ? AS tranche, {agregats} FROM {sorte} "
                f"WHERE ts BETWEEN ? AND ? GROUP BY tranche ORDER BY tranche",
                (debut_ms, pas, debut_ms, fin_ms))
        sortie = {f"{sorte}.{c}": {"ts": [], "min": [], "moy": [], "max": []} for c in cols}
        for ligne in lignes:
            ts = ligne[0] if brut else debut_ms + ligne[0] * pas
            for i, c in enumerate(cols):
                s = sortie[f"{sorte}.{c}"]
                if brut:
                    v = ligne[1 + i]
                    if v is None:
                        continue
                    mini = moy = maxi = v
                else:
                    mini, moy, maxi = ligne[1 + 3 * i: 4 + 3 * i]
                    if moy is None:
                        continue
                s["ts"].append(ts)
                s["min"].append(mini)
                s["moy"].append(moy)
                s["max"].append(maxi)
        resultat.update(sortie)
    return resultat


def trace(conn, debut_ms: int, fin_ms: int, points: int) -> dict:
    """Positions GPS (fix >= 1) dans l'ordre du temps, un point sur n pour tenir dans
    `points` ; la decimation se fait en SQL."""
    debut_ms, fin_ms, points = _borner(debut_ms, fin_ms, points)
    condition = "ts BETWEEN ? AND ? AND fix >= 1 AND lat IS NOT NULL AND lon IS NOT NULL"
    (total,) = conn.execute(f"SELECT COUNT(*) FROM gps WHERE {condition}",
                            (debut_ms, fin_ms)).fetchone()
    n = max(1, math.ceil(total / points))
    lignes = conn.execute(
        f"SELECT ts, lat, lon, vit, cap FROM (SELECT ts, lat, lon, vit, cap, "
        f"ROW_NUMBER() OVER (ORDER BY ts, rowid) AS r FROM gps WHERE {condition}) "
        f"WHERE (r - 1) % ? = 0 ORDER BY r", (debut_ms, fin_ms, n))
    sortie = {"ts": [], "lat": [], "lon": [], "vit": [], "cap": []}
    for ligne in lignes:
        for cle, v in zip(sortie, ligne):
            sortie[cle].append(v)
    return sortie


def _colonnes_csv(sorte: str) -> tuple[str, ...]:
    if sorte not in base.COLONNES:
        raise ValueError(f"sorte inconnue : {sorte}")
    return base.COLONNES[sorte]


def _ecrire_csv(lignes: list[list]) -> str:
    tampon = io.StringIO()
    csv.writer(tampon, lineterminator="\n").writerows(lignes)
    return tampon.getvalue()


def entete_csv(sorte: str) -> str:
    return _ecrire_csv([["ts_ms", "heure", "source", *_colonnes_csv(sorte)]])


def lot_csv(conn, sorte: str, debut_ms: int, fin_ms: int, apres: tuple[int, int] | None,
            fuseau: str, taille: int = LOT_CSV) -> tuple[str, tuple[int, int] | None]:
    """Un lot de lignes CSV apres la position (ts, rowid) `apres`, et la position suivante
    (None quand il n'y a plus rien). Chaque lot est independant : la connexion peut etre
    fermee entre deux lots."""
    cols = _colonnes_csv(sorte)
    suite, params = "", [debut_ms, fin_ms]
    if apres is not None:
        suite = " AND (ts, rowid) > (?, ?)"
        params += list(apres)
    lignes = conn.execute(
        f"SELECT ts, rowid, source, {', '.join(cols)} FROM {sorte} "
        f"WHERE ts BETWEEN ? AND ?{suite} ORDER BY ts, rowid LIMIT ?",
        (*params, taille)).fetchall()
    if not lignes:
        return "", None
    zone = ZoneInfo(fuseau)
    sortie = [[l["ts"], datetime.fromtimestamp(l["ts"] / 1000, zone).isoformat(
        timespec="milliseconds"), l["source"], *(l[c] for c in cols)] for l in lignes]
    return _ecrire_csv(sortie), (lignes[-1]["ts"], lignes[-1]["rowid"])


def exporter_csv(conn, sorte: str, debut_ms: int, fin_ms: int,
                 fuseau: str = "Europe/Paris") -> Iterator[str]:
    """CSV d'une table : en-tete `ts_ms,heure,source,<colonnes>` puis les lignes par lots.
    `heure` est ISO 8601 avec decalage dans `fuseau` ; les listes gardent leur texte JSON."""
    yield entete_csv(sorte)
    apres = None
    while True:
        texte, apres = lot_csv(conn, sorte, debut_ms, fin_ms, apres, fuseau)
        if apres is None:
            return
        yield texte


# --- routes ---------------------------------------------------------------------------

class Parametre(Exception):
    pass


def _entier(request: Request, nom: str, defaut: int | None = None) -> int:
    brut = request.query_params.get(nom)
    if brut is None:
        if defaut is None:
            raise Parametre(f"{nom} : requis")
        return defaut
    try:
        return int(brut)
    except ValueError:
        raise Parametre(f"{nom} : entier attendu") from None


def _periode(request: Request) -> tuple[int, int]:
    debut, fin = _entier(request, "debut"), _entier(request, "fin")
    if debut >= fin:
        raise Parametre("debut doit preceder fin")
    return debut, fin


def _erreur(code: int, texte: str) -> JSONResponse:
    return JSONResponse({"erreur": texte}, status_code=code)


def _indisponible() -> JSONResponse:
    return _erreur(503, "base indisponible, reessayer")


def _lire(chemin, fonction: Callable, *args):
    """Ouvre la base en lecture, appelle fonction(conn, *args), referme (dans le meme fil)."""
    conn = base.ouvrir_lecture(chemin)
    try:
        return fonction(conn, *args)
    finally:
        conn.close()


async def _route_json(request: Request, fonction: Callable, *args) -> JSONResponse:
    try:
        resultat = await asyncio.to_thread(_lire, request.app.state.cfg.base_complete,
                                           fonction, *args)
    except sqlite3.OperationalError:
        return _indisponible()
    except ValueError as e:
        return _erreur(400, str(e))
    return JSONResponse(resultat)


async def route_champs(request: Request) -> JSONResponse:
    return JSONResponse(champs())


async def route_series(request: Request) -> JSONResponse:
    try:
        debut, fin = _periode(request)
        points = _entier(request, "points", POINTS_DEFAUT)
        demandes = [c.strip() for c in request.query_params.get("champs", "").split(",")]
        if demandes == [""]:
            raise Parametre("champs : au moins un champ")
        if len(demandes) > CHAMPS_MAX:
            raise Parametre(f"champs : {CHAMPS_MAX} au plus")
        _separer(demandes)
    except (Parametre, ValueError) as e:
        return _erreur(400, str(e))
    return await _route_json(request, series, debut, fin, demandes, points)


async def route_trace(request: Request) -> JSONResponse:
    try:
        debut, fin = _periode(request)
        points = _entier(request, "points", POINTS_DEFAUT)
    except Parametre as e:
        return _erreur(400, str(e))
    return await _route_json(request, trace, debut, fin, points)


async def route_export(request: Request):
    cfg = request.app.state.cfg
    try:
        debut, fin = _periode(request)
        sorte = request.query_params.get("sorte", "")
        entete = entete_csv(sorte)
    except (Parametre, ValueError) as e:
        return _erreur(400, str(e))

    def lot(apres):
        return _lire(cfg.base_complete, lot_csv, sorte, debut, fin, apres, cfg.fuseau)

    try:
        texte, apres = await asyncio.to_thread(lot, None)   # le 503 se decide avant d'envoyer
    except sqlite3.OperationalError:
        return _indisponible()

    async def flux():
        nonlocal texte, apres
        yield entete
        while apres is not None:
            yield texte
            texte, apres = await asyncio.to_thread(lot, apres)

    return StreamingResponse(
        flux(), media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{sorte}_{debut}_{fin}.csv"'})


routes = [
    Route("/api/champs", route_champs),
    Route("/api/series", route_series),
    Route("/api/trace", route_trace),
    Route("/api/export.csv", route_export),
]
