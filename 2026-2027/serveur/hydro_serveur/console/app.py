"""Application Starlette de la console d'equipe."""
import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Callable

import httpx
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .. import cartes
from ..collecteur import maintenant_ms
from ..config import Config, ConfigConsole
from ..pages import Pages, empreinte, entetes_page
from . import actions, base_console, bateau, ecran, historique, imports, sante
from .acces import Acces, exiger_session, limiter_corps, verifier_origine
from .direct import Direct, route_direct

PAGES = Path(__file__).parent / "pages"

journal = logging.getLogger(__name__)
# Jamais dans un cadre d'un autre site (clics detournes). Une CSP complete (default-src)
# reste a faire : elle demande de verifier MapLibre (workers blob:) et les styles en ligne.
SANS_CADRE = {"X-Frame-Options": "DENY", "Content-Security-Policy": "frame-ancestors 'none'"}


def donner_version(app: ASGIApp, version: str) -> ASGIApp:
    """Middleware : version des pages dans chaque reponse. Une page ouverte depuis longtemps
    voit ainsi qu'une mise a jour a ete installee, et se recharge (mise_a_jour.js)."""
    async def garde(scope: Scope, receive: Receive, send: Send) -> None:
        async def envoyer(message: Message) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)["X-Version-Pages"] = version
            await send(message)
        await app(scope, receive, envoyer if scope["type"] == "http" else send)
    return garde


def interdire_cadre(app: ASGIApp) -> ASGIApp:
    """Middleware : en-tetes SANS_CADRE sur toutes les reponses, sauf la copie de l'ecran du
    bateau (/ecran/), que la console montre dans un cadre de sa propre page."""
    async def garde(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await app(scope, receive, send)
            return
        ajouts = ecran.ENTETES if scope["path"].startswith("/ecran/") else SANS_CADRE

        async def envoyer(message: Message) -> None:
            if message["type"] == "http.response.start":
                entetes = MutableHeaders(scope=message)
                for nom, valeur in ajouts.items():
                    entetes[nom] = valeur
            await send(message)
        await app(scope, receive, envoyer)
    return garde


async def ping(request: Request) -> JSONResponse:
    return JSONResponse({"ok": True})


async def index(request: Request) -> Response:
    return entetes_page(PAGES / "index.html", FileResponse(PAGES / "index.html"))


def _fin_du_direct(app: Starlette, tache: asyncio.Task) -> None:
    """La tache du direct ne finit que par annulation (arret). Toute autre fin est une
    panne : on la trace et on arrete le serveur (app.state.arreter_sur_panne, pose par
    __main__), pour que systemd relance la console au lieu de garder un direct mort."""
    if tache.cancelled():
        return
    erreur = tache.exception()
    journal.error("direct : tache de fond arretee, arret de la console", exc_info=erreur)
    arreter = getattr(app.state, "arreter_sur_panne", None)
    if arreter is not None:
        arreter()


def creer_app(cfg: Config, cfgc: ConfigConsole, *,
              maintenant: Callable[[], int] = maintenant_ms,
              demarrer_direct: bool = True) -> Starlette:
    """Construit l'application. Les taches suivantes ajoutent leurs routes a `routes`
    et leurs taches de fond au lifespan."""

    @asynccontextmanager
    async def lifespan(app: Starlette):
        conn = base_console.ouvrir(cfgc.dossier_console / "console.db")
        app.state.console_db = conn
        client = httpx.AsyncClient(
            timeout=actions.DELAI_S,
            headers={"Host": cfg.hote_bateau} if cfg.hote_bateau else None)
        app.state.bateau = client
        direct = Direct(cfg.adresse_complet, cfg.adresse_commandes)
        app.state.direct = direct
        tache = asyncio.create_task(direct.tourner()) if demarrer_direct else None
        if tache is not None:
            tache.add_done_callback(lambda t: _fin_du_direct(app, t))
        try:
            yield
        finally:
            if tache is not None:
                tache.cancel()
                await asyncio.gather(tache, return_exceptions=True)
            await client.aclose()
            conn.close()

    acces = Acces(cfgc, maintenant)
    routes = [
        Route("/api/ping", ping),
        Route("/api/direct", route_direct),
        Route("/", index),
        *cartes.routes,
        *actions.routes,
        *bateau.routes,
        *ecran.routes,
        *historique.routes,
        *imports.routes,
        *sante.routes,
        *acces.routes,
        # en dernier : ne masque aucune route ; /api/ reste a la garde de session
        Mount("/", Pages(PAGES)),
    ]
    # Les gardes s'appliquent a toutes les routes, y compris celles ajoutees ensuite
    app = Starlette(
        routes=routes,
        middleware=[
            Middleware(donner_version, version=empreinte(PAGES)),
            Middleware(interdire_cadre),
            Middleware(TrustedHostMiddleware, allowed_hosts=sorted(cfgc.hotes)),
            Middleware(limiter_corps),
            Middleware(verifier_origine, origine=cfgc.origine),
            Middleware(exiger_session, maintenant=maintenant),
        ],
        lifespan=lifespan,
    )
    app.state.cfg = cfg
    app.state.cartes = cartes.Cartes(cfg.dossier_donnees / "carte")
    app.state.cfgc = cfgc
    app.state.maintenant = maintenant
    app.state.demarrer_direct = demarrer_direct
    return app
