"""Sockets locaux du collecteur : deux canaux de diffusion et un socket de commandes.

Adresses : "tcp:HOTE:PORT" (PC de dev) ou "unix:/chemin" (Pi, Linux seulement).
Messages : une ligne JSON par message, en UTF-8.
"""

import asyncio
import json
import logging
import os
import shutil
import sys
from collections.abc import Awaitable, Callable

journal = logging.getLogger(__name__)

TAILLE_MAX_LIGNE = 65536


def _encoder(obj: dict) -> bytes:
    return (json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")


def _analyser(adresse: str) -> tuple[str, str, int | None]:
    """Retourne ("tcp", hote, port) ou ("unix", chemin, None) ; ValueError sinon."""
    if not isinstance(adresse, str):
        raise ValueError(f"adresse mal formee : {adresse!r}")
    if adresse.startswith("tcp:"):
        hote, deux_points, port = adresse[4:].rpartition(":")
        if not deux_points or not hote or not port.isascii() or not port.isdigit():
            raise ValueError(f"adresse tcp mal formee : {adresse!r}")
        if int(port) > 65535:
            raise ValueError(f"port hors limites : {adresse!r}")
        return "tcp", hote, int(port)
    if adresse.startswith("unix:"):
        chemin = adresse[5:]
        if not chemin:
            raise ValueError(f"adresse unix mal formee : {adresse!r}")
        if sys.platform == "win32":
            raise ValueError("les adresses unix: ne marchent pas sous Windows")
        return "unix", chemin, None
    raise ValueError(f"adresse mal formee : {adresse!r}")


async def ouvrir_serveur(adresse: str, sur_client, groupe: str | None = None) -> asyncio.Server:
    genre, a, port = _analyser(adresse)
    if genre == "tcp":
        return await asyncio.start_server(sur_client, a, port, limit=TAILLE_MAX_LIGNE)
    # unix : on retire l'ancien fichier, puis droits 0660 et groupe du canal
    try:
        os.unlink(a)
    except FileNotFoundError:
        pass
    serveur = await asyncio.start_unix_server(sur_client, a, limit=TAILLE_MAX_LIGNE)
    os.chmod(a, 0o660)
    if groupe:
        shutil.chown(a, group=groupe)
    return serveur


async def connecter(adresse: str) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    genre, a, port = _analyser(adresse)
    if genre == "tcp":
        return await asyncio.open_connection(a, port, limit=TAILLE_MAX_LIGNE)
    return await asyncio.open_unix_connection(a, limit=TAILLE_MAX_LIGNE)


def adresse_reelle(serveur: asyncio.Server, adresse: str) -> str:
    """Adresse effectivement ecoutee (utile avec le port 0) ; unix: inchange."""
    if adresse.startswith("unix:"):
        return adresse
    _, hote, _ = _analyser(adresse)
    return f"tcp:{hote}:{serveur.sockets[0].getsockname()[1]}"


class _Abonne:
    def __init__(self, taille_file: int, writer, tache) -> None:
        self.file: asyncio.Queue[bytes] = asyncio.Queue(taille_file)
        self.writer = writer
        self.tache = tache


class Canal:
    """Diffuse des evenements a tous les clients connectes."""

    def __init__(self, taille_file: int = 1000) -> None:
        self._taille_file = taille_file
        self._derniers: dict[str, bytes] = {}  # cle -> ligne, dans l'ordre de premiere publication
        self._abonnes: set[_Abonne] = set()

    @property
    def abonnes(self) -> int:
        return len(self._abonnes)

    @staticmethod
    def _cle(ev: dict) -> str:
        if ev.get("t") == "bms":
            return f"bms{ev.get('id')}"
        return str(ev.get("t"))

    def publier(self, ev: dict) -> None:
        ligne = _encoder(ev)  # serialise une seule fois pour tous
        self._derniers[self._cle(ev)] = ligne
        for ab in list(self._abonnes):
            try:
                ab.file.put_nowait(ligne)
            except asyncio.QueueFull:
                self._retirer(ab)

    def oublier(self) -> None:
        self._derniers.clear()

    def _retirer(self, ab: _Abonne) -> None:
        self._abonnes.discard(ab)
        ab.writer.close()
        ab.tache.cancel()

    async def servir(self, reader, writer) -> None:
        ab = _Abonne(self._taille_file, writer, asyncio.current_task())
        lecture = asyncio.ensure_future(reader.read(1))  # fin de fichier = client parti
        attente = None
        try:
            for ligne in list(self._derniers.values()):
                writer.write(ligne)
            await writer.drain()
            self._abonnes.add(ab)  # pas d'await depuis la photo : aucun evenement perdu
            while True:
                if attente is None:
                    attente = asyncio.ensure_future(ab.file.get())
                await asyncio.wait({attente, lecture}, return_when=asyncio.FIRST_COMPLETED)
                if attente.done():
                    writer.write(attente.result())
                    attente = None
                    await writer.drain()
                if lecture.done():
                    if lecture.cancelled() or lecture.exception() or lecture.result() == b"":
                        break
                    lecture = asyncio.ensure_future(reader.read(1))  # octet ignore
        except OSError:
            pass  # client disparu : retrait silencieux
        finally:
            self._abonnes.discard(ab)
            taches = [t for t in (lecture, attente) if t is not None]
            for t in taches:
                t.cancel()
            await asyncio.gather(*taches, return_exceptions=True)
            writer.close()
            try:
                await writer.wait_closed()
            except OSError:
                pass


class Commandes:
    """Socket de commandes : une requete JSON par ligne, une reponse JSON par ligne."""

    def __init__(self, gestionnaires: dict[str, Callable[[dict], Awaitable[dict]]]) -> None:
        self._gestionnaires = gestionnaires

    async def _repondre(self, ligne: bytes) -> dict:
        try:
            req = json.loads(ligne)
        except ValueError:  # JSON invalide ou UTF-8 invalide
            return {"ok": False, "erreur": "json invalide"}
        nom = req.get("cmd") if isinstance(req, dict) else None
        gestionnaire = self._gestionnaires.get(nom) if isinstance(nom, str) else None
        if gestionnaire is None:
            return {"ok": False, "erreur": "commande inconnue"}
        try:
            resultat = await gestionnaire(req)
        except (KeyError, TypeError, ValueError) as e:
            return {"ok": False, "erreur": str(e)}
        except Exception as e:  # noqa: BLE001 - le collecteur doit continuer
            journal.exception("commande %s en erreur", nom)
            return {"ok": False, "erreur": str(e)}
        if not isinstance(resultat, dict):
            journal.error("commande %s : reponse invalide (%s)", nom, type(resultat).__name__)
            return {"ok": False, "erreur": "reponse invalide"}
        return {"ok": True, **resultat}

    async def servir(self, reader, writer) -> None:
        try:
            while True:
                try:
                    ligne = await reader.readline()
                except (asyncio.LimitOverrunError, ValueError):
                    break  # ligne trop longue : on ferme la connexion
                if not ligne:
                    break
                writer.write(_encoder(await self._repondre(ligne)))
                await writer.drain()
        except OSError:
            pass
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except OSError:
                pass
