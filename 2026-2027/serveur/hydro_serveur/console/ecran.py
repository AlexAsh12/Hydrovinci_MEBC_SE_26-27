"""Copie de l'ecran du bateau : la page meme que la Pi Zero affiche en HDMI, nourrie par le
flux que la console recoit deja.

    /ecran/                      la page et ses fichiers (pi0/web, sans session : aucune donnee)
    /api/ecran                   version de la page, ici et sur le bateau
    /api/ecran/trace, /tuiles    demandes au bateau ; les tuiles sont gardees en memoire

Les fichiers viennent du depot, pas du bateau : rien de ce qu'il enverrait ne s'execute dans la
console. Dans la page, pont.js remplace le flux et les demandes par ceux de la console, qui a
le jeton de session."""
from collections import OrderedDict
from pathlib import Path

import httpx
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from ..pages import TYPES

RACINE = Path(__file__).parents[2]
DOSSIERS = (RACINE / "ecran", RACINE.parent / "pi0" / "web")    # installe, ou dans le depot
PONT = Path(__file__).parent / "pages" / "pont.js"
# meme ordre que pi0/src/tableau_bord.c : l'empreinte en depend
FICHIERS = ("index.html", "tableau.css", "tableau.js", "bateau.js", "carte.js")
PREMIER_SCRIPT = b"<script "
# meme politique que le bateau ; seule la console peut montrer la page dans un cadre
ENTETES = {
    "X-Frame-Options": "SAMEORIGIN",
    "Content-Security-Policy":
        "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
        "img-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'self'",
    "Cache-Control": "no-cache",
}
TUILES_MAX = 600
OCTETS_MAX = 2_000_000
ZOOM_MAX = 22


def dossier() -> Path | None:
    return next((d for d in DOSSIERS if (d / "index.html").is_file()), None)


def empreinte(d: Path) -> str:
    """Empreinte FNV-1a des pages, comme l'evenement "version" du bateau."""
    h = 1469598103934665603
    for nom in FICHIERS:
        for octet in (d / nom).read_bytes():
            h = (h ^ octet) * 1099511628211 & 0xFFFFFFFFFFFFFFFF
    return f"{h:016x}"


def page(request: Request) -> Response:
    nom = request.path_params.get("nom") or "index.html"
    d = dossier()
    if nom == "pont.js":
        corps = PONT.read_bytes()
    elif nom in FICHIERS and d is not None:
        corps = (d / nom).read_bytes()
        if nom == "index.html":     # le pont passe avant les scripts de la page
            corps = corps.replace(PREMIER_SCRIPT, b'<script src="pont.js"></script>\n'
                                  + PREMIER_SCRIPT, 1)
    else:
        return Response(status_code=404)
    return Response(corps, media_type=TYPES[Path(nom).suffix])


def infos(request: Request) -> JSONResponse:
    """Version de la copie ; calculee une fois (les fichiers changent a l'installation)."""
    etat = request.app.state
    d = dossier()
    if d is not None and not hasattr(etat, "ecran_version"):
        etat.ecran_version = empreinte(d)
    return JSONResponse({"version": None if d is None else etat.ecran_version})


async def _demander(request: Request, chemin: str) -> Response | bytes:
    """GET vers le bateau ; les octets, ou la reponse d'erreur a rendre."""
    etat = request.app.state
    corps = b""
    try:
        async with etat.bateau.stream("GET", etat.cfgc.url_bateau + chemin) as r:
            if r.status_code == 404:
                return Response(status_code=404)
            if r.status_code != 200:
                return Response(status_code=502)
            async for morceau in r.aiter_bytes():
                corps += morceau
                if len(corps) > OCTETS_MAX:
                    return Response(status_code=502)
    except httpx.HTTPError:
        return Response(status_code=502)
    return corps


async def trace(request: Request) -> Response:
    r = await _demander(request, "/trace")
    return r if isinstance(r, Response) else Response(
        r, media_type="application/json", headers={"Cache-Control": "no-store"})


async def tuile(request: Request) -> Response:
    z, x, y = (request.path_params[c] for c in "zxy")
    if z > ZOOM_MAX or max(x, y) >= 2 ** z:
        return Response(status_code=404)
    etat = request.app.state
    if not hasattr(etat, "ecran_tuiles"):
        etat.ecran_tuiles = OrderedDict()
    gardees: OrderedDict[tuple, bytes] = etat.ecran_tuiles
    cle = (z, x, y)
    if cle not in gardees:          # une seule fois par tuile : elle passe peut-etre par la 4G
        r = await _demander(request, f"/tuiles/{z}/{x}/{y}.png")
        if isinstance(r, Response):
            return r
        gardees[cle] = r
        while len(gardees) > TUILES_MAX:
            gardees.popitem(last=False)
    gardees.move_to_end(cle)
    return Response(gardees[cle], media_type="image/png",
                    headers={"Cache-Control": "private, max-age=86400"})


routes = [
    Route("/ecran/", page),
    Route("/ecran/{nom}", page),
    Route("/api/ecran", infos),
    Route("/api/ecran/trace", trace),
    Route("/api/ecran/tuiles/{z:int}/{x:int}/{y:int}.png", tuile),
]
