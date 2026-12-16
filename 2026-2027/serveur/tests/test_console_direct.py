import asyncio
import contextlib
import dataclasses
import json
import logging
import signal
import time
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import uvicorn
from starlette.testclient import TestClient

from hydro_serveur.collecteur import maintenant_ms
from hydro_serveur.config import charger_console
from hydro_serveur.console import acces, base_console, direct as mod_direct
from hydro_serveur.console.__main__ import creer_serveur
from hydro_serveur.console.app import creer_app
from hydro_serveur.console.direct import Direct
from hydro_serveur.local import Canal, Commandes, adresse_reelle, ouvrir_serveur

EXEMPLE = Path(__file__).parent.parent / "serveur.conf.exemple"
ORIGINE = "http://localhost:8081"
LOCAL = "tcp:127.0.0.1:0"


def lancer(coro, delai=10.0):
    async def borne():
        return await asyncio.wait_for(coro, delai)
    return asyncio.run(borne())


async def attendre(condition, delai=3.0):
    fin = asyncio.get_running_loop().time() + delai
    while not condition():
        assert asyncio.get_running_loop().time() < fin, "condition jamais vraie"
        await asyncio.sleep(0.01)


class FauxCollecteur:
    """Un vrai Canal (flux complet) et de vraies Commandes sur des ports locaux."""

    def __init__(self):
        self.canal = Canal()
        self.spectateurs: list[dict] = []
        self.ecrivains = []
        self._srv_canal = None
        self.adresse_complet = LOCAL

    async def _client(self, reader, writer):
        self.ecrivains.append(writer)
        await self.canal.servir(reader, writer)

    async def _spectateur(self, req):
        self.spectateurs.append(req)
        return {}

    async def ouvrir_canal(self):
        self._srv_canal = await ouvrir_serveur(self.adresse_complet, self._client)
        self.adresse_complet = adresse_reelle(self._srv_canal, self.adresse_complet)

    def couper_canal(self):
        """Ferme l'ecoute et coupe les clients : comme un collecteur qui s'arrete."""
        self._srv_canal.close()
        for w in self.ecrivains:
            w.transport.abort()
        self.ecrivains.clear()

    async def __aenter__(self):
        await self.ouvrir_canal()
        self._srv_cmd = await ouvrir_serveur(
            LOCAL, Commandes({"spectateur": self._spectateur}).servir)
        self.adresse_commandes = adresse_reelle(self._srv_cmd, LOCAL)
        return self

    async def __aexit__(self, *_):
        self.couper_canal()
        await self._srv_canal.wait_closed()
        self._srv_cmd.close()
        await self._srv_cmd.wait_closed()


@asynccontextmanager
async def direct_en_marche(faux, **kw):
    direct = Direct(faux.adresse_complet, faux.adresse_commandes, **kw)
    tache = asyncio.create_task(direct.tourner())
    try:
        yield direct
    finally:
        tache.cancel()
        await asyncio.gather(tache, return_exceptions=True)


async def lire(file, delai=3.0) -> dict | None:
    """Prochain evenement d'une file d'abonne (None = flux termine)."""
    ligne = await asyncio.wait_for(file.get(), delai)
    if ligne is None:
        return None
    assert ligne.startswith(b"data: ") and ligne.endswith(b"\n\n")
    return json.loads(ligne[6:])


def test_photo_puis_direct(tmp_path):
    """Via HTTP : photo (dernier evenement par cle) puis direct, en text/event-stream."""
    async def scenario():
        async with FauxCollecteur() as faux:
            faux.canal.publier({"t": "imu", "v": 1})
            faux.canal.publier({"t": "gps", "v": 2})
            async with serveur_http(tmp_path, faux) as (app, url, jeton):
                await attendre(lambda: app.state.direct.collecteur)
                async with httpx.AsyncClient(timeout=3) as c:
                    async with c.stream("GET", url + "/api/direct", headers=_entetes(jeton)) as r:
                        assert r.status_code == 200
                        assert r.headers["content-type"].startswith("text/event-stream")
                        assert r.headers["cache-control"] == "no-store"
                        assert r.headers["x-accel-buffering"] == "no"
                        lignes = r.aiter_lines()
                        assert await _evenement(lignes) == {"t": "imu", "v": 1}
                        assert await _evenement(lignes) == {"t": "gps", "v": 2}
                        await attendre(lambda: faux.canal.abonnes == 1)
                        faux.canal.publier({"t": "imu", "v": 3})
                        assert await _evenement(lignes) == {"t": "imu", "v": 3}
    lancer(scenario())


def test_battement_et_deconnexion(tmp_path, monkeypatch):
    monkeypatch.setattr(mod_direct, "BATTEMENT_S", 0.1)

    async def scenario():
        async with FauxCollecteur() as faux:
            async with serveur_http(tmp_path, faux) as (app, url, jeton):
                async with httpx.AsyncClient(timeout=3) as c:
                    async with c.stream("GET", url + "/api/direct", headers=_entetes(jeton)) as r:
                        await attendre(lambda: app.state.direct.abonnes == 1)
                        lignes = r.aiter_lines()
                        while True:
                            ligne = await asyncio.wait_for(anext(lignes), 3)
                            if ligne == ": battement":
                                break
                # le navigateur est parti : l'abonnement est libere
                await attendre(lambda: app.state.direct.abonnes == 0)
    lancer(scenario())


def test_arret_avec_un_direct_ouvert(tmp_path, caplog):
    """Serveur construit comme en production : l'arret ne reste pas bloque par un flux ouvert."""
    async def scenario():
        async with FauxCollecteur() as faux:
            cfg, cfgc = _config(tmp_path)
            cfg = dataclasses.replace(
                cfg, adresse_complet=faux.adresse_complet, adresse_commandes=faux.adresse_commandes)
            conn = base_console.ouvrir(cfgc.dossier_console / "console.db")
            jeton = acces.ouvrir_session(
                conn, acces.creer_membre(conn, "Test", maintenant_ms()), maintenant_ms())
            conn.close()
            app = creer_app(cfg, cfgc)
            serveur = creer_serveur(app, dataclasses.replace(cfgc, port=0))
            serveur.capture_signals = contextlib.nullcontext  # pas de vrais signaux (ils tueraient pytest)
            tache = asyncio.create_task(serveur.serve())
            await attendre(lambda: serveur.started or tache.done())
            port = serveur.servers[0].sockets[0].getsockname()[1]
            async with httpx.AsyncClient(timeout=10) as c:
                async with c.stream("GET", f"http://127.0.0.1:{port}/api/direct",
                                    headers=_entetes(jeton)) as r:
                    await attendre(lambda: app.state.direct.abonnes == 1)
                    debut = time.monotonic()
                    serveur.handle_exit(signal.SIGTERM, None)
                    await asyncio.wait_for(tache, 5)
                    assert time.monotonic() - debut < 2.5  # bien avant le delai de 3 s
                    assert [l async for l in r.aiter_lines()] in ([], [""])
            assert not serveur.echec   # l'annulation du direct a l'arret n'est pas une panne
    lancer(scenario())
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


def test_panne_du_direct_arrete_la_console(tmp_path, monkeypatch, caplog):
    """Une erreur imprevue dans la tache du direct : trace au journal et arret du serveur
    (systemd le relance), au lieu d'un direct mort dans un processus vivant."""
    async def panne(self):
        await asyncio.sleep(0.2)
        raise RuntimeError("panne imprevue")
    monkeypatch.setattr(Direct, "tourner", panne)

    async def scenario():
        cfg, cfgc = _config(tmp_path)
        serveur = creer_serveur(creer_app(cfg, cfgc), dataclasses.replace(cfgc, port=0))
        serveur.capture_signals = contextlib.nullcontext
        await asyncio.wait_for(serveur.serve(), 5)
        assert serveur.echec
    lancer(scenario())
    [erreur] = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert erreur.exc_info and "panne imprevue" in str(erreur.exc_info[1])


def test_spectateur_tant_qu_abonne(monkeypatch):
    monkeypatch.setattr(mod_direct, "PERIODE_SPECTATEUR_S", 0.05)

    async def scenario():
        async with FauxCollecteur() as faux:
            async with direct_en_marche(faux) as direct:
                await asyncio.sleep(0.3)
                assert faux.spectateurs == []  # personne ne suit le direct
                file = direct.abonner()
                await attendre(lambda: len(faux.spectateurs) >= 2)
                assert faux.spectateurs[0] == {"cmd": "spectateur", "id": "console"}
                direct.desabonner(file)
                await asyncio.sleep(0.2)  # une commande deja partie peut arriver
                n = len(faux.spectateurs)
                await asyncio.sleep(0.4)
                assert len(faux.spectateurs) == n
    lancer(scenario())


def test_spectateur_collecteur_arrete_sans_erreur(monkeypatch, caplog):
    monkeypatch.setattr(mod_direct, "PERIODE_SPECTATEUR_S", 0.05)

    async def scenario():
        direct = Direct("tcp:127.0.0.1:1", "tcp:127.0.0.1:1")
        tache = asyncio.create_task(direct.tourner())
        file = direct.abonner()
        assert await lire(file) == {"t": "console", "collecteur": False}
        await asyncio.sleep(0.3)  # plusieurs tours de commande ratee
        assert not tache.done()
        tache.cancel()
        await asyncio.gather(tache, return_exceptions=True)
    lancer(scenario())
    assert caplog.records == []


def test_reprise_apres_collecteur(monkeypatch):
    monkeypatch.setattr(mod_direct, "ATTENTE_MIN_S", 0.05)

    async def scenario():
        async with FauxCollecteur() as faux:
            faux.canal.publier({"t": "imu", "v": 1})
            async with direct_en_marche(faux) as direct:
                await attendre(lambda: direct.collecteur)
                file = direct.abonner()
                assert await lire(file) == {"t": "imu", "v": 1}
                faux.couper_canal()
                assert await lire(file) == {"t": "console", "collecteur": False}
                assert direct.photo == {"imu": {"t": "imu", "v": 1}}  # gardee jusqu'au retour
                faux.canal.oublier()  # un collecteur redemarre sans memoire
                await faux.ouvrir_canal()
                faux.canal.publier({"t": "gps", "v": 2})
                assert await lire(file) == {"t": "console", "collecteur": True}
                assert await lire(file) == {"t": "gps", "v": 2}
                faux.canal.publier({"t": "gps", "v": 3})
                assert await lire(file) == {"t": "gps", "v": 3}
                assert direct.photo == {"gps": {"t": "gps", "v": 3}}  # photo reprise du collecteur
    lancer(scenario())


def test_nouvel_abonne_voit_le_canal_coupe():
    async def scenario():
        direct = Direct("tcp:127.0.0.1:1", "tcp:127.0.0.1:1")
        file = direct.abonner()
        assert await lire(file) == {"t": "console", "collecteur": False}
    lancer(scenario())


def test_lent_coupe():
    async def scenario():
        async with FauxCollecteur() as faux:
            async with direct_en_marche(faux, taille_file=5) as direct:
                await attendre(lambda: direct.collecteur)
                lent = direct.abonner()   # ne lit jamais
                rapide = direct.abonner()
                recus = []

                async def lecteur():
                    while len(recus) < 20:
                        recus.append(await lire(rapide))
                tache = asyncio.create_task(lecteur())
                for i in range(20):
                    faux.canal.publier({"t": "imu", "v": i})
                    await asyncio.sleep(0.01)
                await asyncio.wait_for(tache, 3)
                assert [e["v"] for e in recus] == list(range(20))
                assert direct.abonnes == 1  # le lent est coupe
                while await lire(lent) is not None:  # son flux se termine
                    pass
    lancer(scenario())


def test_direct_sans_session(tmp_path):
    cfg, cfgc = _config(tmp_path)
    with TestClient(creer_app(cfg, cfgc, demarrer_direct=False), base_url="http://localhost") as c:
        assert c.get("/api/direct").status_code == 401
        assert c.get("/api/direct", headers={"Authorization": "Bearer faux"}).status_code == 401


def test_memoire_stable():
    async def scenario():
        async with FauxCollecteur() as faux:
            async with direct_en_marche(faux) as direct:
                await attendre(lambda: direct.collecteur)
                file = direct.abonner()
                recus = 0

                async def lecteur():
                    nonlocal recus
                    while recus < 5000:
                        await lire(file)
                        recus += 1
                tache = asyncio.create_task(lecteur())
                for i in range(5000):
                    faux.canal.publier({"t": ("imu", "gps", "bms")[i % 3], "id": i % 2, "v": i})
                    if i % 20 == 19:
                        # au rythme de la lecture : sur un PC charge, une file pleine
                        # couperait le flux, ce que d'autres tests verifient
                        await attendre(lambda: tache.done() or recus > i - 200)
                await asyncio.wait_for(tache, 12)
                assert len(direct.photo) <= 4  # imu, gps, bms0, bms1
                assert file.qsize() == 0
    lancer(scenario(), 15)


# --- I1 : un flux ouvert revoit sa session --------------------------------------------

class Horloge:
    def __init__(self):
        self.t = maintenant_ms()

    def __call__(self) -> int:
        return self.t


def _vu_ms(app, jeton):
    return app.state.console_db.execute(
        "SELECT vu_ms FROM sessions WHERE jeton_hache = ?", (acces._hacher(jeton),)).fetchone()


async def _fin_du_flux(lignes, delai=3.0):
    """Lit le flux jusqu'a sa fin (le serveur l'a termine)."""
    async def tout():
        async for _ in lignes:
            pass
    await asyncio.wait_for(tout(), delai)


def test_flux_termine_quand_la_session_expire(tmp_path, monkeypatch):
    """Le flux revoit la session a chaque battement, meme quand les evenements ne cessent
    pas : une session perimee (ici par inactivite) le termine."""
    monkeypatch.setattr(mod_direct, "BATTEMENT_S", 0.1)
    horloge = Horloge()

    async def scenario():
        async with FauxCollecteur() as faux:
            async with serveur_http(tmp_path, faux, horloge) as (app, url, jeton):
                await attendre(lambda: app.state.direct.collecteur)
                async with httpx.AsyncClient(timeout=3) as c:
                    async with c.stream("GET", url + "/api/direct", headers=_entetes(jeton)) as r:
                        assert r.status_code == 200
                        await attendre(lambda: app.state.direct.abonnes == 1)
                        lignes = r.aiter_lines()

                        async def publier():
                            for i in range(10_000):
                                faux.canal.publier({"t": "imu", "v": i})
                                await asyncio.sleep(0.01)
                        flot = asyncio.create_task(publier())
                        try:
                            assert (await _evenement(lignes))["t"] == "imu"
                            await asyncio.sleep(0.3)               # plusieurs battements : rien
                            assert app.state.direct.abonnes == 1
                            horloge.t += acces.INACTIVITE_MS
                            await _fin_du_flux(lignes)
                        finally:
                            flot.cancel()
                            await asyncio.gather(flot, return_exceptions=True)
                await attendre(lambda: app.state.direct.abonnes == 0)
                async with httpx.AsyncClient(timeout=3) as c:
                    r = await c.get(url + "/api/direct", headers=_entetes(jeton))
                    assert r.status_code == 401
    lancer(scenario())


def test_flux_n_est_pas_une_activite(tmp_path, monkeypatch):
    """R20 : ni l'ouverture du flux ni ses battements ne prolongent la session."""
    monkeypatch.setattr(mod_direct, "BATTEMENT_S", 0.05)
    horloge = Horloge()

    async def scenario():
        async with FauxCollecteur() as faux:
            async with serveur_http(tmp_path, faux, horloge) as (app, url, jeton):
                vu = _vu_ms(app, jeton)[0]
                horloge.t += 10 * 60_000                       # 10 min plus tard
                async with httpx.AsyncClient(timeout=3) as c:
                    async with c.stream("GET", url + "/api/direct", headers=_entetes(jeton)) as r:
                        assert r.status_code == 200
                        await attendre(lambda: app.state.direct.abonnes == 1)
                        for _ in range(3):
                            horloge.t += 10 * 60_000
                            await asyncio.sleep(0.2)           # des battements
                        assert _vu_ms(app, jeton)[0] == vu
                        assert app.state.direct.abonnes == 1   # 40 min : encore valable
                    # une requete ordinaire, elle, est une activite
                    assert (await c.get(url + "/api/champs", headers=_entetes(jeton))).status_code == 200
                    assert _vu_ms(app, jeton)[0] == horloge.t
    lancer(scenario())


def test_retrait_coupe_les_flux_du_membre(tmp_path):
    """Retirer un membre termine tout de suite ses flux (sans attendre un battement) ;
    ceux des autres continuent."""
    async def scenario():
        async with FauxCollecteur() as faux:
            async with serveur_http(tmp_path, faux) as (app, url, jeton):
                conn = app.state.console_db
                admin = acces.ouvrir_session(conn, acces.creer_membre(conn, "Admin", maintenant_ms()),
                                             maintenant_ms())
                async with httpx.AsyncClient(timeout=3) as c:
                    async with c.stream("GET", url + "/api/direct", headers=_entetes(jeton)) as r1, \
                            c.stream("GET", url + "/api/direct", headers=_entetes(admin)) as r2:
                        await attendre(lambda: app.state.direct.abonnes == 2)
                        membre_id = conn.execute(
                            "SELECT id FROM membres WHERE nom = 'Test'").fetchone()[0]
                        r = await c.post(url + "/api/membres/retirer", json={"id": membre_id},
                                         headers={**_entetes(admin), "Origin": ORIGINE})
                        assert r.status_code == 200
                        await _fin_du_flux(r1.aiter_lines(), 1.0)   # bien avant les 15 s
                        assert app.state.direct.abonnes == 1
                        faux.canal.publier({"t": "imu", "v": 1})
                        assert await _evenement(r2.aiter_lines()) == {"t": "imu", "v": 1}
    lancer(scenario())


# --- aides pour les essais par HTTP (serveur uvicorn reel) ---

def _config(tmp_path):
    texte = EXEMPLE.read_text(encoding="utf-8").split("\n[console]")[0].replace(
        "/var/lib/hydro-serveur", tmp_path.as_posix())
    p = tmp_path / "s.conf"
    p.write_text(texte + f"\n[console]\norigine = {ORIGINE}\n", encoding="utf-8")
    return charger_console(p)


def _entetes(jeton):
    return {"Authorization": f"Bearer {jeton}", "Host": "localhost"}


async def _evenement(lignes) -> dict:
    """Prochain evenement d'un flux SSE (ignore les lignes vides et les commentaires)."""
    while True:
        ligne = await asyncio.wait_for(anext(lignes), 3)
        if ligne.startswith("data: "):
            return json.loads(ligne[6:])


@asynccontextmanager
async def serveur_http(tmp_path, faux, maintenant=maintenant_ms):
    cfg, cfgc = _config(tmp_path)
    cfg = dataclasses.replace(
        cfg, adresse_complet=faux.adresse_complet, adresse_commandes=faux.adresse_commandes)
    conn = base_console.ouvrir(cfgc.dossier_console / "console.db")
    jeton = acces.ouvrir_session(conn, acces.creer_membre(conn, "Test", maintenant()),
                                 maintenant())
    conn.close()
    app = creer_app(cfg, cfgc, maintenant=maintenant)
    serveur = uvicorn.Server(uvicorn.Config(
        app, host="127.0.0.1", port=0, lifespan="on", log_level="warning",
        timeout_graceful_shutdown=2))
    tache = asyncio.create_task(serveur.serve())
    try:
        await attendre(lambda: serveur.started or tache.done())
        assert serveur.started
        port = serveur.servers[0].sockets[0].getsockname()[1]
        yield app, f"http://127.0.0.1:{port}", jeton
    finally:
        serveur.should_exit = True
        await asyncio.wait_for(tache, 5)
