"""Le direct du bateau dans la console : une seule connexion au canal complet du
collecteur, redistribuee aux navigateurs en flux text/event-stream."""
import asyncio
import json
import logging
from collections.abc import AsyncIterator

from starlette.requests import Request
from starlette.responses import StreamingResponse

from ..commande import envoyer
from ..local import Canal, connecter

journal = logging.getLogger(__name__)

PERIODE_SPECTATEUR_S = 10.0   # le collecteur oublie un spectateur au bout de 30 s
BATTEMENT_S = 15.0
ATTENTE_MIN_S = 1.0           # attente avant de se reconnecter au collecteur, doublee a chaque echec
ATTENTE_MAX_S = 30.0
DELAI_COMMANDE_S = 5.0


def _ligne(ev: dict) -> bytes:
    return b"data: " + json.dumps(ev, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n\n"


class Direct:
    def __init__(self, adresse_complet: str, adresse_commandes: str,
                 taille_file: int = 1000) -> None:
        self._adresse_complet = adresse_complet
        self._adresse_commandes = adresse_commandes
        self._taille_file = taille_file
        self._files: set[asyncio.Queue[bytes | None]] = set()
        self._il_y_a_du_monde = asyncio.Event()
        self.photo: dict[str, dict] = {}
        self.collecteur = False
        self._arrete = False
        self._boucle = asyncio.get_running_loop()

    @property
    def abonnes(self) -> int:
        return len(self._files)

    def abonner(self) -> asyncio.Queue[bytes | None]:
        """Inscrit un navigateur : sa file recoit d'abord l'etat du canal (s'il est coupe)
        et la photo, puis le direct. None marque la fin du flux."""
        debut = [] if self.collecteur else [_ligne({"t": "console", "collecteur": False})]
        debut += [_ligne(ev) for ev in self.photo.values()]
        file: asyncio.Queue[bytes | None] = asyncio.Queue(self._taille_file + len(debut))
        for ligne in debut:
            file.put_nowait(ligne)
        if self._arrete:
            file.put_nowait(None)
            return file
        self._files.add(file)
        self._il_y_a_du_monde.set()
        return file

    def desabonner(self, file: asyncio.Queue) -> None:
        self._files.discard(file)
        if not self._files:
            self._il_y_a_du_monde.clear()

    def arreter(self) -> None:
        """Termine tous les flux ouverts (arret du serveur) ; a appeler de n'importe quel fil."""
        self._boucle.call_soon_threadsafe(self._finir)

    def _finir(self) -> None:
        self._arrete = True
        for file in list(self._files):
            self.desabonner(file)
            while not file.empty():
                file.get_nowait()
            file.put_nowait(None)

    def _diffuser(self, ligne: bytes) -> None:
        for file in list(self._files):
            try:
                file.put_nowait(ligne)
            except asyncio.QueueFull:
                # navigateur trop lent : on le coupe, les autres ne sont pas touches
                self.desabonner(file)
                while not file.empty():
                    file.get_nowait()
                file.put_nowait(None)

    def _etat(self, collecteur: bool) -> None:
        self.collecteur = collecteur
        self._diffuser(_ligne({"t": "console", "collecteur": collecteur}))

    async def tourner(self) -> None:
        """Suit le canal complet et envoie les commandes spectateur, jusqu'a annulation."""
        spectateur = asyncio.create_task(self._spectateur())
        try:
            await self._suivre()
        finally:
            spectateur.cancel()
            await asyncio.gather(spectateur, return_exceptions=True)

    async def _suivre(self) -> None:
        attente = ATTENTE_MIN_S
        while True:
            try:
                reader, writer = await connecter(self._adresse_complet)
            except OSError:
                reader = writer = None
            if reader is not None:
                attente = ATTENTE_MIN_S
                try:
                    await self._lire(reader)
                finally:
                    writer.transport.abort()
                self._etat(False)
            await asyncio.sleep(attente)
            attente = min(attente * 2, ATTENTE_MAX_S)

    async def _lire(self, reader: asyncio.StreamReader) -> None:
        # la photo est celle que le collecteur renvoie a chaque connexion
        self.photo = {}
        self._etat(True)
        while True:
            try:
                ligne = await reader.readline()
            except (OSError, ValueError):  # coupure, ou ligne trop longue
                return
            if not ligne:
                return
            try:
                ev = json.loads(ligne)
            except ValueError:
                continue
            if not isinstance(ev, dict):
                continue
            self.photo[Canal._cle(ev)] = ev
            self._diffuser(_ligne(ev))

    async def _spectateur(self) -> None:
        while True:
            await self._il_y_a_du_monde.wait()
            try:
                await asyncio.wait_for(
                    envoyer(self._adresse_commandes, {"cmd": "spectateur", "id": "console"}),
                    DELAI_COMMANDE_S)
            except (OSError, ValueError, TimeoutError):
                pass  # collecteur arrete : on reessaie au prochain tour
            await asyncio.sleep(PERIODE_SPECTATEUR_S)


async def _flux(direct: Direct) -> AsyncIterator[bytes]:
    file = direct.abonner()
    try:
        while True:
            try:
                ligne = await asyncio.wait_for(file.get(), BATTEMENT_S)
            except TimeoutError:
                yield b": battement\n\n"
                continue
            if ligne is None:
                return
            yield ligne
    finally:
        direct.desabonner(file)


async def route_direct(request: Request) -> StreamingResponse:
    return StreamingResponse(
        _flux(request.app.state.direct), media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})
