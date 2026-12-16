"""Le direct du site public : une seule connexion au canal public du collecteur, un etat en
memoire, et la meme ligne pour tous les visiteurs, au plus quatre fois par seconde.

Ferme par defaut : tant que le collecteur n'a pas annonce "Direct public allume", rien n'est
montre. Extinction, ou collecteur perdu : l'etat est jete et les pages se vident.

Chaque champ envoye est nomme ici et verifie, en plus du filtre du collecteur (public.py).

Lignes du flux (JSON) :
  {"direct": false}                                   rien a montrer
  {"direct": true, "maintenant": ms, "depuis": ms, ...}   avec ce qui a change :
     gps {ts, lat, lon, cap?, vit?}                   degres, m/s
     vitesse {ts, ms}                                 m/s
     imu {ts, roulis?, tangage?, cap?}                0,01 degre
     batteries {ts, liste: [{nom, c}], max}           degres C
     liaison {connecte, dernier_ms?}
La premiere ligne d'un visiteur porte tout l'etat."""
import asyncio
import json
from collections.abc import AsyncIterator, Callable

from ..local import connecter
from ..public import nombre

PERIODE_S = 0.25
BATTEMENT_S = 15.0
ATTENTE_MIN_S, ATTENTE_MAX_S = 1.0, 15.0
TAILLE_FILE = 40               # 10 s de retard : le visiteur est coupe, sa page se reconnecte
NOM_MAX = 80
CHAMPS = {                     # sorte -> (champs obligatoires, champs facultatifs)
    "gps": (("lat", "lon"), ("cap", "vit")),
    "vitesse": (("ms",), ()),
    "imu": ((), ("roulis", "tangage", "cap")),
}


def _ligne(etat: dict) -> bytes:
    texte = json.dumps(etat, ensure_ascii=False, separators=(",", ":"))
    return b"data: " + texte.encode("utf-8") + b"\n\n"


ETEINT = _ligne({"direct": False})


def partie(ev: dict) -> tuple[str, dict] | None:
    """(nom, valeurs) a montrer pour un evenement public, ou None."""
    t, ts = ev.get("t"), ev.get("ts")
    if not isinstance(t, str) or not nombre(ts):
        return None
    if t in CHAMPS:
        requis, facultatifs = CHAMPS[t]
        if not all(nombre(ev.get(c)) for c in requis):
            return None
        return t, {"ts": ts, **{c: ev[c] for c in requis + facultatifs if nombre(ev.get(c))}}
    if t == "batteries" and isinstance(ev.get("liste"), list):
        liste = [{"nom": b["nom"][:NOM_MAX], "c": b["c"]} for b in ev["liste"]
                 if isinstance(b, dict) and isinstance(b.get("nom"), str) and nombre(b.get("c"))]
        return (t, {"ts": ts, "liste": liste, "max": max(b["c"] for b in liste)}) if liste else None
    if t == "liaison" and isinstance(ev.get("connecte"), bool):
        valeurs = {"connecte": ev["connecte"]}
        if nombre(ev.get("dernier_ms")):
            valeurs["dernier_ms"] = ev["dernier_ms"]
        return t, valeurs
    return None


class DirectPublic:
    def __init__(self, adresse: str, maintenant: Callable[[], int]) -> None:
        self._adresse = adresse
        self._maintenant = maintenant
        self.depuis: int | None = None          # debut du direct ; None : eteint
        self._etat: dict[str, dict] = {}        # recu du collecteur ; montre si allume
        self._change: set[str] = set()
        self._files: set[asyncio.Queue[bytes | None]] = set()
        self._reveil = asyncio.Event()
        self._arrete = False
        self._boucle = asyncio.get_running_loop()

    @property
    def allume(self) -> bool:
        return self.depuis is not None

    @property
    def abonnes(self) -> int:
        return len(self._files)

    def _composer(self, noms) -> bytes:
        return _ligne({"direct": True, "maintenant": self._maintenant(), "depuis": self.depuis,
                       **{n: self._etat[n] for n in sorted(noms)}})

    # --- visiteurs ---

    def abonner(self) -> asyncio.Queue[bytes | None]:
        """File d'un visiteur ; None marque la fin du flux."""
        file: asyncio.Queue[bytes | None] = asyncio.Queue(TAILLE_FILE)
        file.put_nowait(self._composer(self._etat) if self.allume else ETEINT)
        if self._arrete:
            file.put_nowait(None)
        else:
            self._files.add(file)
        return file

    def desabonner(self, file: asyncio.Queue) -> None:
        self._files.discard(file)

    def _vider(self, file: asyncio.Queue) -> None:
        while not file.empty():
            file.get_nowait()

    def _couper(self, file: asyncio.Queue) -> None:
        self._files.discard(file)
        self._vider(file)
        file.put_nowait(None)

    def _diffuser(self, ligne: bytes) -> None:
        for file in list(self._files):
            try:
                file.put_nowait(ligne)
            except asyncio.QueueFull:           # visiteur trop lent : les autres continuent
                self._couper(file)

    def arreter(self) -> None:
        """Termine tous les flux (arret du serveur) ; appelable de n'importe quel fil."""
        self._boucle.call_soon_threadsafe(self._finir)

    def _finir(self) -> None:
        self._arrete = True
        for file in list(self._files):
            self._couper(file)

    # --- collecteur ---

    def _eteindre(self) -> None:
        """Plus rien a montrer. Ce qui attend dans les files est jete : une page en retard ne
        recoit plus aucune position apres l'extinction."""
        self._etat.clear()
        self._change.clear()
        if not self.allume:
            return
        self.depuis = None
        for file in self._files:
            self._vider(file)
            file.put_nowait(ETEINT)

    def _recevoir(self, ev: dict) -> None:
        if ev.get("t") == "direct":
            depuis = ev.get("depuis_ms", ev.get("ts"))
            if ev.get("allume") is not True or not nombre(depuis):
                self._eteindre()
                return
            self.depuis = depuis
            self._change.update(self._etat)      # recu avant l'annonce : a montrer maintenant
        else:
            p = partie(ev)
            if p is None:
                return
            self._etat[p[0]] = p[1]
            self._change.add(p[0])
        self._reveil.set()

    async def tourner(self) -> None:
        envoi = asyncio.create_task(self._envoyer())
        suivi = asyncio.create_task(self._suivre())
        try:
            # aucune des deux ne finit d'elle-meme : la premiere erreur remonte
            await asyncio.gather(envoi, suivi)
        finally:
            envoi.cancel()
            suivi.cancel()
            await asyncio.gather(envoi, suivi, return_exceptions=True)

    async def _envoyer(self) -> None:
        """Une ligne par periode au plus, avec ce qui a change depuis la precedente."""
        while True:
            await self._reveil.wait()
            self._reveil.clear()
            if self.allume:
                noms, self._change = self._change, set()
                if self._files:
                    self._diffuser(self._composer(noms))
            await asyncio.sleep(PERIODE_S)

    async def _suivre(self) -> None:
        attente = ATTENTE_MIN_S
        while True:
            try:
                reader, writer = await connecter(self._adresse)
            except OSError:
                pass
            else:
                attente = ATTENTE_MIN_S
                try:
                    await self._lire(reader)
                finally:
                    writer.transport.abort()
                    self._eteindre()
            await asyncio.sleep(attente)
            attente = min(attente * 2, ATTENTE_MAX_S)

    async def _lire(self, reader: asyncio.StreamReader) -> None:
        while True:
            try:
                ligne = await reader.readline()
            except (OSError, ValueError):       # coupure, ou ligne trop longue
                return
            if not ligne:
                return
            try:
                ev = json.loads(ligne)
            except ValueError:
                continue
            if isinstance(ev, dict):
                self._recevoir(ev)


async def flux(direct: DirectPublic) -> AsyncIterator[bytes]:
    """Le flux d'un visiteur, avec un battement quand rien ne passe (les relais coupent les
    connexions muettes)."""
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
