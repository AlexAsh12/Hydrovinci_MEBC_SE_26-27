"""Fichiers fixes des pages, pour la console et le site public.

Chaque programme sert ses propres pages et celles de commun/ a la meme adresse : un module de
commun/ s'importe comme s'il etait dans le dossier du programme ("./carte.js").
"""
from pathlib import Path

from starlette.requests import Request
from starlette.responses import FileResponse, Response
from starlette.staticfiles import StaticFiles
from starlette.types import Scope

COMMUN = Path(__file__).parent / "commun"
# Types fixes : ceux du systeme varient (registre Windows) et .mjs/.pbf y manquent souvent
TYPES = {
    ".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
    ".json": "application/json", ".png": "image/png", ".svg": "image/svg+xml",
    ".pbf": "application/x-protobuf", ".txt": "text/plain; charset=utf-8",
    ".md": "text/plain; charset=utf-8", ".glb": "model/gltf-binary",
}
SANS_CACHE = {".html", ".js", ".mjs", ".css", ".glb"}   # une mise a jour se voit tout de suite


def entetes_page(chemin: Path, response: Response) -> Response:
    suffixe = chemin.suffix.lower()
    if response.status_code != 304:        # une reponse 304 n'a pas de corps, donc pas de type
        response.headers["content-type"] = TYPES.get(suffixe, "application/octet-stream")
    if suffixe in SANS_CACHE:
        response.headers["cache-control"] = "no-cache"
    return response


class Pages(StaticFiles):
    """Fichiers fixes d'un dossier de pages, puis de commun/ (le premier trouve gagne)."""

    def __init__(self, dossier: Path) -> None:
        super().__init__(directory=dossier)
        self.all_directories = [dossier, COMMUN]

    def file_response(self, full_path, stat_result, scope: Scope, status_code: int = 200):
        return entetes_page(Path(full_path),
                            super().file_response(full_path, stat_result, scope, status_code))


def fichier_carte(dossier_donnees: Path, nom: str) -> Path | None:
    """Fichier de <donnees>/carte/, ou None. Nom simple seulement : ni separateur, ni point
    initial."""
    if not nom or nom.startswith(".") or "/" in nom or "\\" in nom or "\x00" in nom:
        return None
    chemin = dossier_donnees / "carte" / nom
    return chemin if chemin.is_file() else None


async def route_carte(request: Request) -> Response:
    """Sert un fichier de carte (PMTiles) ; FileResponse gere les requetes Range."""
    chemin = fichier_carte(request.app.state.cfg.dossier_donnees, request.path_params["fichier"])
    if chemin is None:
        return Response(status_code=404)
    return FileResponse(chemin, media_type="application/octet-stream")
