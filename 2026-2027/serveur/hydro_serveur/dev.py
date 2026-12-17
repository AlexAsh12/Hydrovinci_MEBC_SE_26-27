"""Developpement sur le PC seulement : bateau simule, collecteur, console et site public dans
un seul processus.

    python -m hydro_serveur.dev [--fichier BOITE] [--vitesse 1] [--carte DOSSIER] [--port 8081]
                                [--port-site 8082]

Adresses tcp: sur 127.0.0.1, donnees dans un dossier temporaire efface a l'arret. Sans
--fichier, une sortie de demonstration (quelques minutes devant le port de Monaco) est
fabriquee et tourne en boucle. Cree le membre "dev" et une session, puis affiche
http://localhost:<port>/#jeton=<jeton> : rien de cela n'existe dans l'API de la console. Le
site public ne montre le direct qu'une fois "Direct public" allume dans la console.
"""
import argparse
import asyncio
import contextlib
import dataclasses
import json
import logging
import math
import shutil
import socket
import sys
import tempfile
import time
from pathlib import Path

from . import evenements
from .collecteur import Collecteur, maintenant_ms
from .config import Config, ConfigConsole, ConfigSite
from .console import acces, base_console
from .console.__main__ import creer_serveur
from .console.app import creer_app
from .simulateur import Simulateur
from .site import __main__ as site
from .site.app import creer_app as creer_site

journal = logging.getLogger(__name__)

HOTE = "127.0.0.1"
LOCAL = f"tcp:{HOTE}:0"
FICHIERS_CARTE = ("fond.pmtiles", "relief.pmtiles")
MESSAGES_PRETS = ("Rentre au ponton", "Ralentis", "Tout va bien ?")
DELAI_DEMARRAGE_S = 10.0
DELAI_ARRET_S = 10.0

# Sortie de demonstration : une boucle devant le port Hercule (Monaco)
DUREE_DEMO_S = 300
CENTRE_DEMO = (43.7360, 7.4375)   # lat, lon : en mer, a l'est de la digue du port
RAYONS_DEMO_M = (180.0, 250.0)    # nord-sud, est-ouest
M_PAR_DEG_LAT = 111_320.0


def _port_libre() -> int:
    with socket.socket() as s:
        s.bind((HOTE, 0))
        return s.getsockname()[1]


# --- sortie de demonstration -------------------------------------------------------------

def _position(t: float) -> tuple[float, float]:
    """Position (lat, lon) a l'instant t de la boucle ; la boucle se referme en DUREE_DEMO_S."""
    phase = 2 * math.pi * t / DUREE_DEMO_S
    angle = phase + 0.15 * math.sin(2 * phase)   # plus vite sur un cote : la vitesse varie
    m_par_deg_lon = M_PAR_DEG_LAT * math.cos(math.radians(CENTRE_DEMO[0]))
    return (CENTRE_DEMO[0] + RAYONS_DEMO_M[0] * math.sin(angle) / M_PAR_DEG_LAT,
            CENTRE_DEMO[1] + RAYONS_DEMO_M[1] * math.cos(angle) / m_par_deg_lon)


def _route(t: float, dt: float = 0.5) -> tuple[float, float]:
    """(vitesse m/s, cap en degres) par difference finie sur la boucle."""
    (la0, lo0), (la1, lo1) = _position(t - dt), _position(t + dt)
    nord = (la1 - la0) * M_PAR_DEG_LAT
    est = (lo1 - lo0) * M_PAR_DEG_LAT * math.cos(math.radians(CENTRE_DEMO[0]))
    return math.hypot(nord, est) / (2 * dt), math.degrees(math.atan2(est, nord)) % 360


def sortie_demo(debut_ms: int | None = None) -> list[dict]:
    """Evenements d'une sortie de demonstration, au format de la boite noire."""
    up0 = 1000
    decalage = (maintenant_ms() if debut_ms is None else debut_ms) - up0
    evs: list[dict] = []

    def ev(up: int, t: str, **champs) -> None:
        evs.append({"ts": up + decalage, "up": up, "t": t, **champs})

    ev(up0, "session", version=1, numero=1, horloge_synchro=1)
    pt = 0
    for k in range(1, DUREE_DEMO_S * 10 + 1):       # pas de 100 ms
        up = up0 + 100 * k
        s = k / 10
        vit, cap = _route(s)
        if k % 2 == 0:                               # 5 Hz : attitude et mouvement
            roulis = 600 * math.sin(2 * math.pi * s / 7) + 250 * math.sin(2 * math.pi * s / 1.9)
            tangage = 300 * math.sin(2 * math.pi * s / 2.3) - 150
            ev(up, "imu", roulis=round(roulis), tangage=round(tangage),
               cap=round(((cap + 4 * math.sin(s / 3)) % 360) * 100) % 36000,
               precision=3, incertitude=150)
            ev(up, "mouv", acc_avant=round(40 * math.sin(s / 5)),
               acc_lateral=round(vit * vit / 200 * 100), acc_vertical=round(30 * math.sin(s * 3)),
               vit_roulis=round(80 * math.cos(2 * math.pi * s / 7)),
               vit_tangage=round(50 * math.cos(2 * math.pi * s / 2.3)),
               giration=round(360 / DUREE_DEMO_S * 10))
        if k % 5 == 0:                               # 2 Hz : vitesse estimee et puissance
            ev(up, "vitesse", src="gps+imu", ms=round(vit + 0.05 * math.sin(s), 3), sigma=0.12)
            courant_ma = round(18_000 + 6_000 * math.sin(s / 20))
            tension_mv = round(47_800 - courant_ma / 50 - 5 * s)
            ev(up, "power", mv=tension_mv, ma=courant_ma, mw=round(tension_mv * courant_ma / 1000))
        if k % 10 == 0:                              # 1 Hz : GPS et BMS
            lat, lon = _position(s)
            heure = time.strftime("%H:%M:%S", time.gmtime((up + decalage) / 1000))
            ev(up, "gps", fix=1, lat=round(lat, 7), lon=round(lon, 7), vit=round(vit, 2),
               cap=round(cap, 1), alt=0.0, heure=heure, pt=pt)
            pt += 1
            for ident in (1, 2):
                soc = 900 - round(s * 0.4) - 15 * ident
                cellules = [3550 + soc // 20 + (i * 7) % 11 for i in range(13)]   # 13S, mV
                ev(up, "bms", id=ident, ok=1, tension=round(sum(cellules) / 10),
                   courant=round(900 + 300 * math.sin(s / 20)), soc=soc,
                   restant=round(soc * 2), cellules=cellules,
                   temps=[round(280 + s / 10 + 10 * ident), round(275 + s / 12)])
        if k % 20 == 0:                              # toutes les 2 s : sondes
            ev(up, "temp", sondes=[
                {"rom": "28FF4A1B00000011", "c": round(2900 + s * 2), "nom": "Batterie 1"},
                {"rom": "28FF4A1B00000022", "c": round(3100 + s * 2), "nom": "Batterie 2"},
                {"rom": "28FF4A1B00000033", "c": round(4200 + s * 4), "nom": "Moteur"}])
        if k % 50 == 0:                              # toutes les 5 s : module 4G
            ev(up, "sim", actif=1, present=1, carte="prete", reseau=1,
               signal=18 + round(3 * math.sin(s / 30)), techno="LTE", operateur="Monaco Telecom",
               gps=1, gps_hz=1, fix=1, sats=11, sats_db=41, attente=0, envoyes=0, recus=0)
        if k % 100 == 0 or k == 1:                   # toutes les 10 s : lien Internet
            ev(up, "reseau", actif="4g", iface="usb0", priorite="wifi", wifi=-1, **{"4g": 1},
               bascule=1, octets_4g=740_000_000 + 900 * k)
        if k % 10 == 0:                              # 1 Hz : ESP32 et ecran du bateau
            ev(up, "etat", esp=1, uart=1, trames=19 * k // 10, crc=0, age=40, ecran="1920x1080",
               affichage=1)
    return evs


def ecrire_demo(chemin: Path) -> Path:
    chemin = Path(chemin)
    with open(chemin, "w", encoding="utf-8", newline="\n") as f:
        for ev in sortie_demo():
            f.write(json.dumps(ev, separators=(",", ":"), ensure_ascii=False) + "\n")
    return chemin


# --- lancement -------------------------------------------------------------------------

@dataclasses.dataclass
class Dev:
    dossier: Path
    port: int
    jeton: str
    simulateur: Simulateur
    collecteur: Collecteur
    serveur: object
    tache_serveur: asyncio.Task
    port_site: int
    serveur_site: object
    tache_site: asyncio.Task

    @property
    def url(self) -> str:
        return f"http://localhost:{self.port}/#jeton={self.jeton}"

    async def attendre(self) -> None:
        """Rend la main quand le serveur de la console s'arrete. Annuler l'attente (Ctrl+C)
        n'annule pas le serveur : arreter() le ferme ensuite proprement."""
        await asyncio.shield(self.tache_serveur)

    async def arreter(self) -> None:
        """Arrete console, site, collecteur et bateau simule, puis efface le dossier."""
        try:
            await _arreter_web(self.serveur, self.tache_serveur)
            await _arreter_web(self.serveur_site, self.tache_site)
        finally:
            try:
                await self.collecteur.arreter()
            finally:
                await self.simulateur.arreter()
                shutil.rmtree(self.dossier, ignore_errors=True)


async def _lancer_web(serveur, port: int) -> asyncio.Task:
    """Lance un serveur web et attend qu'il ecoute."""
    # les signaux restent a asyncio.run (Ctrl+C annule la tache principale, cf. main)
    serveur.capture_signals = contextlib.nullcontext
    tache = asyncio.create_task(serveur.serve())
    fin = asyncio.get_running_loop().time() + DELAI_DEMARRAGE_S
    while not serveur.started:
        if tache.done():
            await tache   # leve l'erreur du serveur s'il y en a une
            raise OSError(f"le serveur n'a pas demarre (port {port} pris ?)")
        if asyncio.get_running_loop().time() > fin:
            raise TimeoutError("le serveur ne demarre pas")
        await asyncio.sleep(0.02)
    return tache


async def _arreter_web(serveur, tache: asyncio.Task) -> None:
    if not tache.done():
        direct = getattr(serveur.config.app.state, "direct", None)
        if direct is not None:
            direct.arreter()       # sinon les flux ouverts retiennent l'arret
        serveur.should_exit = True
        await asyncio.wait_for(asyncio.shield(tache), DELAI_ARRET_S)


async def demarrer(fichier: Path | None = None, vitesse: float = 1.0,
                   carte: Path | None = None, port: int = 8081, port_site: int = 0) -> Dev:
    """Lance le tout ; port 0 : un port libre. A arreter par Dev.arreter()."""
    if vitesse <= 0:
        raise ValueError("vitesse : nombre positif attendu")
    dossier = Path(tempfile.mkdtemp(prefix="hydro-dev-"))
    sim = collecteur = serveur = tache = None
    try:
        source = Path(fichier) if fichier is not None else ecrire_demo(dossier / "demo.jsonl")
        evs = evenements.lire_fichier(source)
        if not evs:
            raise ValueError(f"aucun evenement lisible dans {source}")
        if carte is not None:
            (dossier / "carte").mkdir()
            for nom in FICHIERS_CARTE:
                if (Path(carte) / nom).is_file():
                    shutil.copyfile(Path(carte) / nom, dossier / "carte" / nom)
                else:
                    journal.warning("carte : %s absent de %s", nom, carte)

        sim = Simulateur(evs, vitesse, boucle=True)
        port_sim = await sim.demarrer(HOTE, 0)
        cfg = Config(
            url_flux=f"http://{HOTE}:{port_sim}/flux", dossier_donnees=dossier,
            adresse_complet=LOCAL, groupe_complet=None, adresse_public=LOCAL,
            groupe_public=None, adresse_commandes=LOCAL, groupe_commandes=None,
            sondes_batteries=frozenset(), prefixe_batteries="Batterie", fuseau="Europe/Paris")
        collecteur = Collecteur(cfg)
        await collecteur.demarrer()
        cfg = dataclasses.replace(
            cfg, adresse_complet=collecteur.adresses["complet"],
            adresse_public=collecteur.adresses["public"],
            adresse_commandes=collecteur.adresses["commandes"])

        port = port or _port_libre()   # l'origine doit porter le vrai port
        cfgc = ConfigConsole(
            adresse=HOTE, port=port, origine=f"http://localhost:{port}", rp_id="localhost",
            hotes=frozenset({"localhost", HOTE}), url_bateau=f"http://{HOTE}:{port_sim}",
            messages_prets=MESSAGES_PRETS, seuil_place_mo=100,
            dossier_console=dossier / "console")
        conn = base_console.ouvrir(cfgc.dossier_console / "console.db")
        try:
            maintenant = maintenant_ms()
            jeton = acces.ouvrir_session(
                conn, acces.creer_membre(conn, "dev", maintenant), maintenant)
        finally:
            conn.close()

        serveur = creer_serveur(creer_app(cfg, cfgc), cfgc)
        tache = await _lancer_web(serveur, port)
        port_site = port_site or _port_libre()
        cfgs = ConfigSite(adresse=HOTE, port=port_site, entete_visiteur="X-Forwarded-For")
        serveur_site = site.creer_serveur(creer_site(cfg, cfgs), cfgs)
        tache_site = await _lancer_web(serveur_site, port_site)
    except BaseException:
        if tache is not None:
            await _arreter_web(serveur, tache)
        if collecteur is not None:
            await collecteur.arreter()
        if sim is not None:
            await sim.arreter()
        shutil.rmtree(dossier, ignore_errors=True)
        raise
    return Dev(dossier, port, jeton, sim, collecteur, serveur, tache,
               port_site, serveur_site, tache_site)


async def _tourner(args) -> None:
    d = await demarrer(args.fichier, args.vitesse, args.carte, args.port, args.port_site)
    print(f"Donnees : {d.dossier} (effacees a l'arret)")
    print(f"Console : {d.url}")
    print(f"Site    : http://localhost:{d.port_site}/")
    print("Ctrl+C pour tout arreter.", flush=True)
    try:
        await d.attendre()
    finally:
        await d.arreter()


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="hydro_serveur.dev",
                                description="Bateau simule, collecteur, console et site (PC de dev)")
    p.add_argument("--fichier", type=Path, help="boite noire a rejouer (sinon demonstration)")
    p.add_argument("--vitesse", type=float, default=1.0, help="vitesse de lecture (1 = reel)")
    p.add_argument("--carte", type=Path, help="dossier avec fond.pmtiles et relief.pmtiles")
    p.add_argument("--port", type=int, default=8081)
    p.add_argument("--port-site", type=int, default=8082)
    args = p.parse_args(argv)
    if args.vitesse <= 0:
        p.error("--vitesse doit etre positive")
    if args.fichier is not None and not args.fichier.is_file():
        p.error(f"fichier introuvable : {args.fichier}")
    logging.basicConfig(level=logging.INFO, stream=sys.stderr,
                        format="%(levelname)s %(name)s : %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        asyncio.run(_tourner(args))
    except KeyboardInterrupt:
        print("Arrete.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
