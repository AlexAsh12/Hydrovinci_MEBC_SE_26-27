"""Sockets locaux du collecteur : deux canaux de diffusion et un socket de commandes.

Adresses : "tcp:HOTE:PORT" (PC de dev) ou "unix:/chemin" (Pi, Linux seulement).
Messages : une ligne JSON par message, en UTF-8.
"""

import asyncio
import json
import logging
import os
import shutil
import socket
import stat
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
    # unix : on retire l'ancien socket (laisse par un collecteur arrete) mais jamais un
    # autre fichier, on lie le socket, on fixe droits 0660 et groupe, et seulement ensuite
    # on ecoute : jamais joignable avec de mauvais droits.
    try:
        mode = os.lstat(a).st_mode
    except FileNotFoundError:
        pass
    else:
        if not stat.S_ISSOCK(mode):
            raise FileExistsError(f"{a} existe et n'est pas un socket : a retirer a la main")
        os.unlink(a)
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        ancien = os.umask(0o117)
        try:
            sock.bind(a)
        finally:
            os.umask(ancien)
        os.chmod(a, 0o660)
        if groupe:
            shutil.chown(a, group=groupe)
        return await asyncio.start_unix_server(sur_client, sock=sock, limit=TAILLE_MAX_LIGNE)
    except BaseException:
        sock.close()
        try:
            os.unlink(a)
        except FileNotFoundError:
            pass
        raise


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
        ab.writer.transport.abort()  # close() attendrait un tampon qui ne se vide jamais
        ab.tache.cancel()

    async def servir(self, reader, writer) -> None:
        ab = _Abonne(self._taille_file, writer, asyncio.current_task())
        lecture = asyncio.ensure_future(reader.read(1))  # fin de fichier = client parti
        attente = None
        try:
            # photo et inscription dans le meme troncon synchrone, avant tout await :
            # les evenements publies pendant drain() vont dans la file, sans trou
            for ligne in list(self._derniers.values()):
                writer.write(ligne)
            self._abonnes.add(ab)
            await writer.drain()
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
            await _fermer(writer)


async def _fermer(writer) -> None:
    """Ferme proprement, mais coupe net si le tampon ne se vide pas."""
    writer.close()
    try:
        await asyncio.wait_for(writer.wait_closed(), 1.0)
    except (OSError, TimeoutError):
        writer.transport.abort()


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
            await _fermer(writer)
