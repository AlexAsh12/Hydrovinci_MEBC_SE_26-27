"""Petit authentificateur logiciel ES256 pour les tests WebAuthn.

Il fabrique, a partir des options du serveur, une reponse d'inscription
(attestation "none") et des reponses de connexion signees, comme le ferait
un navigateur avec une passkey.
"""
import base64
import hashlib
import json
import os
import struct

import cbor2
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec

UP, UV, AT = 0x01, 0x04, 0x40


def b64url(donnees: bytes) -> str:
    return base64.urlsafe_b64encode(donnees).rstrip(b"=").decode("ascii")


def _client_data(type_: str, defi: str, origine: str) -> bytes:
    return json.dumps({"type": type_, "challenge": defi, "origin": origine,
                       "crossOrigin": False}).encode("utf-8")


class Authentificateur:
    def __init__(self, compteur: int = 0):
        self.cle = ec.generate_private_key(ec.SECP256R1())
        self.id = os.urandom(16)
        self.compteur = compteur
        self.user_id: str | None = None

    def _cle_cose(self) -> bytes:
        nombres = self.cle.public_key().public_numbers()
        return cbor2.dumps({1: 2, 3: -7, -1: 1,
                            -2: nombres.x.to_bytes(32, "big"),
                            -3: nombres.y.to_bytes(32, "big")})

    def inscrire(self, options: dict, origine: str) -> dict:
        """Reponse a navigator.credentials.create() pour ces options."""
        self.user_id = options["user"]["id"]
        client = _client_data("webauthn.create", options["challenge"], origine)
        auth_data = (hashlib.sha256(options["rp"]["id"].encode()).digest()
                     + bytes([UP | UV | AT]) + struct.pack(">I", self.compteur)
                     + bytes(16) + struct.pack(">H", len(self.id)) + self.id
                     + self._cle_cose())
        attestation = cbor2.dumps({"fmt": "none", "attStmt": {}, "authData": auth_data})
        return {"id": b64url(self.id), "rawId": b64url(self.id), "type": "public-key",
                "response": {"clientDataJSON": b64url(client),
                             "attestationObject": b64url(attestation)}}

    def connecter(self, options: dict, origine: str, compteur: int | None = None) -> dict:
        """Reponse a navigator.credentials.get() ; compteur par defaut : le suivant
        (ou 0 si l'authentificateur n'en tient pas)."""
        if compteur is None:
            compteur = self.compteur + 1 if self.compteur else 0
        self.compteur = compteur
        client = _client_data("webauthn.get", options["challenge"], origine)
        auth_data = (hashlib.sha256(options["rpId"].encode()).digest()
                     + bytes([UP | UV]) + struct.pack(">I", compteur))
        signature = self.cle.sign(auth_data + hashlib.sha256(client).digest(),
                                  ec.ECDSA(hashes.SHA256()))
        reponse = {"clientDataJSON": b64url(client), "authenticatorData": b64url(auth_data),
                   "signature": b64url(signature)}
        if self.user_id is not None:
            reponse["userHandle"] = self.user_id
        return {"id": b64url(self.id), "rawId": b64url(self.id), "type": "public-key",
                "response": reponse}
