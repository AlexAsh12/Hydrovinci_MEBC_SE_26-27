"""Acces a la console : invitations, passkeys (WebAuthn), sessions, gardes.

Les fonctions publiques valident elles-memes leurs ecritures. La connexion a
console.db ne sert que depuis la boucle asyncio (gestionnaires async, gardes).
"""
import hashlib
import json
import secrets
import sqlite3
from typing import Callable

from starlette.datastructures import Headers
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.types import ASGIApp, Receive, Scope, Send
from starlette.websockets import WebSocketClose
from webauthn import (
    generate_authentication_options, generate_registration_options, options_to_json,
    verify_authentication_response, verify_registration_response)
from webauthn.helpers.cose import COSEAlgorithmIdentifier
from webauthn.helpers.exceptions import WebAuthnException
from webauthn.helpers.parse_authentication_credential_json import (
    parse_authentication_credential_json)
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria, ResidentKeyRequirement, UserVerificationRequirement)

from ..config import ConfigConsole
from .base_console import journaliser

DUREE_SESSION_MS = 8 * 3600_000
INACTIVITE_MS = 3600_000
VU_PAS_MS = 60_000                  # vu_ms reecrit au plus une fois par minute
DUREE_INVITATION_MS = 24 * 3600_000
DUREE_DEFI_MS = 5 * 60_000
DEFIS_MAX = 256                     # au-dela, les plus anciens sont oublies
NOM_MAX = 40
CORPS_MAX = 64 * 1024               # corps d'une requete (hors envoi de fichier)

# Sans 0/O, 1/I/L : 31 signes, 15 signes = 74 bits ; lu "XXXXX-XXXXX-XXXXX"
ALPHABET_CODE = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
GROUPES_CODE, LONGUEUR_GROUPE = 3, 5

ALGOS = [COSEAlgorithmIdentifier.ECDSA_SHA_256, COSEAlgorithmIdentifier.RSASSA_PKCS1_v1_5_SHA_256]
SANS_SESSION = frozenset({
    "/api/ping",
    "/api/acces/inscription/debut", "/api/acces/inscription/fin",
    "/api/acces/connexion/debut", "/api/acces/connexion/fin",
})
# R20 : suivre le direct n'est pas une activite (un onglet oublie expire en 1 h)
SANS_PROLONGER = frozenset({"/api/direct"})
# Ce qu'une reponse WebAuthn malformee ou fausse peut lever
_REFUS = (WebAuthnException, ValueError, TypeError, KeyError)


def _hacher(texte: str) -> str:
    return hashlib.sha256(texte.encode("utf-8")).hexdigest()


def _normaliser_code(code: str) -> str:
    return "".join(c for c in code.upper() if c.isalnum())


def nom_valide(nom: str) -> str:
    """Le nom nettoye ; ValueError s'il est vide, trop long ou non imprimable."""
    nom = nom.strip() if isinstance(nom, str) else ""
    if not nom or len(nom) > NOM_MAX or not nom.isprintable():
        raise ValueError(f"nom invalide (1 a {NOM_MAX} signes imprimables)")
    return nom


def creer_invitation(conn: sqlite3.Connection, nom: str, maintenant: int, *,
                     par_membre_id: int | None = None) -> str:
    """Cree une invitation a usage unique, valable 24 h ; renvoie le code (garde hache).

    par_membre_id : le membre qui invite depuis la console ; None pour la commande
    SSH, seule a pouvoir donner une passkey de plus a un nom existant (secours)."""
    nom = nom_valide(nom)
    signes = [secrets.choice(ALPHABET_CODE) for _ in range(GROUPES_CODE * LONGUEUR_GROUPE)]
    code = "-".join("".join(signes[i:i + LONGUEUR_GROUPE])
                    for i in range(0, len(signes), LONGUEUR_GROUPE))
    with conn:
        conn.execute(
            "INSERT INTO invitations (code_hache, nom, cree_ms, expire_ms, par_membre_id)"
            " VALUES (?, ?, ?, ?, ?)",
            (_hacher(_normaliser_code(code)), nom, maintenant, maintenant + DUREE_INVITATION_MS,
             par_membre_id))
    return code


def _membre(conn: sqlite3.Connection, nom: str, maintenant: int) -> tuple[int, bool]:
    """Le membre de ce nom, reactive, ou un nouveau ; (id, nouveau). Ne valide pas."""
    ligne = conn.execute("SELECT id FROM membres WHERE nom = ?", (nom,)).fetchone()
    if ligne is not None:
        conn.execute("UPDATE membres SET actif = 1 WHERE id = ?", (ligne["id"],))
        return ligne["id"], False
    cur = conn.execute("INSERT INTO membres (nom, cree_ms) VALUES (?, ?)", (nom, maintenant))
    return cur.lastrowid, True


def creer_membre(conn: sqlite3.Connection, nom: str, maintenant: int) -> int:
    """Cree le membre (ou reactive celui de ce nom) ; renvoie son id."""
    nom = nom_valide(nom)
    with conn:
        return _membre(conn, nom, maintenant)[0]


def ouvrir_session(conn: sqlite3.Connection, membre_id: int, maintenant: int) -> str:
    """Ouvre une session ; renvoie le jeton (seul son SHA-256 est garde)."""
    jeton = secrets.token_urlsafe(32)
    with conn:
        conn.execute("DELETE FROM sessions WHERE expire_ms <= ? OR vu_ms <= ?",
                     (maintenant, maintenant - INACTIVITE_MS))
        conn.execute(
            "INSERT INTO sessions (jeton_hache, membre_id, cree_ms, vu_ms, expire_ms)"
            " VALUES (?, ?, ?, ?, ?)",
            (_hacher(jeton), membre_id, maintenant, maintenant, maintenant + DUREE_SESSION_MS))
    return jeton


def session(conn: sqlite3.Connection, jeton: str, maintenant: int, *,
            prolonger: bool = True) -> dict | None:
    """{"membre_id", "nom"} si le jeton ouvre une session valable (et la prolonge), sinon None."""
    return session_hachee(conn, _hacher(jeton), maintenant, prolonger=prolonger)


def session_hachee(conn: sqlite3.Connection, h: str, maintenant: int, *,
                   prolonger: bool = True) -> dict | None:
    """Comme session(), d'apres le SHA-256 du jeton. prolonger=False : simple lecture, rien
    n'est ecrit (ni vu_ms, ni la suppression d'une session perimee)."""
    ligne = conn.execute(
        "SELECT s.membre_id, s.vu_ms, s.expire_ms, m.nom, m.actif FROM sessions s"
        " JOIN membres m ON m.id = s.membre_id WHERE s.jeton_hache = ?", (h,)).fetchone()
    if ligne is None:
        return None
    if (not ligne["actif"] or maintenant >= ligne["expire_ms"]
            or maintenant - ligne["vu_ms"] >= INACTIVITE_MS):
        if prolonger:
            with conn:
                conn.execute("DELETE FROM sessions WHERE jeton_hache = ?", (h,))
        return None
    if not prolonger:
        return {"membre_id": ligne["membre_id"], "nom": ligne["nom"]}
    # pas une ecriture par requete : l'inactivite se compte donc a VU_PAS_MS pres
    if maintenant - ligne["vu_ms"] > VU_PAS_MS:
        with conn:
            conn.execute("UPDATE sessions SET vu_ms = ? WHERE jeton_hache = ?", (maintenant, h))
    return {"membre_id": ligne["membre_id"], "nom": ligne["nom"]}


def _jeton(headers: Headers) -> str | None:
    schema, _, jeton = headers.get("authorization", "").partition(" ")
    jeton = jeton.strip()
    return jeton if schema.lower() == "bearer" and jeton else None


def _erreur(motif: str, statut: int) -> JSONResponse:
    return JSONResponse({"erreur": motif}, status_code=statut)


def limiter_corps(app: ASGIApp) -> ASGIApp:
    """Middleware : 413 pour un corps de plus de CORPS_MAX octets, annonce par
    Content-Length ou envoye par morceaux. Le corps (petit) est lu ici puis rendu a
    l'application. PUT /api/imports/ a ses propres limites et n'est pas lu ici."""
    async def garde(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or (
                scope["method"] == "PUT" and scope["path"].startswith("/api/imports/")):
            await app(scope, receive, send)
            return
        annonce = Headers(scope=scope).get("content-length", "")
        if annonce.isascii() and annonce.isdigit() and int(annonce) > CORPS_MAX:
            await _erreur("corps trop gros", 413)(scope, receive, send)
            return
        morceaux, total = [], 0
        while True:
            message = await receive()
            if message["type"] != "http.request":       # client parti
                return
            morceau = message.get("body", b"")
            total += len(morceau)
            if total > CORPS_MAX:
                await _erreur("corps trop gros", 413)(scope, receive, send)
                return
            morceaux.append(morceau)
            if not message.get("more_body", False):
                break
        corps, rendu = b"".join(morceaux), False

        async def rendre() -> dict:
            nonlocal rendu
            if rendu:
                return await receive()                  # ensuite : la deconnexion
            rendu = True
            return {"type": "http.request", "body": corps, "more_body": False}
        await app(scope, rendre, send)
    return garde


def verifier_origine(app: ASGIApp, origine: str) -> ASGIApp:
    """Middleware : 403 pour toute requete qui n'est pas GET si Origin != origine."""
    async def garde(scope: Scope, receive: Receive, send: Send) -> None:
        if (scope["type"] == "http" and scope["method"] != "GET"
                and Headers(scope=scope).get("origin") != origine):
            await _erreur("origine", 403)(scope, receive, send)
            return
        await app(scope, receive, send)
    return garde


def exiger_session(app: ASGIApp, maintenant: Callable[[], int]) -> ASGIApp:
    """Middleware : toute route /api/ (hors SANS_SESSION) exige un jeton valable,
    sinon 401 {"erreur": "session"}. Le membre est mis dans request.state.membre, le
    SHA-256 du jeton dans request.state.jeton_hache (le direct revoit la session)."""
    async def garde(scope: Scope, receive: Receive, send: Send) -> None:
        chemin = scope.get("path", "")
        if scope["type"] == "websocket" and chemin.startswith("/api/"):
            # pas de jeton possible dans une poignee WebSocket de navigateur : refuse
            await WebSocketClose(code=1008)(scope, receive, send)
            return
        if scope["type"] == "http" and chemin.startswith("/api/") and chemin not in SANS_SESSION:
            jeton = _jeton(Headers(scope=scope))
            s = None
            if jeton is not None:
                s = session(scope["app"].state.console_db, jeton, maintenant(),
                            prolonger=chemin not in SANS_PROLONGER)
            if s is None:
                await _erreur("session", 401)(scope, receive, send)
                return
            etat = scope.setdefault("state", {})
            etat["membre"] = s
            etat["jeton_hache"] = _hacher(jeton)
        await app(scope, receive, send)
    return garde


async def _corps(request: Request) -> dict | None:
    try:
        corps = await request.json()
    except ValueError:
        return None
    return corps if isinstance(corps, dict) else None


def _tailscale(request: Request) -> str | None:
    return request.headers.get("tailscale-user-login")


class Acces:
    """Routes d'acces et de gestion des membres ; defis WebAuthn en memoire."""

    def __init__(self, cfgc: ConfigConsole, maintenant: Callable[[], int]):
        self.cfgc = cfgc
        self.maintenant = maintenant
        # defi_id -> (sorte, defi, expire_ms, code_hache)
        self.defis: dict[str, tuple[str, bytes, int, str | None]] = {}
        self.routes = [
            Route("/api/acces/inscription/debut", self.inscription_debut, methods=["POST"]),
            Route("/api/acces/inscription/fin", self.inscription_fin, methods=["POST"]),
            Route("/api/acces/connexion/debut", self.connexion_debut, methods=["POST"]),
            Route("/api/acces/connexion/fin", self.connexion_fin, methods=["POST"]),
            Route("/api/acces/deconnexion", self.deconnexion, methods=["POST"]),
            Route("/api/membres", self.membres, methods=["GET"]),
            Route("/api/membres/invitation", self.invitation, methods=["POST"]),
            Route("/api/membres/retirer", self.retirer, methods=["POST"]),
        ]

    # --- defis -----------------------------------------------------------------

    def _nouveau_defi(self, sorte: str, defi: bytes, code_hache: str | None = None) -> str:
        maintenant = self.maintenant()
        for cle in [c for c, d in self.defis.items() if d[2] <= maintenant]:
            del self.defis[cle]
        while len(self.defis) >= DEFIS_MAX:
            del self.defis[next(iter(self.defis))]
        defi_id = secrets.token_urlsafe(16)
        self.defis[defi_id] = (sorte, defi, maintenant + DUREE_DEFI_MS, code_hache)
        return defi_id

    def _prendre_defi(self, defi_id, sorte: str):
        """Retire le defi (usage unique, reussite ou non) ; None s'il ne vaut rien."""
        entree = self.defis.pop(defi_id, None) if isinstance(defi_id, str) else None
        if entree is None or entree[0] != sorte or entree[2] <= self.maintenant():
            return None
        return entree

    def _invitation(self, conn: sqlite3.Connection, code_hache: str):
        """L'invitation utilisable de ce code, ou None. Une invitation faite depuis la
        console ne vaut que pour un nom encore libre (seule la commande SSH reprend un
        nom existant)."""
        return conn.execute(
            "SELECT i.nom FROM invitations i WHERE i.code_hache = ? AND i.utilise_ms IS NULL"
            " AND i.expire_ms > ? AND (i.par_membre_id IS NULL"
            " OR NOT EXISTS (SELECT 1 FROM membres m WHERE m.nom = i.nom))",
            (code_hache, self.maintenant())).fetchone()

    def _options(self, options) -> dict:
        return json.loads(options_to_json(options))

    # --- inscription -------------------------------------------------------------

    async def inscription_debut(self, request: Request) -> JSONResponse:
        corps = await _corps(request)
        code = corps.get("code") if corps else None
        if not isinstance(code, str):
            return _erreur("requete", 400)
        code_hache = _hacher(_normaliser_code(code))
        invitation = self._invitation(request.app.state.console_db, code_hache)
        if invitation is None:
            return _erreur("invitation", 403)
        # le nom vient de l'invitation ; un "nom" envoye est ignore
        options = generate_registration_options(
            rp_id=self.cfgc.rp_id, rp_name="Console Hydrovinci", user_name=invitation["nom"],
            timeout=DUREE_DEFI_MS, supported_pub_key_algs=ALGOS,
            authenticator_selection=AuthenticatorSelectionCriteria(
                resident_key=ResidentKeyRequirement.REQUIRED,
                user_verification=UserVerificationRequirement.REQUIRED))
        defi_id = self._nouveau_defi("inscription", options.challenge, code_hache)
        return JSONResponse({"defi_id": defi_id, "options": self._options(options)})

    async def inscription_fin(self, request: Request) -> JSONResponse:
        corps = await _corps(request) or {}
        entree = self._prendre_defi(corps.get("defi_id"), "inscription")
        if entree is None:
            return _erreur("defi", 403)
        _, defi, _, code_hache = entree
        conn = request.app.state.console_db
        invitation = self._invitation(conn, code_hache)
        if invitation is None:
            return _erreur("invitation", 403)
        reponse = corps.get("reponse")
        if not isinstance(reponse, dict):
            return _erreur("passkey", 403)
        try:
            verifiee = verify_registration_response(
                credential=reponse, expected_challenge=defi, expected_rp_id=self.cfgc.rp_id,
                expected_origin=self.cfgc.origine, require_user_verification=True,
                supported_pub_key_algs=ALGOS)
        except _REFUS:
            return _erreur("passkey", 403)
        maintenant = self.maintenant()
        nom = invitation["nom"]
        try:
            with conn:
                membre_id, nouveau = _membre(conn, nom, maintenant)
                conn.execute(
                    "INSERT INTO passkeys (id, membre_id, cle_publique, compteur, cree_ms)"
                    " VALUES (?, ?, ?, ?, ?)",
                    (verifiee.credential_id, membre_id, verifiee.credential_public_key,
                     verifiee.sign_count, maintenant))
                conn.execute("UPDATE invitations SET utilise_ms = ? WHERE code_hache = ?",
                             (maintenant, code_hache))
        except sqlite3.IntegrityError:          # passkey deja enregistree
            return _erreur("passkey", 403)
        jeton = ouvrir_session(conn, membre_id, maintenant)
        journaliser(conn, nom, _tailscale(request), "inscription", {"nouveau_membre": nouveau})
        return JSONResponse({"jeton": jeton})

    # --- connexion ---------------------------------------------------------------

    async def connexion_debut(self, request: Request) -> JSONResponse:
        # passkey decouvrable : aucune liste de cles
        options = generate_authentication_options(
            rp_id=self.cfgc.rp_id, timeout=DUREE_DEFI_MS,
            user_verification=UserVerificationRequirement.REQUIRED)
        defi_id = self._nouveau_defi("connexion", options.challenge)
        return JSONResponse({"defi_id": defi_id, "options": self._options(options)})

    async def connexion_fin(self, request: Request) -> JSONResponse:
        corps = await _corps(request) or {}
        entree = self._prendre_defi(corps.get("defi_id"), "connexion")
        if entree is None:
            return _erreur("defi", 403)
        reponse = corps.get("reponse")
        if not isinstance(reponse, dict):
            return _erreur("passkey", 403)
        try:
            credential = parse_authentication_credential_json(reponse)
        except _REFUS:
            return _erreur("passkey", 403)
        conn = request.app.state.console_db
        cle = conn.execute(
            "SELECT p.membre_id, p.cle_publique, p.compteur, m.nom, m.actif FROM passkeys p"
            " JOIN membres m ON m.id = p.membre_id WHERE p.id = ?",
            (credential.raw_id,)).fetchone()
        if cle is None or not cle["actif"]:
            return _erreur("passkey", 403)
        try:
            # refuse aussi un compteur qui ne monte pas (sauf 0 et 0 : pas de compteur)
            verifiee = verify_authentication_response(
                credential=credential, expected_challenge=entree[1],
                expected_rp_id=self.cfgc.rp_id, expected_origin=self.cfgc.origine,
                credential_public_key=cle["cle_publique"],
                credential_current_sign_count=cle["compteur"], require_user_verification=True)
        except _REFUS:
            return _erreur("passkey", 403)
        maintenant = self.maintenant()
        with conn:
            conn.execute("UPDATE passkeys SET compteur = ?, dernier_ms = ? WHERE id = ?",
                         (verifiee.new_sign_count, maintenant, credential.raw_id))
        jeton = ouvrir_session(conn, cle["membre_id"], maintenant)
        journaliser(conn, cle["nom"], _tailscale(request), "connexion", {})
        return JSONResponse({"jeton": jeton})

    # --- avec session ------------------------------------------------------------

    async def deconnexion(self, request: Request) -> JSONResponse:
        conn = request.app.state.console_db
        with conn:
            conn.execute("DELETE FROM sessions WHERE jeton_hache = ?",
                         (_hacher(_jeton(request.headers)),))
        journaliser(conn, request.state.membre["nom"], _tailscale(request), "deconnexion", {})
        return JSONResponse({"ok": True})

    async def membres(self, request: Request) -> JSONResponse:
        lignes = request.app.state.console_db.execute(
            "SELECT m.id, m.nom, m.actif, m.cree_ms, COUNT(p.id) AS passkeys,"
            " MAX(p.dernier_ms) AS derniere_connexion_ms FROM membres m"
            " LEFT JOIN passkeys p ON p.membre_id = m.id GROUP BY m.id ORDER BY m.nom")
        return JSONResponse({"membres": [
            {"id": l["id"], "nom": l["nom"], "actif": bool(l["actif"]), "cree_ms": l["cree_ms"],
             "passkeys": l["passkeys"], "derniere_connexion_ms": l["derniere_connexion_ms"]}
            for l in lignes]})

    async def invitation(self, request: Request) -> JSONResponse:
        corps = await _corps(request) or {}
        conn = request.app.state.console_db
        try:
            nom = nom_valide(corps.get("nom"))
        except ValueError:
            return _erreur("nom", 400)
        # un nom existant (actif ou retire) ne se reprend que par la commande SSH
        if conn.execute("SELECT 1 FROM membres WHERE nom = ?", (nom,)).fetchone() is not None:
            return _erreur("nom deja pris", 409)
        maintenant = self.maintenant()
        # code perdu : la nouvelle invitation remplace celle en attente pour ce nom (le
        # nom n'est pas celui d'un membre, toutes menent donc au meme nouveau membre)
        with conn:
            remplace = conn.execute(
                "DELETE FROM invitations WHERE nom = ? AND utilise_ms IS NULL AND expire_ms > ?",
                (nom, maintenant)).rowcount > 0
            code = creer_invitation(conn, nom, maintenant,
                                    par_membre_id=request.state.membre["membre_id"])
        journaliser(conn, request.state.membre["nom"], _tailscale(request), "invitation",
                    {"nom": nom, "remplace": remplace})
        return JSONResponse({"code": code, "remplace": remplace})

    async def retirer(self, request: Request) -> JSONResponse:
        corps = await _corps(request) or {}
        membre_id = corps.get("id")
        if not isinstance(membre_id, int) or isinstance(membre_id, bool):
            return _erreur("requete", 400)
        if membre_id == request.state.membre["membre_id"]:
            return _erreur("soi", 400)
        conn = request.app.state.console_db
        ligne = conn.execute("SELECT nom FROM membres WHERE id = ?", (membre_id,)).fetchone()
        if ligne is None:
            return _erreur("membre", 404)
        with conn:
            conn.execute("UPDATE membres SET actif = 0 WHERE id = ?", (membre_id,))
            conn.execute("DELETE FROM sessions WHERE membre_id = ?", (membre_id,))
            # ses invitations pas encore utilisees ne valent plus rien
            conn.execute("DELETE FROM invitations WHERE par_membre_id = ? AND utilise_ms IS NULL",
                         (membre_id,))
        # ses flux du direct ouverts se terminent tout de suite (pas au battement suivant)
        request.app.state.direct.couper_membre(membre_id)
        journaliser(conn, request.state.membre["nom"], _tailscale(request), "retrait",
                    {"id": membre_id, "nom": ligne["nom"]})
        return JSONResponse({"ok": True})
