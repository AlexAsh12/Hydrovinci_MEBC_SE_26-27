"""Application Starlette du site public (GET seulement)."""
import asyncio
import logging
import re
import sqlite3
from collections.abc import Callable
from contextlib import asynccontextmanager
from pathlib import Path

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import MutableHeaders
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import Response, StreamingResponse
from starlette.routing import Mount, Route
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .. import cartes
from ..collecteur import maintenant_ms
from ..config import Config, ConfigSite
from ..pages import Pages, accepte_gzip
from . import rejeu
from .direct import DirectPublic, flux
from .lectures import Corps, Lectures, Occupe, fabriquer
from .limites import Limites

PAGES = Path(__file__).parent / "pages"
journal = logging.getLogger(__name__)

# Rien que le site lui-meme. blob: et data: : worker et images de MapLibre, textures d'un
# modele 3D. Styles en ligne : MapLibre en pose sur ses elements.
ENTETES = {
    "Content-Security-Policy":
        "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data: blob:; connect-src 'self' blob:; worker-src 'self' blob:; "
        "base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
}
ATTENTE_FLUX_S = 30                       # trop de spectateurs : reessayer plus tard
ATTENTE_OCCUPE_S = 5
# Duree de garde des reponses. La presence d'une sortie est relue a chaque demande ; la duree
# ne retarde que des mesures ajoutees apres coup par un import.
GARDE_LISTE_S, GARDE_TRACE_S, GARDE_SORTIE_S = 1, 4, 120
NUMERO = re.compile(r"[0-9]{1,9}")
GROS_CORPS = 65_536


def envoyer_corps(request: Request, corps: Corps, statut: int = 200) -> Response:
    """JSON jamais garde par le navigateur ni le relais : une sortie retiree disparait tout de
    suite."""
    entetes = {"Cache-Control": "no-store", "Vary": "Accept-Encoding"}
    octets = corps.octets
    if corps.comprime:
        if accepte_gzip(request.headers):
            entetes["Content-Encoding"] = "gzip"
        else:
            octets = corps.clair()
    return Response(octets, statut, entetes, media_type="application/json")


def repondre(request: Request, objet, statut: int = 200, attente: int = 0) -> Response:
    reponse = envoyer_corps(request, fabriquer(objet), statut)
    if attente:
        reponse.headers["Retry-After"] = str(attente)
    return reponse


def trop(request: Request, attente: int) -> Response:
    return repondre(request, {"erreur": "trop de demandes"}, 429, attente)


def garder(app: ASGIApp, limites: Limites) -> ASGIApp:
    """Middleware : en-tetes de securite, reponses simultanees limitees partout, debit de
    requetes limite sur /api/."""
    async def garde(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await app(scope, receive, send)
            return

        async def envoyer(message: Message) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message).update(ENTETES)
            elif (message["type"] == "http.response.body" and not message.get("more_body")
                    and len(message.get("body", b"")) > GROS_CORPS):
                # fin envoyee a part : uvicorn attend alors que le visiteur ait lu le corps, et
                # la reponse reste comptee jusque-la
                await send({**message, "more_body": True})
                message = {"type": "http.response.body", "body": b""}
            await send(message)
        request = Request(scope)
        visiteur = limites.visiteur(request)
        if not limites.entrer(visiteur):
            await trop(request, 1)(scope, receive, envoyer)
            return
        try:
            if scope["path"].startswith("/api/"):
                attente = limites.requete(visiteur, total=scope["path"] != "/api/direct")
                if attente:
                    await trop(request, attente)(scope, receive, envoyer)
                    return
            await app(scope, receive, envoyer)
        finally:
            limites.sortir(visiteur)
    return garde


class FluxCompte(StreamingResponse):
    """Flux qui rend sa place a la fin, meme si le visiteur part avant le premier octet."""

    def __init__(self, contenu, limites: Limites, visiteur: str) -> None:
        super().__init__(contenu, media_type="text/event-stream",
                         headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})
        self._limites, self._visiteur = limites, visiteur

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            self._limites.fermer_flux(self._visiteur)


# --- routes -----------------------------------------------------------------------------------

async def index(request: Request) -> Response:
    return await request.app.state.pages.get_response("index.html", request.scope)


async def route_direct(request: Request) -> Response:
    limites: Limites = request.app.state.limites
    visiteur = limites.visiteur(request)
    if request.method == "HEAD":
        return Response(status_code=204)
    if not limites.ouvrir_flux(visiteur):
        return trop(request, ATTENTE_FLUX_S)
    return FluxCompte(flux(request.app.state.direct), limites, visiteur)


def _introuvable(request: Request) -> Response:
    return repondre(request, {"erreur": "sortie introuvable"}, 404)


async def _lire(request: Request, cle: tuple, duree_s: float, fonction, *args) -> Response:
    etat = request.app.state
    try:
        corps = await etat.lectures.lire(cle, duree_s, fonction, etat.cfg.base_publique, *args)
    except Occupe:
        return repondre(request, {"erreur": "occupe"}, 503, ATTENTE_OCCUPE_S)
    except sqlite3.Error:
        return _illisible(request)
    return _introuvable(request) if corps is None else envoyer_corps(request, corps)


def _illisible(request: Request) -> Response:
    journal.warning("public.db illisible", exc_info=True)
    return repondre(request, {"erreur": "indisponible"}, 503, ATTENTE_OCCUPE_S)


async def route_trace(request: Request) -> Response:
    direct: DirectPublic = request.app.state.direct
    depuis = direct.depuis
    if depuis is None:
        return repondre(request, [])
    reponse = await _lire(request, ("trace", depuis), GARDE_TRACE_S, rejeu.trace_direct, depuis)
    # eteint pendant la lecture : rien ne sort
    return reponse if direct.depuis == depuis else repondre(request, [])


async def route_sorties(request: Request) -> Response:
    return await _lire(request, ("sorties",), GARDE_LISTE_S, rejeu.lister)


async def route_balises(request: Request) -> Response:
    return await _lire(request, ("balises",), GARDE_LISTE_S, rejeu.balises)


async def _lire_sortie(request: Request, fonction, *args: int) -> Response:
    """Reponse sur une sortie encore publiee au moment de la demande."""
    if not NUMERO.fullmatch(request.path_params["ident"]):
        return _introuvable(request)
    ident = int(request.path_params["ident"])
    try:
        sortie = await run_in_threadpool(rejeu.trouver, request.app.state.cfg.base_publique, ident)
    except sqlite3.Error:
        return _illisible(request)
    if sortie is None or (args and not rejeu.dans_la_sortie(sortie, *args)):
        return _introuvable(request)
    return await _lire(request, (fonction.__name__, sortie, *args), GARDE_SORTIE_S,
                       fonction, ident, *args)


async def route_sortie(request: Request) -> Response:
    return await _lire_sortie(request, rejeu.lire_sortie)


async def route_tranche(request: Request) -> Response:
    if not NUMERO.fullmatch(request.path_params["n"]):
        return _introuvable(request)
    return await _lire_sortie(request, rejeu.lire_tranche, int(request.path_params["n"]))


def _fin_du_direct(app: Starlette, tache: asyncio.Task) -> None:
    """Comme la console : une panne de cette tache arrete le site, systemd le relance."""
    if tache.cancelled():
        return
    journal.error("direct : tache de fond arretee, arret du site", exc_info=tache.exception())
    arreter = getattr(app.state, "arreter_sur_panne", None)
    if arreter is not None:
        arreter()


def creer_app(cfg: Config, cfgs: ConfigSite, *, maintenant: Callable[[], int] = maintenant_ms,
              limites: Limites | None = None) -> Starlette:
    limites = limites or Limites(cfgs.entete_visiteur)

    @asynccontextmanager
    async def lifespan(app: Starlette):
        app.state.lectures = Lectures()
        app.state.direct = DirectPublic(cfg.adresse_public, maintenant)
        tache = asyncio.create_task(app.state.direct.tourner())
        tache.add_done_callback(lambda t: _fin_du_direct(app, t))
        try:
            yield
        finally:
            tache.cancel()
            await asyncio.gather(tache, return_exceptions=True)

    app = Starlette(
        routes=[
            Route("/", index),
            Route("/api/direct", route_direct),
            Route("/api/trace", route_trace),
            Route("/api/sorties", route_sorties),
            Route("/api/balises", route_balises),
            Route("/api/sorties/{ident}", route_sortie),
            Route("/api/sorties/{ident}/tranches/{n}", route_tranche),
            *cartes.routes,
            Mount("/", pages := Pages(PAGES)),
        ],
        middleware=[Middleware(garder, limites=limites)],
        lifespan=lifespan,
    )
    app.state.cfg = cfg
    app.state.cartes = cartes.Cartes(cfg.dossier_donnees / "carte")
    app.state.limites = limites
    app.state.pages = pages
    return app
