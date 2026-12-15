"""Importe starlette.testclient une fois, sans son avertissement sur httpx.

Starlette 1.10 prefere le paquet httpx2 pour son TestClient et avertit quand il
trouve httpx. On garde httpx (deja fige depuis le plan 1) : l'avertissement est
ecarte ici, a cet import seulement, et le module reste en cache ensuite.
"""
import warnings

from starlette.exceptions import StarletteDeprecationWarning

with warnings.catch_warnings():
    warnings.filterwarnings(
        "ignore", message=".*httpx.*starlette.testclient.*", category=StarletteDeprecationWarning)
    import starlette.testclient  # noqa: F401
