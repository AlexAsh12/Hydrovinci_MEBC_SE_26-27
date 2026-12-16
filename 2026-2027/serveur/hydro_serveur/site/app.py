"""Application Starlette du site public (GET seulement)."""
import asyncio
import gzip
import json
import logging
import sqlite3
from collections.abc import Callable
from contextlib import asynccontextmanager
from pathlib import Path

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers, MutableHeaders
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import FileResponse, Response, StreamingResponse
from starlette.routing import Mount, Route
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from ..collecteur import maintenant_ms
from ..config import Config, ConfigSite
from ..pages import Pages, route_carte
from . import rejeu
from .direct import DirectPublic, flux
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
COMPRESSIBLES = {".html", ".js", ".mjs", ".css", ".json", ".svg", ".pbf", ".glb"}
TAILLE_MIN_GZIP = 1000
CACHE_LONG = "public, max-age=86400"      # bibliotheques et cartes : changent rarement
ATTENTE_FLUX_S = 30                       # trop de spectateurs : reessayer plus tard
NUMERO_MAX = 10**9                        # sqlite refuse les entiers de plus de 64 bits


def _accepte_gzip(entetes: Headers) -> bool:
    return "gzip" in entetes.get("accept-encoding", "").lower()


def repondre(request: Request, objet, statut: int = 200) -> Response:
    """JSON jamais garde en cache : une sortie retiree disparait tout de suite."""
    corps = json.dumps(objet, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    entetes = {"Cache-Control": "no-store", "Vary": "Accept-Encoding"}
    if len(corps) >= TAILLE_MIN_GZIP and _accepte_gzip(request.headers):
        corps = gzip.compress(corps, 5)
        entetes["Content-Encoding"] = "gzip"
    return Response(corps, statut, entetes, media_type="application/json")


def trop(request: Request, attente: int) -> Response:
    reponse = repondre(request, {"erreur": "trop de demandes"}, 429)
    reponse.headers["Retry-After"] = str(attente)
    return reponse


class PagesSite(Pages):
    """Pages et modules communs, compresses une seule fois puis gardes en memoire."""

    def __init__(self, dossier: Path) -> None:
        super().__init__(dossier)
        self._comprimes: dict[str, tuple[str, bytes]] = {}      # chemin -> (etag, octets)

    def _comprimer(self, chemin: str, etag: str) -> bytes:
        garde = self._comprimes.get(chemin)
        if garde is None or garde[0] != etag:
            garde = self._comprimes[chemin] = (etag, gzip.compress(Path(chemin).read_bytes(), 9))
        return garde[1]

    async def get_response(self, path: str, scope: Scope) -> Response:
        reponse = await super().get_response(path, scope)
        if path.replace("\\", "/").startswith("lib/") and reponse.status_code in (200, 304):
            reponse.headers["cache-control"] = CACHE_LONG
        if (not isinstance(reponse, FileResponse) or reponse.status_code != 200
                or Path(reponse.path).suffix.lower() not in COMPRESSIBLES):
            return reponse
        reponse.headers["vary"] = "Accept-Encoding"
        if not _accepte_gzip(Headers(scope=scope)):
            return reponse
        corps = await run_in_threadpool(self._comprimer, str(reponse.path), reponse.headers["etag"])
        entetes = {nom: reponse.headers[nom] for nom in
                   ("content-type", "cache-control", "etag", "last-modified", "vary")
                   if nom in reponse.headers}
        return Response(corps, headers={**entetes, "content-encoding": "gzip"})


def garder(app: ASGIApp, limites: Limites) -> ASGIApp:
    """Middleware : en-tetes de securite partout, limite de requetes sur /api/."""
    async def garde(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await app(scope, receive, send)
            return

        async def envoyer(message: Message) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message).update(ENTETES)
            await send(message)
        if scope["path"].startswith("/api/"):
            request = Request(scope)
            attente = limites.requete(limites.visiteur(request))
            if attente:
                await trop(request, attente)(scope, receive, envoyer)
                return
        await app(scope, receive, envoyer)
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


# --- routes (celles en `def` tournent dans un fil a part : lecture de la base) --------------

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


def _lire_base(request: Request, fonction, *args) -> Response:
    try:
        resultat = fonction(request.app.state.cfg.base_publique, *args)
    except sqlite3.Error:
        journal.warning("public.db illisible", exc_info=True)
        return repondre(request, {"erreur": "indisponible"}, 503)
    if resultat is None:
        return repondre(request, {"erreur": "sortie introuvable"}, 404)
    return repondre(request, resultat)


def _numero(request: Request, nom: str) -> int:
    return min(request.path_params[nom], NUMERO_MAX)


def route_trace(request: Request) -> Response:
    depuis = request.app.state.direct.depuis
    return repondre(request, []) if depuis is None else _lire_base(request, rejeu.trace_direct, depuis)


def route_sorties(request: Request) -> Response:
    return _lire_base(request, rejeu.lister)


def route_sortie(request: Request) -> Response:
    return _lire_base(request, rejeu.lire_sortie, _numero(request, "ident"))


def route_tranche(request: Request) -> Response:
    return _lire_base(request, rejeu.lire_tranche, _numero(request, "ident"), _numero(request, "n"))


async def route_carte_site(request: Request) -> Response:
    reponse = await route_carte(request)
    if reponse.status_code == 200:
        reponse.headers["Cache-Control"] = CACHE_LONG
    return reponse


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
            Route("/api/sorties/{ident:int}", route_sortie),
            Route("/api/sorties/{ident:int}/tranches/{n:int}", route_tranche),
            Route("/carte/{fichier}", route_carte_site),
            Mount("/", pages := PagesSite(PAGES)),
        ],
        middleware=[Middleware(garder, limites=limites)],
        lifespan=lifespan,
    )
    app.state.cfg = cfg
    app.state.limites = limites
    app.state.pages = pages
    return app
