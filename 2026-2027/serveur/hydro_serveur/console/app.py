"""Application Starlette de la console d'equipe."""
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Callable

from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Route

from ..collecteur import maintenant_ms
from ..config import Config, ConfigConsole
from . import base_console
from .acces import Acces, exiger_session, verifier_origine

PAGES = Path(__file__).parent / "pages"


async def ping(request: Request) -> JSONResponse:
    return JSONResponse({"ok": True})


async def index(request: Request) -> FileResponse:
    return FileResponse(PAGES / "index.html", media_type="text/html")


def creer_app(cfg: Config, cfgc: ConfigConsole, *,
              maintenant: Callable[[], int] = maintenant_ms,
              demarrer_direct: bool = True) -> Starlette:
    """Construit l'application. Les taches suivantes ajoutent leurs routes a `routes`
    et leurs taches de fond au lifespan."""

    @asynccontextmanager
    async def lifespan(app: Starlette):
        conn = base_console.ouvrir(cfgc.dossier_console / "console.db")
        app.state.console_db = conn
        try:
            yield
        finally:
            conn.close()

    acces = Acces(cfgc, maintenant)
    routes = [
        Route("/api/ping", ping),
        Route("/", index),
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
