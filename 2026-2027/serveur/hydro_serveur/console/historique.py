"""Historique de la console : series, trace GPS et export CSV, lus dans complet.db.

Toutes les fonctions prennent une connexion en lecture seule ; les routes en ouvrent une
par requete (ou par lot pour l'export), dans un fil a part, et la referment.
"""
import asyncio
import csv
import io
import json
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
IDS_BMS = (1, 2, 3, 4)  # batteries connues : "bms1." a "bms4."
ANGLES = {"imu.cap": 36000, "gps.cap": 360}   # caps : moyenne circulaire ; valeur d'un tour
INSTANT_MS = 10_000     # /api/instant : rien de plus vieux
MESURES_BMS = ("ok", "id")   # seules colonnes d'une ligne de BMS a ok = 0 qui valent quelque chose


def _groupes() -> dict[str, tuple[str, int | None, tuple[str, ...]]]:
    """Prefixe des champs -> (table, id de BMS ou None, colonnes numeriques). Les deux BMS
    sont dans la meme table : chacun a son prefixe, "bms1", "bms2"..."""
    groupes = {}
    for sorte, cols in base.COLONNES.items():
        numeriques = tuple(c for c in cols if c not in NON_NUMERIQUES)
        if sorte == "bms":
            for n in IDS_BMS:
                groupes[f"bms{n}"] = ("bms", n, tuple(c for c in numeriques if c != "id"))
        else:
            groupes[sorte] = (sorte, None, numeriques)
    return groupes


GROUPES = _groupes()


def champs() -> list[str]:
    """Champs numeriques "prefixe.colonne", tries."""
    return sorted(f"{prefixe}.{col}" for prefixe, (_, _, cols) in GROUPES.items()
                  for col in cols)


def _borner(debut_ms: int, fin_ms: int, points: int) -> tuple[int, int, int]:
    """Plafonne la periode (fin gardee, debut remonte) et le nombre de points."""
    return max(debut_ms, fin_ms - PERIODE_MAX_MS), fin_ms, max(1, min(points, POINTS_MAX))


def _separer(champs_demandes: list[str]) -> dict[str, list[str]]:
    """Champs regroupes par prefixe ; ValueError si l'un n'est pas un champ numerique connu.
    Les noms viennent de la liste blanche, ils sont donc sans danger dans le SQL (l'id d'un
    BMS, lui, est passe en parametre)."""
    connus = set(champs())
    par_prefixe: dict[str, list[str]] = {}
    for champ in champs_demandes:
        if champ not in connus:
            raise ValueError(f"champ inconnu : {champ}")
        prefixe, col = champ.split(".")
        if col not in par_prefixe.setdefault(prefixe, []):
            par_prefixe[prefixe].append(col)
    return par_prefixe


def _trigo(conn) -> None:
    """SIN et COS pour la moyenne des caps : fonctions de sqlite quand il les a (option de
    compilation), sinon celles de Python."""
    try:
        conn.execute("SELECT SIN(0), COS(0)")
    except sqlite3.OperationalError:
        conn.create_function("SIN", 1, math.sin, deterministic=True)
        conn.create_function("COS", 1, math.cos, deterministic=True)


def _cap_moyen(sinus: float | None, cosinus: float | None, tour: int) -> float | None:
    if sinus is None or cosinus is None:
        return None
    return math.atan2(sinus, cosinus) / (2 * math.pi) * tour % tour


def series(conn, debut_ms: int, fin_ms: int, champs: list[str], points: int) -> dict:
    """Courbes par champ : {"ts": [...], "min": [...], "moy": [...], "max": [...]}.

    Si aucun champ n'a plus de `points` mesures dans la periode : valeurs brutes (min = moy =
    max). Sinon regroupement SQL par tranches de `pas = ceil((fin - debut + 1) / points)` ms ;
    le "ts" d'une tranche est son debut. Les valeurs NULL sont ignorees. Pour un cap
    (ANGLES), seules les valeurs valides (>= 0 ; le bateau ecrit -1 pour une route GPS
    invalide) comptent : "moy" est leur moyenne circulaire (atan2 des moyennes des sinus et
    cosinus : une tranche qui passe par le nord ne donne pas 180), "min" et "max" leurs
    extremes ; une tranche sans aucune valeur valide garde les valeurs enregistrees (-1).
    "bmsN.x" ne lit que les lignes du BMS d'id N ; comme dans le direct, ses mesures d'une
    ligne a ok != 1 (BMS hors ligne) sont ignorees ("bmsN.ok" garde toutes les lignes)."""
    debut_ms, fin_ms, points = _borner(debut_ms, fin_ms, points)
    resultat = {}
    for prefixe, cols in _separer(champs).items():
        table, ident, _ = GROUPES[prefixe]
        condition, params = "ts BETWEEN ? AND ?", [debut_ms, fin_ms]
        # valeur lue de chaque colonne : NULL pour une mesure d'un BMS hors ligne
        val = {c: c for c in cols}
        if ident is not None:
            condition += " AND id = ?"
            params.append(ident)
            val = {c: c if c in MESURES_BMS else f"CASE WHEN ok = 1 THEN {c} END" for c in cols}
        comptes = conn.execute(
            f"SELECT {', '.join(f'COALESCE(SUM({val[c]} IS NOT NULL), 0)' for c in cols)} "
            f"FROM {table} WHERE {condition}", params).fetchone()
        brut = max(comptes) <= points
        angles = {c: ANGLES[f"{prefixe}.{c}"] for c in cols if f"{prefixe}.{c}" in ANGLES}
        rang = {c: k for k, c in enumerate(angles)}
        if brut:
            lignes = conn.execute(
                f"SELECT ts, {', '.join(val[c] for c in cols)} FROM {table} WHERE {condition} "
                f"ORDER BY ts", params)
        else:
            pas = -(-(fin_ms - debut_ms + 1) // points)
            agregats = ", ".join(f"MIN({val[c]}), AVG({val[c]}), MAX({val[c]})" for c in cols)
            facteurs = []                          # 2 pi / tour, en parametres
            if angles:
                _trigo(conn)
                for c, tour in angles.items():
                    v = f"CASE WHEN {c} >= 0 THEN {c} END"     # valides seulement
                    agregats += f", AVG(SIN({v} * ?)), AVG(COS({v} * ?)), MIN({v}), MAX({v})"
                    facteurs += [2 * math.pi / tour] * 2
            lignes = conn.execute(
                f"SELECT (ts - ?) / ? AS tranche, {agregats} FROM {table} "
                f"WHERE {condition} GROUP BY tranche ORDER BY tranche",
                [debut_ms, pas, *facteurs, *params])
        sortie = {f"{prefixe}.{c}": {"ts": [], "min": [], "moy": [], "max": []} for c in cols}
        for ligne in lignes:
            ts = ligne[0] if brut else debut_ms + ligne[0] * pas
            trigo = 1 + 3 * len(cols)              # debut des agregats des caps (4 par cap)
            for i, c in enumerate(cols):
                s = sortie[f"{prefixe}.{c}"]
                if brut:
                    v = ligne[1 + i]
                    if v is None:
                        continue
                    mini = moy = maxi = v
                else:
                    mini, moy, maxi = ligne[1 + 3 * i: 4 + 3 * i]
                    if moy is None:
                        continue
                    if c in angles:
                        sinus, cosinus, mini_v, maxi_v = ligne[trigo + 4 * rang[c]: trigo + 4 * rang[c] + 4]
                        if sinus is not None:              # sinon : rien de valide, on garde -1
                            moy = _cap_moyen(sinus, cosinus, angles[c])
                            mini, maxi = mini_v, maxi_v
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


def _evenement(ligne, sorte: str, cols: tuple[str, ...]) -> dict:
    """Ligne d'une table -> evenement du bateau (comme base.lire : NULL omis, listes lues)."""
    ev = {"t": sorte, "ts": ligne["ts"]}
    for c in cols:
        v = ligne[c]
        if v is not None:
            ev[c] = json.loads(v) if c in base.LISTES else v
    return ev


def instant(conn, t_ms: int) -> dict:
    """Etat du bateau a t : pour chaque sorte, la derniere ligne de [t - 10 s, t] (bornes
    comprises), au format et dans les unites des evenements du bateau. Cles : la sorte, et
    "bms1", "bms2"... pour une ligne par batterie (ids de IDS_BMS). Une ligne de BMS a
    ok != 1 ne garde que id et ok : la page la montre "hors ligne", comme le direct."""
    sortie = {}
    for sorte, cols in base.COLONNES.items():
        idents = IDS_BMS if sorte == "bms" else (None,)
        for ident in idents:
            condition, params = "ts BETWEEN ? AND ?", [t_ms - INSTANT_MS, t_ms]
            if ident is not None:
                condition += " AND id = ?"
                params.append(ident)
            ligne = conn.execute(
                f"SELECT ts, {', '.join(cols)} FROM {sorte} WHERE {condition} "
                f"ORDER BY ts DESC, rowid DESC LIMIT 1", params).fetchone()
            if ligne is None:
                continue
            gardees = cols
            if ident is not None and ligne["ok"] != 1:
                gardees = tuple(c for c in cols if c in MESURES_BMS)
            sortie[sorte if ident is None else f"bms{ident}"] = _evenement(ligne, sorte, gardees)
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
        # borne basse de l'index a la position d'avant : sinon chaque lot relit tout le
        # debut de la periode (export quadratique)
        suite = " AND (ts, rowid) > (?, ?)"
        params = [max(debut_ms, apres[0]), fin_ms, *apres]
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


async def route_instant(request: Request) -> JSONResponse:
    try:
        t = _entier(request, "t")
    except Parametre as e:
        return _erreur(400, str(e))
    return await _route_json(request, instant, t)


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
    Route("/api/instant", route_instant),
    Route("/api/export.csv", route_export),
]
