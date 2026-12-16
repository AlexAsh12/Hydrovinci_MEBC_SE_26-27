"""Tests du lien avec le bateau : vrai client httpx contre le bateau simule."""
import asyncio
import logging
import time

from hydro_serveur import flux
from hydro_serveur.flux import (AnalyseurSSE, Lien, Photo, delai_reconnexion, faut_il_rester)
from hydro_serveur.simulateur import Simulateur

DELAI = 5.0


def executer(scenario):
    """Lance un scenario avec une limite de temps, meme en cas d'echec."""
    async def borne():
        await asyncio.wait_for(scenario(), DELAI)
    asyncio.run(borne())


async def attendre(condition, delai):
    """Attend que condition() soit vraie, au plus delai secondes ; rend sa derniere valeur."""
    fin = time.monotonic() + delai
    while not condition() and time.monotonic() < fin:
        await asyncio.sleep(0.02)
    return condition()


class Enregistreur:
    def __init__(self):
        self.evenements: list[tuple[dict, bool]] = []
        self.etats: list[bool] = []

    def sur_evenement(self, ev, photo):
        self.evenements.append((dict(ev), photo))

    def sur_etat(self, etat):
        self.etats.append(etat.connecte)


def creer_lien(url, rec, decision, **options):
    return Lien(url, rec.sur_evenement, rec.sur_etat, decision, lambda: int(time.time() * 1000), **options)


async def arreter(lien_tache, sim):
    lien_tache.cancel()
    await asyncio.gather(lien_tache, return_exceptions=True)
    await sim.arreter()


async def emettre_hb(sim):
    while True:
        await sim.emettre({"t": "hb"})
        await asyncio.sleep(0.1)


def test_analyseur():
    a = AnalyseurSSE()
    assert [a.ligne(l) for l in ["retry: 1000", "", ": rien", 'data: {"t":"hb"}', ""]] == [None, None, None, None, '{"t":"hb"}']
    assert [a.ligne(l) for l in ["data:a", "data: b", ""]] == [None, None, "a\nb"]


def test_photo():
    p = Photo()
    assert p.est_photo({"t": "imu"}, 0) and p.est_photo({"t": "gps"}, 10)
    assert not p.est_photo({"t": "imu"}, 20)
    assert not p.est_photo({"t": "sim"}, 30)
    q = Photo()
    q.est_photo({"t": "imu"}, 0)
    assert not q.est_photo({"t": "gps"}, 1500)


def test_faut_il_rester():
    assert faut_il_rester("wifi", False, 0) and faut_il_rester("filaire", False, 0)
    assert not faut_il_rester("4g", False, 0) and not faut_il_rester(None, False, 0)
    assert faut_il_rester("4g", True, 0) and faut_il_rester("4g", False, 1)


def test_delai_reconnexion():
    assert [delai_reconnexion(i) for i in range(8)] == [0, 1, 2, 4, 8, 16, 30, 30]


def test_lien_wifi_reste():
    async def scenario():
        sim = Simulateur([], reseau="wifi")
        port = await sim.demarrer(lecture=False)
        await sim.emettre({"t": "imu", "ax": 1})
        rec = Enregistreur()
        lien = creer_lien(f"http://127.0.0.1:{port}/flux", rec, lambda r: faut_il_rester(r, False, 0))
        tache = asyncio.create_task(lien.tourner())
        try:
            assert await attendre(lambda: len(rec.evenements) >= 2, 2.0)
            await asyncio.sleep(0.5)
            avant = {ev["t"]: photo for ev, photo in rec.evenements}
            assert avant["imu"] is True and avant["reseau"] is True
            assert lien.etat.connecte is True and lien.etat.reseau == "wifi"
            assert lien.etat.dernier_ms is None        # la photo ne date pas l'etat
            await sim.emettre({"t": "imu", "ax": 2})
            assert await attendre(lambda: len(rec.evenements) >= 3, 2.0)
            ev, photo = rec.evenements[-1]
            assert ev["t"] == "imu" and ev["ax"] == 2 and photo is False
            assert isinstance(ev["ts"], int) and lien.etat.dernier_ms == ev["ts"]
            assert lien.etat.connecte is True and sim.connexions == 1
            assert rec.etats == [True]
        finally:
            await arreter(tache, sim)
    executer(scenario)


def test_lien_4g_sonde():
    async def scenario():
        sim = Simulateur([], reseau="4g")
        port = await sim.demarrer(lecture=False)
        rec = Enregistreur()
        lien = creer_lien(f"http://127.0.0.1:{port}/flux", rec, lambda r: faut_il_rester(r, False, 0),
                          sondage_s=0.3)
        hb = asyncio.create_task(emettre_hb(sim))
        tache = asyncio.create_task(lien.tourner())
        try:
            await asyncio.sleep(1.2)
            assert sim.connexions >= 2
            assert False in rec.etats and True in rec.etats
            assert lien.etat.reseau == "4g"
        finally:
            hb.cancel()
            await asyncio.gather(hb, return_exceptions=True)
            await arreter(tache, sim)
    executer(scenario)


def test_reveil():
    async def scenario():
        sim = Simulateur([], reseau="4g")
        port = await sim.demarrer(lecture=False)
        rec = Enregistreur()
        lien = creer_lien(f"http://127.0.0.1:{port}/flux", rec, lambda r: faut_il_rester(r, False, 0),
                          sondage_s=60)
        hb = asyncio.create_task(emettre_hb(sim))
        tache = asyncio.create_task(lien.tourner())
        try:
            assert await attendre(lambda: False in rec.etats, 2.0)
            assert sim.connexions == 1
            await asyncio.sleep(0.2)
            assert sim.connexions == 1                  # en sondage : pas de reconnexion
            lien.reveil.set()
            assert await attendre(lambda: sim.connexions >= 2, 1.0)
        finally:
            hb.cancel()
            await asyncio.gather(hb, return_exceptions=True)
            await arreter(tache, sim)
    executer(scenario)


def test_silence():   # point a surveiller 4
    async def scenario():
        sim = Simulateur([])
        port = await sim.demarrer(lecture=False)
        rec = Enregistreur()
        lien = creer_lien(f"http://127.0.0.1:{port}/flux", rec, lambda r: True, silence_s=0.3)
        tache = asyncio.create_task(lien.tourner())
        try:
            assert await attendre(lambda: rec.etats[:2] == [True, False] and sim.connexions >= 2, 2.5)
        finally:
            await arreter(tache, sim)
    executer(scenario)


def test_echec_de_connexion_puis_reprise():
    async def scenario():
        sim = Simulateur([])
        port = await sim.demarrer(lecture=False)
        await sim.arreter()                             # plus personne n'ecoute sur ce port
        rec = Enregistreur()
        lien = creer_lien(f"http://127.0.0.1:{port}/flux", rec, lambda r: True)
        tache = asyncio.create_task(lien.tourner())
        try:
            await asyncio.sleep(0.3)
            assert rec.etats == [] and lien.etat.connecte is False   # pas de notification sans changement
            await sim.demarrer(port=port, lecture=False)
            assert await attendre(lambda: rec.etats == [True], 3.0)
        finally:
            await arreter(tache, sim)
    executer(scenario)


def test_exception_du_rappel_ne_tue_pas_la_boucle():
    async def scenario():
        sim = Simulateur([])
        port = await sim.demarrer(lecture=False)
        recus = []

        def sur_evenement(ev, photo):
            recus.append(ev["t"])
            if ev["t"] == "mauvais":
                raise RuntimeError("evenement qui plante")

        lien = Lien(f"http://127.0.0.1:{port}/flux", sur_evenement, lambda e: None, lambda r: True,
                    lambda: 0)
        tache = asyncio.create_task(lien.tourner())
        try:
            assert await attendre(lambda: sim.connexions == 1, 2.0)
            await sim.emettre({"t": "mauvais"})
            await sim.emettre({"t": "bon"})
            assert await attendre(lambda: recus[-2:] == ["mauvais", "bon"], 2.0)
        finally:
            await arreter(tache, sim)
    executer(scenario)


def journal_du_lien(caplog) -> list[tuple[str, str]]:
    return [(r.levelname, r.getMessage()) for r in caplog.records if r.name == "hydro_serveur.flux"]


def test_journal_une_ligne_par_serie_d_echecs(caplog, monkeypatch):
    monkeypatch.setattr(flux, "delai_reconnexion", lambda echecs: 0.02)
    caplog.set_level(logging.DEBUG, logger="hydro_serveur.flux")

    async def scenario():
        sim = Simulateur([])
        port = await sim.demarrer(lecture=False)
        rec = Enregistreur()
        # le bateau repond 404 (serveur a moitie demarre) : une serie d'echecs
        lien = creer_lien(f"http://127.0.0.1:{port}/rien", rec, lambda r: True)
        tache = asyncio.create_task(lien.tourner())
        try:
            assert await attendre(lambda: len(journal_du_lien(caplog)) >= 4, 2.0)
            assert sim.connexions == 0
            lien._url = f"http://127.0.0.1:{port}/flux"   # puis il sert le flux
            assert await attendre(lambda: rec.etats == [True], 2.0)
        finally:
            await arreter(tache, sim)
    executer(scenario)
    lignes = journal_du_lien(caplog)
    avertissements = [m for niveau, m in lignes if niveau == "WARNING"]
    assert len(avertissements) == 1 and "404" in avertissements[0]
    infos = [m for niveau, m in lignes if niveau == "INFO"]
    assert len(infos) == 1 and "retabli" in infos[0]
    assert len([m for niveau, m in lignes if niveau == "DEBUG"]) >= 3


def test_hote_du_bateau_envoye():
    """Le bateau est derriere `tailscale serve`, qui repond 404 si l'en-tete Host n'est pas
    son nom : le lien vise l'adresse IP mais annonce ce nom."""
    async def scenario():
        sim = Simulateur([], nom="hydro-mebc.exemple.ts.net")
        port = await sim.demarrer(lecture=False)
        url = f"http://127.0.0.1:{port}/flux"
        sans = asyncio.create_task(creer_lien(url, Enregistreur(), lambda r: True).tourner())
        rec = Enregistreur()
        avec = asyncio.create_task(
            creer_lien(url, rec, lambda r: True, hote="hydro-mebc.exemple.ts.net").tourner())
        try:
            assert await attendre(lambda: sim.connexions == 1 and sim.refus >= 1, 2.0)
            await asyncio.sleep(0.3)
            assert sim.connexions == 1        # le lien sans nom n'atteint jamais /flux
        finally:
            sans.cancel()
            await asyncio.gather(sans, return_exceptions=True)
            await arreter(avec, sim)
    executer(scenario)
