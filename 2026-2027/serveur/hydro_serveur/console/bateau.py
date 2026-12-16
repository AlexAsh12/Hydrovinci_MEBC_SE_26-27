"""Le bateau vu de la console : periodes en ligne et avec signal GPS, forfait 4G, cadence du GPS."""
import asyncio
import contextlib
import math

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from .. import base, forfait, presence, signal_gps
from ..public import nombre
from .actions import (
    CorpsInvalide, _corps, _entier, _erreur, _journaliser, _nombre, _vers_bateau)
from .base_console import regler, reglage

CADENCES = (1, 2, 5, 10)                   # positions GPS par seconde acceptees par le bateau
PERIODE_PRESENCE_MAX_MS = 400 * 24 * 3600_000


async def _lire_complet(request: Request, lecture):
    """lecture(conn) sur complet.db, dans un fil a part ; None si la base n'existe pas encore."""
    chemin = request.app.state.cfg.base_complete

    def lire():
        if not chemin.exists():
            return None
        with contextlib.closing(base.ouvrir_lecture(chemin)) as conn:
            return lecture(conn)
    return await asyncio.to_thread(lire)


async def _periodes(request: Request, *sorte) -> JSONResponse:
    try:
        debut = int(request.query_params["debut"])
        fin = int(request.query_params["fin"])
    except (KeyError, ValueError):
        return _erreur(400, "debut et fin : heures en ms attendues")
    if not 0 <= fin - debut <= PERIODE_PRESENCE_MAX_MS or not 0 <= debut < 2**53:
        return _erreur(400, "periode invalide")
    # rien au-dela de maintenant : la periode en cours s'arrete a l'instant present
    fin = min(fin, request.app.state.maintenant())
    periodes = await _lire_complet(request, lambda c: presence.periodes(c, debut, fin, *sorte))
    return JSONResponse({"periodes": periodes or []})


async def route_presence(request: Request) -> JSONResponse:
    return await _periodes(request)


async def route_signal_gps(request: Request) -> JSONResponse:
    return await _periodes(request, signal_gps.TYPE, signal_gps.CHAMP)


# --- cadence du GPS ---

async def gps(request: Request) -> JSONResponse:
    try:
        hz = _entier(await _corps(request), "hz")
    except CorpsInvalide as e:
        return _erreur(400, str(e))
    if hz not in CADENCES:
        return _erreur(400, "hz : 1, 2, 5 ou 10")
    statut, erreur, code = await _vers_bateau(request, "/gps", str(hz))
    _journaliser(request, "gps", {"hz": hz}, erreur)
    if erreur:
        return JSONResponse({"erreur": erreur, "statut": statut}, status_code=code)
    return JSONResponse({"statut": int(statut)})


# --- forfait 4G ---

async def _bilan(request: Request) -> JSONResponse:
    f = forfait.lire(reglage(request.app.state.console_db, forfait.CLE))
    if f is None:
        return JSONResponse({"forfait": None})
    etat = request.app.state
    return JSONResponse({"forfait": await _lire_complet(
        request, lambda c: forfait.bilan(c, f, etat.maintenant(), etat.cfg.fuseau))})


async def route_forfait(request: Request) -> JSONResponse:
    return await _bilan(request)


async def regler_forfait(request: Request) -> JSONResponse:
    """{"total_go", "jour", "reste_go" (facultatif : lu sur le compte, maintenant)}"""
    try:
        corps = await _corps(request)
        total = _nombre(corps, "total_go")
        jour = _entier(corps, "jour")
        reste = corps.get("reste_go")
        if reste is not None and not nombre(reste):
            raise CorpsInvalide("reste_go : nombre attendu")
        if not 0 < total <= forfait.FORFAIT_MAX_GO:
            raise CorpsInvalide(f"total_go : entre 0 et {forfait.FORFAIT_MAX_GO}")
        if jour not in forfait.JOURS:
            raise CorpsInvalide("jour : de 1 a 28")
        if reste is not None and not (math.isfinite(reste) and 0 <= reste <= total):
            raise CorpsInvalide("reste_go : entre 0 et la taille du forfait")
    except CorpsInvalide as e:
        return _erreur(400, str(e))
    f = forfait.Forfait(total, jour)
    if reste is not None:
        actuel = await _lire_complet(request, forfait.compteur)
        if actuel is None:
            return _erreur(409, "le bateau n'a pas encore envoyé son compteur 4G")
        f = forfait.Forfait(total, jour, request.app.state.maintenant(),
                            round(reste * forfait.GO), actuel[1])
    conn = request.app.state.console_db
    with conn:
        regler(conn, forfait.CLE, forfait.ecrire(f))
    _journaliser(request, "forfait", {"total_go": total, "jour": jour, "reste_go": reste}, None)
    return await _bilan(request)


routes = [
    Route("/api/presence", route_presence),
    Route("/api/signal_gps", route_signal_gps),
    Route("/api/gps", gps, methods=["POST"]),
    Route("/api/forfait", route_forfait),
    Route("/api/forfait", regler_forfait, methods=["POST"]),
]
