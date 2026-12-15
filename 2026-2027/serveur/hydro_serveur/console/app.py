"""Application Starlette de la console d'equipe."""
import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Callable

import httpx
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Route

from ..collecteur import maintenant_ms
from ..config import Config, ConfigConsole
from . import actions, base_console, historique, imports, sante
from .acces import Acces, exiger_session, verifier_origine
from .direct import Direct, route_direct

PAGES = Path(__file__).parent / "pages"


async def ping(request: Request) -> JSONResponse:
    return JSONResponse({"ok": True})


async def index(request: Request) -> FileResponse:
    return FileResponse(PAGES / "index.html", media_type="text/html")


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


def creer_app(cfg: Config, cfgc: ConfigConsole, *,
              maintenant: Callable[[], int] = maintenant_ms,
              demarrer_direct: bool = True) -> Starlette:
    """Construit l'application. Les taches suivantes ajoutent leurs routes a `routes`
    et leurs taches de fond au lifespan."""

    @asynccontextmanager
    async def lifespan(app: Starlette):
        conn = base_console.ouvrir(cfgc.dossier_console / "console.db")
        app.state.console_db = conn
        bateau = httpx.AsyncClient(timeout=actions.DELAI_S)
        app.state.bateau = bateau
        direct = Direct(cfg.adresse_complet, cfg.adresse_commandes)
        app.state.direct = direct
        tache = asyncio.create_task(direct.tourner()) if demarrer_direct else None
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
    ]
    # Les gardes s'appliquent a toutes les routes, y compris celles ajoutees ensuite
    app = Starlette(
        routes=routes,
        middleware=[
            Middleware(TrustedHostMiddleware, allowed_hosts=sorted(cfgc.hotes)),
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
