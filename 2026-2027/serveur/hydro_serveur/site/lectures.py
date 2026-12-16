"""Lectures de public.db pour le site : peu a la fois, et le resultat sert a tous.

Lire une longue sortie prend du temps a la Pi. Chaque reponse est donc fabriquee une fois, gardee
compressee quelques secondes ou minutes, et partagee par tous les visiteurs qui la demandent."""
import asyncio
import gzip
import json
import time
from collections import OrderedDict
from collections.abc import Callable, Hashable
from dataclasses import dataclass

from starlette.concurrency import run_in_threadpool

A_LA_FOIS = 2                  # lectures longues en meme temps
EN_ATTENTE_MAX = 20            # au-dela, refus tout de suite
MEMOIRE_MAX = 24_000_000       # octets de reponses gardees
TAILLE_MIN_GZIP = 1000


class Occupe(Exception):
    """Trop de lectures en attente : reessayer plus tard."""


@dataclass(frozen=True)
class Corps:
    octets: bytes
    comprime: bool

    def clair(self) -> bytes:
        return gzip.decompress(self.octets) if self.comprime else self.octets


def fabriquer(objet) -> Corps:
    octets = json.dumps(objet, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(octets) < TAILLE_MIN_GZIP:
        return Corps(octets, False)
    return Corps(gzip.compress(octets, 5), True)


class Lectures:
    def __init__(self, horloge: Callable[[], float] = time.monotonic) -> None:
        self._horloge = horloge
        self._places = asyncio.Semaphore(A_LA_FOIS)
        self._en_cours: dict[Hashable, asyncio.Task] = {}
        self._gardes: OrderedDict[Hashable, tuple[float, Corps]] = OrderedDict()
        self._memoire = 0

    async def lire(self, cle: Hashable, duree_s: float, fonction, *args) -> Corps | None:
        """Reponse de fonction(*args), gardee duree_s ; None n'est pas garde."""
        garde = self._gardes.get(cle)
        if garde is not None:
            if self._horloge() < garde[0]:
                self._gardes.move_to_end(cle)
                return garde[1]
            self._oublier(cle)
        tache = self._en_cours.get(cle)
        if tache is None:
            if len(self._en_cours) >= A_LA_FOIS + EN_ATTENTE_MAX:
                raise Occupe
            tache = self._en_cours[cle] = asyncio.create_task(
                self._lire(cle, duree_s, fonction, args))
            tache.add_done_callback(lambda t: self._fini(cle, t))
        # shield : un visiteur qui part n'interrompt pas la lecture attendue par les autres
        return await asyncio.shield(tache)

    async def _lire(self, cle: Hashable, duree_s: float, fonction, args) -> Corps | None:
        def travail() -> Corps | None:
            objet = fonction(*args)
            return None if objet is None else fabriquer(objet)
        async with self._places:
            corps = await run_in_threadpool(travail)
        if corps is not None:
            self._gardes[cle] = (self._horloge() + duree_s, corps)
            self._memoire += len(corps.octets)
            while self._memoire > MEMOIRE_MAX:
                self._oublier(next(iter(self._gardes)))
        return corps

    def _fini(self, cle: Hashable, tache: asyncio.Task) -> None:
        del self._en_cours[cle]
        if not tache.cancelled():
            tache.exception()          # lue : pas d'avertissement si plus personne n'attend

    def _oublier(self, cle: Hashable) -> None:
        self._memoire -= len(self._gardes.pop(cle)[1].octets)
