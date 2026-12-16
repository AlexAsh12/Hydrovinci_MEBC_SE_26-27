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
from starlette.staticfiles import StaticFiles
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from ..collecteur import maintenant_ms
from ..config import Config, ConfigConsole
from . import actions, base_console, historique, imports, sante
from .acces import Acces, exiger_session, limiter_corps, verifier_origine
from .direct import Direct, route_direct

PAGES = Path(__file__).parent / "pages"
# Types fixes : ceux du systeme varient (registre Windows) et .mjs/.pbf y manquent souvent
TYPES = {
    ".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
    ".json": "application/json", ".png": "image/png", ".svg": "image/svg+xml",
    ".pbf": "application/x-protobuf", ".txt": "text/plain; charset=utf-8",
    ".md": "text/plain; charset=utf-8",
}
SANS_CACHE = {".html", ".js", ".mjs", ".css"}   # une mise a jour se voit tout de suite

journal = logging.getLogger(__name__)
# Jamais dans un cadre d'un autre site (clics detournes). Une CSP complete (default-src)
# reste a faire : elle demande de verifier MapLibre (workers blob:) et les styles en ligne.
SANS_CADRE = {"X-Frame-Options": "DENY", "Content-Security-Policy": "frame-ancestors 'none'"}


def interdire_cadre(app: ASGIApp) -> ASGIApp:
    """Middleware : en-tetes SANS_CADRE sur toutes les reponses."""
    async def garde(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await app(scope, receive, send)
            return

        async def envoyer(message: Message) -> None:
            if message["type"] == "http.response.start":
                entetes = MutableHeaders(scope=message)
                for nom, valeur in SANS_CADRE.items():
                    entetes[nom] = valeur
            await send(message)
        await app(scope, receive, envoyer)
    return garde


def _entetes_page(chemin: Path, response: Response) -> Response:
    suffixe = chemin.suffix.lower()
    if response.status_code != 304:        # une reponse 304 n'a pas de corps, donc pas de type
        response.headers["content-type"] = TYPES.get(suffixe, "application/octet-stream")
    if suffixe in SANS_CACHE:
        response.headers["cache-control"] = "no-cache"
    return response


class Pages(StaticFiles):
    """Fichiers fixes de pages/ (code, pas donnees : sans session, R13)."""

    def file_response(self, full_path, stat_result, scope: Scope, status_code: int = 200):
        return _entetes_page(Path(full_path),
                             super().file_response(full_path, stat_result, scope, status_code))


async def ping(request: Request) -> JSONResponse:
    return JSONResponse({"ok": True})


async def index(request: Request) -> Response:
    return _entetes_page(PAGES / "index.html", FileResponse(PAGES / "index.html"))


async def carte(request: Request) -> FileResponse | Response:
    """Sert un fichier de `<donnees>/carte/` (PMTiles) ; FileResponse gere les requetes Range."""
    nom = request.path_params["fichier"]
    # Nom simple seulement : ni separateur, ni point initial
    if not nom or nom.startswith(".") or "/" in nom or "\\" in nom or "\x00" in nom:
        return Response(status_code=404)
    chemin = request.app.state.cfg.dossier_donnees / "carte" / nom
    if not chemin.is_file():
        return Response(status_code=404)
    return FileResponse(chemin, media_type="application/octet-stream")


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
        bateau = httpx.AsyncClient(
            timeout=actions.DELAI_S,
            headers={"Host": cfg.hote_bateau} if cfg.hote_bateau else None)
        app.state.bateau = bateau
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
            await bateau.aclose()
            conn.close()

    acces = Acces(cfgc, maintenant)
    routes = [
        Route("/api/ping", ping),
        Route("/api/direct", route_direct),
        Route("/", index),
        Route("/carte/{fichier}", carte),
        *actions.routes,
        *historique.routes,
        *imports.routes,
        *sante.routes,
        *acces.routes,
        # en dernier : ne masque aucune route ; /api/ reste a la garde de session
        Mount("/", Pages(directory=PAGES)),
    ]
    # Les gardes s'appliquent a toutes les routes, y compris celles ajoutees ensuite
    app = Starlette(
        routes=routes,
        middleware=[
            Middleware(interdire_cadre),
            Middleware(TrustedHostMiddleware, allowed_hosts=sorted(cfgc.hotes)),
            Middleware(limiter_corps),
            Middleware(verifier_origine, origine=cfgc.origine),
            Middleware(exiger_session, maintenant=maintenant),
        ],
        lifespan=lifespan,
    )
    app.state.cfg = cfg
    app.state.cfgc = cfgc
    app.state.maintenant = maintenant
    app.state.demarrer_direct = demarrer_direct
    return app
