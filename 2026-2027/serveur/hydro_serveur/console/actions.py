"""Actions de la console : commandes du collecteur et ordres au bateau.

Seule la console ecrit vers le bateau (`POST /message`, `POST /reseau`, `POST /gps`). Chaque POST
valide va au journal, une fois la reponse connue, avec le membre, son identite Tailscale
et l'issue : "ok": true, ou "erreur"."""
import asyncio
import json
import time

import httpx
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from ..commande import envoyer
from ..public import nombre
from .acces import _tailscale
from .base_console import journaliser

DELAI_S = 5.0
DELAI_IMPORT_S = 300.0     # importer un gros fichier, relire l'archive, refaire public.db
MAX_MESSAGE_OCTETS = 300
PRIORITES = ("wifi", "4g")


class CorpsInvalide(Exception):
    pass


def _erreur(code: int, texte: str) -> JSONResponse:
    return JSONResponse({"erreur": texte}, status_code=code)


async def _corps(request: Request) -> dict:
    try:
        corps = json.loads(await request.body())
    except ValueError:
        raise CorpsInvalide("corps JSON invalide") from None
    if not isinstance(corps, dict):
        raise CorpsInvalide("objet JSON attendu")
    return corps


def _booleen(corps: dict, cle: str) -> bool:
    if not isinstance(corps.get(cle), bool):
        raise CorpsInvalide(f"{cle} : booleen attendu")
    return corps[cle]


def _entier(corps: dict, cle: str, *, requis: bool = True) -> int | None:
    valeur = corps.get(cle)
    if valeur is None and not requis:
        return None
    if not isinstance(valeur, int) or isinstance(valeur, bool):
        raise CorpsInvalide(f"{cle} : entier attendu")
    return valeur


def _texte(corps: dict, cle: str, *, requis: bool = True) -> str | None:
    valeur = corps.get(cle)
    if valeur is None and not requis:
        return None
    if not isinstance(valeur, str):
        raise CorpsInvalide(f"{cle} : texte attendu")
    return valeur


def _journaliser(request: Request, action: str, detail: dict, erreur: str | None) -> None:
    """Journalise l'action et son issue (apres la reponse)."""
    membre = request.state.membre
    issue = {"erreur": erreur} if erreur else {"ok": True}
    journaliser(request.app.state.console_db, membre["nom"], _tailscale(request), action,
                {**detail, **issue})


async def commande(request: Request, requete: dict, delai: float | None = None) -> JSONResponse:
    """Envoie une commande au collecteur et relaie sa reponse ; delai : DELAI_S par defaut."""
    try:
        reponse = await asyncio.wait_for(
            envoyer(request.app.state.cfg.adresse_commandes, requete),
            DELAI_S if delai is None else delai)
    except (OSError, ValueError, asyncio.TimeoutError):
        return _erreur(503, "collecteur injoignable")
    if not isinstance(reponse, dict) or reponse.get("ok") is not True:
        erreur = reponse.get("erreur") if isinstance(reponse, dict) else None
        return _erreur(400, str(erreur or "refuse par le collecteur"))
    return JSONResponse(reponse)


def _lecture(cmd: str):
    async def route(request: Request) -> JSONResponse:
        return await commande(request, {"cmd": cmd})
    return route


def _ecriture(cmd: str, action: str, champs, *, longue: bool = False):
    """Route POST : `champs` valide le corps et rend les champs a relayer (liste blanche).
    longue : commande qui relit l'archive ou refait public.db, delai d'un import."""
    async def route(request: Request) -> JSONResponse:
        try:
            champs_valides = champs(await _corps(request))
        except CorpsInvalide as e:
            return _erreur(400, str(e))
        reponse = await commande(request, {"cmd": cmd, **champs_valides},
                                 DELAI_IMPORT_S if longue else DELAI_S)
        erreur = None
        if reponse.status_code != 200:
            erreur = json.loads(reponse.body).get("erreur") or f"erreur {reponse.status_code}"
        _journaliser(request, action, champs_valides, erreur)
        return reponse
    return route


def _champs_allume(corps: dict) -> dict:
    return {"allume": _booleen(corps, "allume")}


def _champs_publier(corps: dict) -> dict:
    return {"id": _entier(corps, "id"), "publiee": _booleen(corps, "publiee")}


def _champs_modifier(corps: dict) -> dict:
    champs = {"id": _entier(corps, "id")}
    nom = _texte(corps, "nom", requis=False)
    if nom is not None:
        champs["nom"] = nom
    for cle in ("debut_ms", "fin_ms"):
        valeur = _entier(corps, cle, requis=False)
        if valeur is not None:
            champs[cle] = valeur
    return champs


def _champs_dater(corps: dict) -> dict:
    return {"fichier": _entier(corps, "fichier"), "debut_ms": _entier(corps, "debut_ms")}


def _nombre(corps: dict, cle: str) -> float:
    valeur = corps.get(cle)
    if not nombre(valeur):
        raise CorpsInvalide(f"{cle} : nombre attendu")
    return valeur


def _une_balise(corps) -> dict:
    if not isinstance(corps, dict):
        raise CorpsInvalide("balise : objet attendu")
    return {"nom": _texte(corps, "nom"), "lat": _nombre(corps, "lat"),
            "lon": _nombre(corps, "lon"), "couleur": _texte(corps, "couleur")}


def _champs_balises(corps: dict) -> dict:
    if not isinstance(corps.get("balises"), list):
        raise CorpsInvalide("balises : liste attendue")
    return {"balises": [_une_balise(b) for b in corps["balises"]]}


async def _vers_bateau(request: Request, chemin: str, corps: str):
    """POST vers le bateau ; rend (statut stocke, erreur ou None, code de reponse)."""
    try:
        r = await request.app.state.bateau.post(
            request.app.state.cfgc.url_bateau + chemin,
            content=corps.encode("utf-8"),
            headers={"X-Hydrovinci": "1", "Content-Type": "text/plain; charset=utf-8"})
    except httpx.HTTPError as e:
        return "injoignable", f"bateau injoignable : {type(e).__name__}", 502
    if r.is_success:
        return str(r.status_code), None, 200
    return str(r.status_code), f"le bateau a repondu {r.status_code}", 502


async def message(request: Request) -> JSONResponse:
    try:
        texte = _texte(await _corps(request), "texte")
    except CorpsInvalide as e:
        return _erreur(400, str(e))
    octets = len(texte.encode("utf-8"))
    if not texte.strip():
        return _erreur(400, "message vide")
    if octets > MAX_MESSAGE_OCTETS:
        return _erreur(400, f"message trop long ({octets} octets, {MAX_MESSAGE_OCTETS} au plus)")
    membre = request.state.membre["nom"]
    statut, erreur, code = await _vers_bateau(request, "/message", texte)
    _journaliser(request, "message", {"texte": texte, "octets": octets}, erreur)
    conn = request.app.state.console_db
    with conn:
        conn.execute(
            "INSERT INTO messages (ts, membre, texte, statut, erreur) VALUES (?, ?, ?, ?, ?)",
            (time.time_ns() // 1_000_000, membre, texte, statut, erreur))
    if erreur:
        return JSONResponse({"erreur": erreur, "statut": statut}, status_code=code)
    return JSONResponse({"statut": int(statut)})


async def reseau(request: Request) -> JSONResponse:
    try:
        priorite = _texte(await _corps(request), "priorite")
    except CorpsInvalide as e:
        return _erreur(400, str(e))
    if priorite not in PRIORITES:
        return _erreur(400, "priorite : wifi ou 4g")
    statut, erreur, code = await _vers_bateau(request, "/reseau", priorite)
    _journaliser(request, "reseau", {"priorite": priorite}, erreur)
    if erreur:
        return JSONResponse({"erreur": erreur, "statut": statut}, status_code=code)
    return JSONResponse({"statut": int(statut)})


async def messages(request: Request) -> JSONResponse:
    lignes = request.app.state.console_db.execute(
        "SELECT id, ts, membre, texte, statut, erreur FROM messages ORDER BY id DESC LIMIT 100")
    return JSONResponse([dict(l) for l in lignes])


async def messages_prets(request: Request) -> JSONResponse:
    return JSONResponse(list(request.app.state.cfgc.messages_prets))


routes = [
    Route("/api/etat", _lecture("etat")),
    Route("/api/direct_public", _ecriture("direct_public", "direct_public", _champs_allume),
          methods=["POST"]),
    Route("/api/suivi_permanent",
          _ecriture("suivi_permanent", "suivi_permanent", _champs_allume), methods=["POST"]),
    Route("/api/sorties", _lecture("sorties")),
    Route("/api/sorties/publier",
          _ecriture("sortie_publier", "sortie_publier", _champs_publier, longue=True),
          methods=["POST"]),
    Route("/api/sorties/modifier",
          _ecriture("sortie_modifier", "sortie_modifier", _champs_modifier, longue=True),
          methods=["POST"]),
    Route("/api/fichiers", _lecture("fichiers")),
    Route("/api/fichiers/dater", _ecriture("dater", "dater", _champs_dater, longue=True),
          methods=["POST"]),
    Route("/api/balises", _lecture("balises")),
    Route("/api/balises/ajouter",
          _ecriture("balises_ajouter", "balises_ajouter", _champs_balises), methods=["POST"]),
    Route("/api/balises/modifier",
          _ecriture("balise_modifier", "balise_modifier",
                    lambda c: {"id": _entier(c, "id"), **_une_balise(c)}), methods=["POST"]),
    Route("/api/balises/supprimer",
          _ecriture("balise_supprimer", "balise_supprimer",
                    lambda c: {"id": _entier(c, "id")}), methods=["POST"]),
    Route("/api/balises/vider",
          _ecriture("balises_vider", "balises_vider", lambda c: {}), methods=["POST"]),
    Route("/api/balises/publiques",
          _ecriture("balises_publiques", "balises_publiques",
                    lambda c: {"publiques": _booleen(c, "publiques")}), methods=["POST"]),
    Route("/api/message", message, methods=["POST"]),
    Route("/api/reseau", reseau, methods=["POST"]),
    Route("/api/messages", messages),
    Route("/api/messages/prets", messages_prets),
]
