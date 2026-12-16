"""Fond de carte et relief, servis tuile par tuile a la console et au site public.

    GET /carte/index.json                     ce qui existe : {"fond": {"version", ...}, ...}
    GET /carte/<nom>/<version>/<z>/<x>/<y>    une tuile ; 404 : pas de tuile a cet endroit

L'adresse d'une tuile change avec le fichier (version) : le navigateur peut donc la garder tres
longtemps sans jamais redemander si elle a change. Aucun nom de fichier ne vient de l'adresse."""
import gzip
import hashlib
import logging
import threading
from pathlib import Path

from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from .pmtiles import GZIP, MVT, Archive, ErreurArchive

NOMS = ("fond", "relief")                     # <donnees>/carte/<nom>.pmtiles
GARDE = "public, max-age=31536000, immutable"
NUMERO_MAX = 7                                # chiffres ; zoom 15 : 5 chiffres
journal = logging.getLogger(__name__)


class Cartes:
    """Archives du dossier de cartes, rouvertes si un fichier est remplace."""

    def __init__(self, dossier: Path) -> None:
        self._dossier = dossier
        self._verrou = threading.Lock()
        self._ouvertes: dict[str, tuple[str, Archive | None]] = {}     # nom -> version, archive

    def ouvrir(self, nom: str) -> tuple[str, Archive] | None:
        """(version, archive), ou None si le fichier est absent ou illisible."""
        chemin = self._dossier / f"{nom}.pmtiles"
        try:
            etat = chemin.stat()
        except OSError:
            return None
        version = hashlib.sha256(f"{etat.st_size} {etat.st_mtime_ns}".encode()).hexdigest()[:12]
        with self._verrou:
            if self._ouvertes.get(nom, ("",))[0] != version:
                try:
                    archive = Archive(chemin)
                except ErreurArchive as e:
                    journal.warning("carte : %s", e)
                    archive = None
                self._ouvertes[nom] = (version, archive)
            version, archive = self._ouvertes[nom]
        return None if archive is None else (version, archive)


# Routes en `def` : lecture du disque dans un fil a part

def route_index(request: Request) -> Response:
    presentes = {}
    for nom in NOMS:
        if ouverte := request.app.state.cartes.ouvrir(nom):
            e = ouverte[1].entete
            presentes[nom] = {"version": ouverte[0], "zoom_min": e.zoom_min,
                              "zoom_max": e.zoom_max, "bornes": e.bornes}
    return JSONResponse(presentes, headers={"Cache-Control": "no-cache"})


def route_tuile(request: Request) -> Response:
    p = request.path_params
    zxy = [p[c] for c in "zxy"]
    if p["nom"] not in NOMS or not all(
            len(v) <= NUMERO_MAX and v.isascii() and v.isdigit() for v in zxy):
        return Response(status_code=404)
    ouverte = request.app.state.cartes.ouvrir(p["nom"])
    if ouverte is None:
        return Response(status_code=404)
    version, archive = ouverte
    # page ouverte avant un changement de carte : servie, mais pas gardee sous l'ancienne adresse
    entetes = {"Cache-Control": GARDE if p["version"] == version else "no-store"}
    corps = archive.tuile(*map(int, zxy))
    if corps is None:
        return Response(status_code=404, headers=entetes)
    if archive.entete.compression == GZIP:
        entetes["Vary"] = "Accept-Encoding"
        if "gzip" in request.headers.get("accept-encoding", "").lower():
            entetes["Content-Encoding"] = "gzip"
        else:
            corps = gzip.decompress(corps)
    sorte = "application/x-protobuf" if archive.entete.sorte == MVT else "image/png"
    return Response(corps, headers=entetes, media_type=sorte)


routes = [
    Route("/carte/index.json", route_index),
    Route("/carte/{nom}/{version}/{z}/{x}/{y}", route_tuile),
]
