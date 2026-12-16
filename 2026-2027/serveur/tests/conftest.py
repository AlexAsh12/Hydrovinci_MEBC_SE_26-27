"""Reglages communs des tests.

Importe starlette.testclient une fois, sans son avertissement sur httpx : Starlette 1.10
prefere le paquet httpx2 pour son TestClient et avertit quand il trouve httpx. On garde httpx
(deja fige depuis le plan 1) : l'avertissement est ecarte ici, a cet import seulement, et le
module reste en cache ensuite.

Garde aussi un seul contexte TLS pour tous les clients httpx des tests : sur un PC Windows,
charger les certificats prend plus d'une seconde et bloque la boucle asyncio, ce qui fait
echouer au hasard les tests a delai court (tout y passe en http://127.0.0.1).
"""
import functools
import warnings

import httpx._transports.default as _transport
from starlette.exceptions import StarletteDeprecationWarning

with warnings.catch_warnings():
    warnings.filterwarnings(
        "ignore", message=".*httpx.*starlette.testclient.*", category=StarletteDeprecationWarning)
    import starlette.testclient  # noqa: F401

_transport.create_ssl_context = functools.cache(_transport.create_ssl_context)
