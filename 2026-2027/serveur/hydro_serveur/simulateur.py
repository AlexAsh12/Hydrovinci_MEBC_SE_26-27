"""Bateau simule : sert un fichier de boite noire comme flux SSE du bateau.

Meme comportement que pi0/src/tableau_bord.c : GET /flux (flux SSE avec photo de l'etat
courant), GET /trace, POST /message, /reseau et /gps (proteges par l'en-tete X-Hydrovinci).

    python -m hydro_serveur.simulateur --fichier F [--vitesse 1] [--hote 127.0.0.1]
                                       [--port 8090] [--boucle] [--reseau wifi|4g]
"""
import argparse
import asyncio
import json
from pathlib import Path

from . import evenements

ENTETE_FLUX = (b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nCache-Control: no-store\r\n"
               b"Connection: keep-alive\r\n\r\nretry: 1000\n\n")
MAX_ENTETES = 8192        # taille maxi du bloc d'en-tetes
MAX_CORPS = 300           # taille maxi du corps d'un POST
TAILLE_FILE = 1000        # evenements en attente par client /flux avant abandon du client
DELAI_REQUETE = 10.0      # secondes pour recevoir une requete complete
PAUSE_MIN = 0.05          # secondes d'attente minimale entre deux passes en boucle
SORTES_IGNOREES = {"session", "journal", "horloge"}


def _json(ev: dict) -> str:
    return json.dumps(ev, separators=(",", ":"), ensure_ascii=False)


def _cle(ev: dict) -> str:
    """Cle de la photo : la sorte, ou bms1 / bms2 selon l'id."""
    if ev.get("t") == "bms":
        return f"bms{ev.get('id')}"
    return str(ev.get("t"))


class Simulateur:
    def __init__(self, evenements: list[dict], vitesse: float = 1.0, boucle: bool = False,
                 reseau: str | None = None, nom: str | None = None) -> None:
        self._evenements = evenements
        self._nom = nom          # comme tailscale serve : 404 si l'en-tete Host differe
        self.refus = 0
        self._vitesse = vitesse
        self._boucle = boucle
        self._reseau = reseau
        self.messages: list[str] = []
        self.priorites: list[str] = []
        self.cadences: list[str] = []
        self.connexions = 0
        self._derniers: dict[str, str] = {}
        self._clients: dict[asyncio.Queue, asyncio.Task] = {}
        self._serveur: asyncio.Server | None = None
        self._lecture: asyncio.Task | None = None
        self._taches: set[asyncio.Task] = set()

    async def demarrer(self, hote: str = "127.0.0.1", port: int = 0, lecture: bool = True) -> int:
        self._serveur = await asyncio.start_server(self._client, hote, port, limit=MAX_ENTETES)
        if lecture:
            self._lecture = asyncio.create_task(self._lire())
        return self._serveur.sockets[0].getsockname()[1]

    async def emettre(self, ev: dict) -> None:
        """Garde le dernier evenement de sa sorte et l'envoie a tous les clients."""
        ev = {k: v for k, v in ev.items() if k not in ("ts", "up")}
        ligne = _json(ev)
        self._derniers[_cle(ev)] = ligne
        octets = f"data: {ligne}\n\n".encode()
        for file, tache in list(self._clients.items()):
            try:
                file.put_nowait(octets)
            except asyncio.QueueFull:   # client bloque : on l'abandonne, jamais d'attente
                del self._clients[file]
                tache.cancel()

    async def arreter(self) -> None:
        if self._serveur:
            self._serveur.close()
        taches = list(self._taches)
        if self._lecture:
            taches.append(self._lecture)
        for t in taches:
            t.cancel()
        await asyncio.gather(*taches, return_exceptions=True)
        if self._serveur:
            await self._serveur.wait_closed()
            self._serveur = None
        self._clients.clear()

    # --- lecture du fichier ---

    async def _lire(self) -> None:
        evs = [e for e in self._evenements if e.get("t") not in SORTES_IGNOREES
               and not (self._reseau and e.get("t") == "reseau")]
        if not evs or not self._evenements:
            return
        up0 = self._evenements[0].get("up", 0)
        boucle = asyncio.get_running_loop()
        while True:
            debut = boucle.time()
            for ev in evs:
                attente = debut + (ev.get("up", 0) - up0) / 1000 / self._vitesse - boucle.time()
                await asyncio.sleep(max(attente, 0))
                await self.emettre(ev)
            if not self._boucle:
                return
            # pause entre deux passes (1 s / vitesse, au moins PAUSE_MIN) : jamais de tour a vide
            await asyncio.sleep(max(1.0 / self._vitesse, PAUSE_MIN))

    # --- serveur HTTP minimal ---

    async def _client(self, lecteur: asyncio.StreamReader, ecrivain: asyncio.StreamWriter) -> None:
        tache = asyncio.current_task()
        self._taches.add(tache)
        try:
            await self._traiter(lecteur, ecrivain)
        except (asyncio.CancelledError, ConnectionError, OSError):
            pass
        finally:
            self._taches.discard(tache)
            ecrivain.close()

    async def _traiter(self, lecteur, ecrivain) -> None:
        try:
            bloc = await asyncio.wait_for(lecteur.readuntil(b"\r\n\r\n"), DELAI_REQUETE)
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, asyncio.TimeoutError):
            return
        ligne, *lignes = bloc[:-4].decode("latin-1").split("\r\n")
        parties = ligne.split(" ")
        if len(parties) != 3 or not parties[2].startswith("HTTP/1."):
            await self._repondre(ecrivain, "400 Bad Request")
            return
        methode, chemin = parties[0], parties[1].split("?")[0]
        entetes = {}
        for l in lignes:
            nom, _, valeur = l.partition(":")
            entetes[nom.strip().lower()] = valeur.strip()

        if self._nom is not None and entetes.get("host", "").split(":")[0] != self._nom:
            self.refus += 1
            await self._repondre(ecrivain, "404 Not Found")
        elif methode == "GET" and chemin == "/flux":
            await self._flux(lecteur, ecrivain)
        elif methode == "GET" and chemin == "/trace":
            await self._repondre(ecrivain, "200 OK", b'{"points":[]}')
        elif methode == "POST" and chemin in ("/message", "/reseau", "/gps"):
            await self._post(chemin, entetes, lecteur, ecrivain)
        else:
            await self._repondre(ecrivain, "404 Not Found")

    async def _repondre(self, ecrivain, statut: str, corps: bytes = b"") -> None:
        ecrivain.write(f"HTTP/1.1 {statut}\r\nContent-Length: {len(corps)}\r\n"
                       "Connection: close\r\n\r\n".encode() + corps)
        await ecrivain.drain()

    async def _post(self, chemin, entetes, lecteur, ecrivain) -> None:
        if "x-hydrovinci" not in entetes:
            await self._repondre(ecrivain, "403 Forbidden")
            return
        longueur = entetes.get("content-length", "")
        if not (longueur.isascii() and longueur.isdigit()):
            await self._repondre(ecrivain, "400 Bad Request")
            return
        n = int(longueur)
        if n > MAX_CORPS:
            await self._repondre(ecrivain, "413 Payload Too Large")
            return
        try:
            corps = await asyncio.wait_for(lecteur.readexactly(n), DELAI_REQUETE)
            texte = corps.decode("utf-8")
        except (asyncio.IncompleteReadError, asyncio.TimeoutError, UnicodeDecodeError):
            await self._repondre(ecrivain, "400 Bad Request")
            return
        if chemin == "/message":
            if n == 0:
                await self._repondre(ecrivain, "400 Bad Request")
                return
            self.messages.append(texte)
        elif chemin == "/gps":
            if texte not in ("1", "2", "5", "10"):
                await self._repondre(ecrivain, "400 Bad Request")
                return
            self.cadences.append(texte)
        else:
            if texte not in ("wifi", "4g"):
                await self._repondre(ecrivain, "400 Bad Request")
                return
            self.priorites.append(texte)
        await self._repondre(ecrivain, "200 OK")

    async def _flux(self, lecteur, ecrivain) -> None:
        self.connexions += 1
        file: asyncio.Queue = asyncio.Queue(TAILLE_FILE)
        ecrivain.write(ENTETE_FLUX)
        photo = dict(self._derniers)
        if self._reseau:
            photo["reseau"] = _json({
                "t": "reseau", "actif": self._reseau,
                "iface": "wlan0" if self._reseau == "wifi" else "usb0",
                "priorite": "wifi", "wifi": 1, "4g": 1, "bascule": 1})
        for ligne in photo.values():
            ecrivain.write(f"data: {ligne}\n\n".encode())
        self._clients[file] = asyncio.current_task()
        fin = asyncio.create_task(lecteur.read(1))   # le client ferme : on s'arrete
        suivant = None
        try:
            while True:
                suivant = asyncio.create_task(file.get())
                fait, _ = await asyncio.wait({suivant, fin}, return_when=asyncio.FIRST_COMPLETED)
                if suivant not in fait:
                    return
                ecrivain.write(suivant.result())
                await ecrivain.drain()
        finally:
            if suivant:
                suivant.cancel()
                await asyncio.gather(suivant, return_exceptions=True)
            self._clients.pop(file, None)
            fin.cancel()
            await asyncio.gather(fin, return_exceptions=True)


async def _servir(args) -> None:
    sim = Simulateur(evenements.lire_fichier(args.fichier), args.vitesse, args.boucle, args.reseau)
    port = await sim.demarrer(args.hote, args.port)
    print(f"Bateau simule : http://{args.hote}:{port}/flux", flush=True)
    try:
        await asyncio.Event().wait()
    finally:
        await sim.arreter()


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description="Bateau simule (flux SSE depuis une boite noire)")
    p.add_argument("--fichier", required=True, type=Path)
    p.add_argument("--vitesse", type=float, default=1.0)
    p.add_argument("--hote", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8090)
    p.add_argument("--boucle", action="store_true")
    p.add_argument("--reseau", choices=["wifi", "4g"])
    args = p.parse_args(argv)
    if args.vitesse <= 0:
        p.error("--vitesse doit etre positive")
    try:
        asyncio.run(_servir(args))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
