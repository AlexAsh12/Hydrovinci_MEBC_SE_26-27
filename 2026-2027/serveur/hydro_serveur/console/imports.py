"""Envoi des fichiers de la boite noire depuis la console.

`PUT /api/imports/{nom}` : le corps est le fichier brut, ecrit au fil de l'eau dans
`import/.{nom}.part` (cache : le collecteur l'ignore), puis renomme en `import/{nom}`.
Un fichier partiel n'apparait donc jamais sous son nom final."""
import asyncio
import json
import os
import shutil
from pathlib import Path

from starlette.requests import ClientDisconnect, Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from ..evenements import NOM_VALIDE
from . import actions
from .acces import _tailscale
from .base_console import journaliser

LIMITE_OCTETS = 500 * 1024 * 1024
PAS_VERIF_OCTETS = 8 * 1024 * 1024    # la place libre est revue tous les ~8 Mo ecrits
DELAI_IMPORT_S = 300.0                # importer un gros fichier prend du temps


def _journal(request: Request, nom: str, taille: int, **resultat) -> None:
    journaliser(request.app.state.console_db, request.state.membre["nom"], _tailscale(request),
                "import", {"nom": nom, "taille": taille, **resultat})


def _refus(request: Request, nom: str, taille: int, code: int, texte: str) -> JSONResponse:
    _journal(request, nom, taille, erreur=texte)
    return JSONResponse({"erreur": texte}, status_code=code)


def _place_ok(dossier: Path, seuil_mo: int, a_ecrire: int) -> bool:
    """Vrai si, une fois `a_ecrire` octets de plus ecrits, il reste au moins seuil_mo Mo libres."""
    return shutil.disk_usage(dossier).free - a_ecrire >= seuil_mo * 1024 * 1024


def _synchroniser_dossier(dossier: Path) -> None:
    if os.name != "posix":
        return
    fd = os.open(dossier, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _terminer(f, part: Path, final: Path) -> None:
    """fsync, droits de groupe pour le collecteur, puis renommage qui refuse d'ecraser."""
    f.flush()
    os.fsync(f.fileno())
    f.close()
    os.chmod(part, 0o660)
    os.link(part, final)    # FileExistsError si le nom final est apparu entre-temps
    os.unlink(part)
    _synchroniser_dossier(final.parent)


async def importer(request: Request) -> JSONResponse:
    nom = request.path_params["nom"]
    if not NOM_VALIDE.fullmatch(nom):
        return JSONResponse({"erreur": "nom de fichier invalide"}, status_code=400)
    declaree = request.headers.get("content-length")
    if declaree is not None:
        if not declaree.isascii() or not declaree.isdigit():
            return JSONResponse({"erreur": "Content-Length invalide"}, status_code=400)
        declaree = int(declaree)
        if declaree > LIMITE_OCTETS:
            return _refus(request, nom, declaree, 413, "fichier trop gros (500 Mo au plus)")
    dossier = request.app.state.cfg.dossier_import
    seuil_mo = request.app.state.cfgc.seuil_place_mo
    dossier.mkdir(parents=True, exist_ok=True)
    final, part = dossier / nom, dossier / f".{nom}.part"
    if final.exists():
        return _refus(request, nom, declaree or 0, 409, "un fichier de ce nom existe deja")
    if not _place_ok(dossier, seuil_mo, declaree or 0):
        return _refus(request, nom, declaree or 0, 507, "place insuffisante sur le serveur")
    try:
        fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o660)
    except FileExistsError:
        return _refus(request, nom, declaree or 0, 409, "un envoi de ce nom est deja en cours")
    f = os.fdopen(fd, "wb")
    total = depuis_verif = 0
    fini = False
    try:
        try:
            async for morceau in request.stream():
                total += len(morceau)
                if total > LIMITE_OCTETS:
                    return _refus(request, nom, total, 413, "fichier trop gros (500 Mo au plus)")
                depuis_verif += len(morceau)
                if depuis_verif >= PAS_VERIF_OCTETS:
                    depuis_verif = 0
                    if not _place_ok(dossier, seuil_mo, 0):
                        return _refus(request, nom, total, 507, "place insuffisante sur le serveur")
                await asyncio.to_thread(f.write, morceau)
        except ClientDisconnect:
            return _refus(request, nom, total, 400, "envoi interrompu")
        if total == 0:
            return _refus(request, nom, 0, 400, "fichier vide")
        try:
            await asyncio.to_thread(_terminer, f, part, final)
        except FileExistsError:
            return _refus(request, nom, total, 409, "un fichier de ce nom existe deja")
        fini = True
    finally:
        if not fini:
            f.close()
            part.unlink(missing_ok=True)
    reponse = await actions.commande(request, {"cmd": "importer"}, DELAI_IMPORT_S)
    if reponse.status_code == 503:   # le fichier reste dans import/ : prochain passage du collecteur
        _journal(request, nom, total, erreur="collecteur injoignable")
        return JSONResponse({"statut": "en attente", "erreur": "collecteur injoignable"},
                            status_code=202)
    corps = json.loads(reponse.body)
    if reponse.status_code != 200:
        _journal(request, nom, total, erreur=corps.get("erreur"))
        return reponse
    _journal(request, nom, total, resultat=corps.get("resultats"))
    return JSONResponse({"resultats": corps.get("resultats")})


routes = [Route("/api/imports/{nom:path}", importer, methods=["PUT"])]
