"""Fichiers fixes des pages, pour la console et le site public.

Chaque programme sert ses propres pages et celles de commun/ a la meme adresse : un module de
commun/ s'importe comme s'il etait dans le dossier du programme ("./carte.js").
"""
import gzip
import hashlib
from pathlib import Path

from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers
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
COMPRESSIBLES = {".html", ".js", ".mjs", ".css", ".json", ".svg", ".pbf", ".glb"}
CACHE_LONG = "public, max-age=86400"      # lib/ : bibliotheques, changent rarement


def empreinte(dossier: Path) -> str:
    """Version des pages d'un programme : change des qu'un de leurs fichiers change."""
    h = hashlib.sha256()
    for racine in (dossier, COMMUN):
        for f in sorted(f for f in racine.rglob("*") if f.is_file()):
            h.update(f"{f.relative_to(racine).as_posix()}\0{f.stat().st_size}\0".encode())
            h.update(f.read_bytes())
    return h.hexdigest()[:16]


def accepte_gzip(entetes: Headers) -> bool:
    return "gzip" in entetes.get("accept-encoding", "").lower()


def entetes_page(chemin: Path, response: Response) -> Response:
    suffixe = chemin.suffix.lower()
    if response.status_code != 304:        # une reponse 304 n'a pas de corps, donc pas de type
        response.headers["content-type"] = TYPES.get(suffixe, "application/octet-stream")
    if suffixe in SANS_CACHE:
        response.headers["cache-control"] = "no-cache"
    return response


class Pages(StaticFiles):
    """Fichiers fixes d'un dossier de pages, puis de commun/ (le premier trouve gagne),
    compresses une seule fois puis gardes en memoire."""

    def __init__(self, dossier: Path) -> None:
        super().__init__(directory=dossier)
        self.all_directories = [dossier, COMMUN]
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
        if not accepte_gzip(Headers(scope=scope)):
            return reponse
        corps = await run_in_threadpool(self._comprimer, str(reponse.path), reponse.headers["etag"])
        entetes = {nom: reponse.headers[nom] for nom in
                   ("content-type", "cache-control", "etag", "last-modified", "vary")
                   if nom in reponse.headers}
        return Response(corps, headers={**entetes, "content-encoding": "gzip"})

    def file_response(self, full_path, stat_result, scope: Scope, status_code: int = 200):
        return entetes_page(Path(full_path),
                            super().file_response(full_path, stat_result, scope, status_code))
