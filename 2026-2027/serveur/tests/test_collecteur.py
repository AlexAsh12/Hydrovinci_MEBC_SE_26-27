"""Tests du collecteur : vrai collecteur, vrai bateau simule, sockets locaux en tcp."""
import asyncio
import contextlib
import json
import sqlite3
import time

import pytest
from outils import boite_synthetique, ecrire_boite

from hydro_serveur import base, collecteur, commande, evenements, importation, public, sorties
from hydro_serveur.collecteur import Collecteur
from hydro_serveur.commande import envoyer
from hydro_serveur.config import Config
from hydro_serveur.local import connecter
from hydro_serveur.simulateur import Simulateur

LOCAL = "tcp:127.0.0.1:0"
DELAI = 8.0
NOM_BOITE = "boite_000001_20261212-195919.jsonl"
CHAMPS_ENERGIE = {"soc", "tension", "courant", "restant", "cellules", "mv", "ma", "mw"}
GPS = {"t": "gps", "fix": 1, "lat": 45.81, "lon": 9.08, "vit": 2.5, "cap": 90.0, "alt": 200.0,
       "heure": "12:00:00", "soc": 80, "tension": 52000}
BMS = {"t": "bms", "id": 1, "ok": 1, "tension": 52000, "courant": -1000, "soc": 80,
       "restant": 50, "cellules": [3300, 3301], "temps": [250, 262]}


def creer_config(tmp_path, port) -> Config:
    return Config(url_flux=f"http://127.0.0.1:{port}/flux", dossier_donnees=tmp_path / "donnees",
                  adresse_complet=LOCAL, groupe_complet=None, adresse_public=LOCAL,
                  groupe_public=None, adresse_commandes=LOCAL, groupe_commandes=None,
                  sondes_batteries=frozenset(), prefixe_batteries="Batterie",
                  fuseau="Europe/Paris")


def lire_base(chemin, sql, params=()):
    """Lit une base par une connexion a part, toujours refermee."""
    with contextlib.closing(sqlite3.connect(chemin)) as conn:
        return conn.execute(sql, params).fetchall()


async def attendre(condition, delai=2.0):
    """Attend que la coroutine condition() rende vrai, au plus delai secondes."""
    fin = time.monotonic() + delai
    while not await condition():
        assert time.monotonic() < fin, "condition jamais vraie"
        await asyncio.sleep(0.02)


async def lire_jusqua(reader, condition, delai=2.0) -> list[dict]:
    """Lit des lignes jusqu'a la premiere qui verifie condition ; rend toutes les lignes lues."""
    lus = []
    fin = time.monotonic() + delai
    while True:
        reste = fin - time.monotonic()
        if reste <= 0:
            raise TimeoutError(f"ligne attendue jamais recue ; lu : {lus}")
        ligne = await asyncio.wait_for(reader.readline(), reste)
        assert ligne, f"connexion fermee ; lu : {lus}"
        lus.append(json.loads(ligne))
        if condition(lus[-1]):
            return lus


class Banc:
    """Un collecteur branche sur un bateau simule, ses donnees dans tmp_path."""

    def __init__(self, config, col, sim):
        self.config, self.col, self.sim = config, col, sim
        self._writers = []

    async def connexion(self, nom, col=None):
        r, w = await connecter((col or self.col).adresses[nom])
        self._writers.append(w)
        return r, w

    async def client(self, nom, col=None):
        return (await self.connexion(nom, col))[0]

    async def fermer_clients(self):
        for w in self._writers:
            w.close()
            with contextlib.suppress(OSError):
                await w.wait_closed()
        self._writers.clear()

    async def cmd(self, cmd, col=None, **params):
        return await envoyer((col or self.col).adresses["commandes"], {"cmd": cmd, **params})

    async def connecte(self) -> bool:
        return (await self.cmd("etat"))["liaison"]["connecte"]

    async def brancher(self):
        """Attend la connexion au bateau puis finit la photo : la suite est du direct (R5)."""
        await attendre(self.connecte)
        await self.sim.emettre({"t": "hb"})
        await self.sim.emettre({"t": "hb"})

    def complet(self, sql, params=()):
        return lire_base(self.config.base_complete, sql, params)

    def public(self, sql, params=()):
        return lire_base(self.config.base_publique, sql, params)


def executer(tmp_path, scenario, reseau="wifi", **options):
    async def tout():
        sim = Simulateur([], reseau=reseau)
        port = await sim.demarrer(lecture=False)
        config = creer_config(tmp_path, port)
        banc = Banc(config, Collecteur(config, **options), sim)
        try:
            await banc.col.demarrer()
            await scenario(banc)
        finally:
            await banc.fermer_clients()
            await banc.col.arreter()
            await sim.arreter()

    async def borne():
        await asyncio.wait_for(tout(), DELAI)
    asyncio.run(borne())


def test_direct_stocke_et_rediffuse(tmp_path):
    async def scenario(banc):
        r = await banc.client("complet")
        await banc.brancher()
        await banc.sim.emettre({"t": "imu", "roulis": 12, "tangage": -3, "cap": 9000})
        lus = await lire_jusqua(r, lambda ev: ev["t"] == "imu")
        assert lus[-1]["roulis"] == 12 and isinstance(lus[-1]["ts"], int)
        await banc.col.vider()
        assert banc.complet("SELECT source, roulis FROM imu") == [("direct", 12)]
        # la liaison est ecrite par le serveur ; la photo (reseau) n'est pas une mesure
        sources = banc.complet("SELECT source, json FROM evenements WHERE t = 'liaison'")
        assert [s for s, _ in sources] == ["serveur"]
        assert json.loads(sources[0][1])["connecte"] is True
        assert banc.complet("SELECT COUNT(*) FROM evenements WHERE t = 'reseau'") == [(0,)]
    executer(tmp_path, scenario)


def test_public_muet_quand_eteint(tmp_path):
    async def scenario(banc):
        r = await banc.client("public")
        await banc.brancher()
        for _ in range(3):
            await banc.sim.emettre(GPS)
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(r.readline(), 0.5)
        await banc.col.vider()
        assert banc.complet("SELECT COUNT(*) FROM gps") == [(3,)]
        assert banc.public("SELECT COUNT(*) FROM gps") == [(0,)]
    executer(tmp_path, scenario)


def test_direct_public(tmp_path):
    async def scenario(banc):
        r = await banc.client("public")
        await banc.brancher()
        rep = await banc.cmd("direct_public", allume=True)
        assert rep == {"ok": True, "direct_public": True, "sortie": None}
        lus = await lire_jusqua(r, lambda ev: True)
        assert lus[0]["t"] == "direct" and lus[0]["allume"] is True
        await banc.sim.emettre(BMS)
        await banc.sim.emettre(GPS)
        lus = await lire_jusqua(r, lambda ev: ev["t"] == "gps")
        assert set(lus[-1]) == {"t", "ts", "lat", "lon", "vit", "cap"}
        assert lus[-1]["lat"] == 45.81
        batteries = [ev for ev in lus if ev["t"] == "batteries"]
        assert batteries and batteries[0]["max"] == 26.2
        assert all(not CHAMPS_ENERGIE & set(ev) and ev["t"] not in ("bms", "power") for ev in lus)
        await banc.col.vider()
        assert banc.public("SELECT lat, lon FROM gps") == [(45.81, 9.08)]
        assert banc.complet("SELECT valeur FROM reglages WHERE cle = 'direct_public'") == [("1",)]

        rep = await banc.cmd("direct_public", allume=False)
        assert rep["ok"] is True and rep["direct_public"] is False
        assert isinstance(rep["sortie"], int)
        lus = await lire_jusqua(r, lambda ev: ev["t"] == "direct")
        assert lus[-1]["allume"] is False
        sorties = (await banc.cmd("sorties"))["sorties"]
        assert len(sorties) == 1 and sorties[0]["id"] == rep["sortie"]
        assert sorties[0]["publiee"] == 1 and sorties[0]["nom"].startswith("Direct du ")
        # la sortie publiee garde ce qui a ete montre
        assert banc.public("SELECT lat, lon FROM gps") == [(45.81, 9.08)]
        assert banc.public("SELECT id FROM sorties") == [(rep["sortie"],)]
        assert banc.complet("SELECT valeur FROM reglages WHERE cle = 'direct_public'") == [("0",)]
        # eteindre ce qui est eteint ne change rien (R15)
        assert await banc.cmd("direct_public", allume=False) == {
            "ok": True, "direct_public": False, "sortie": None}
        assert len((await banc.cmd("sorties"))["sorties"]) == 1
        # rallume : aucune temperature du Direct precedent ne ressort
        assert (await banc.cmd("direct_public", allume=True))["direct_public"] is True
        await banc.sim.emettre({"t": "temp", "sondes": []})
        await banc.sim.emettre(GPS)
        lus = await lire_jusqua(r, lambda ev: ev["t"] == "gps")
        assert [ev["t"] for ev in lus] == ["direct", "gps"]
    executer(tmp_path, scenario)


def test_direct_public_garde_au_redemarrage(tmp_path):
    async def scenario(banc):
        assert (await banc.cmd("direct_public", allume=True))["direct_public"] is True
        await banc.col.arreter()
        col2 = Collecteur(banc.config)
        try:
            await col2.demarrer()
            r = await banc.client("public", col2)
            lus = await lire_jusqua(r, lambda ev: True)
            assert lus[0]["t"] == "direct" and lus[0]["allume"] is True
            assert (await banc.cmd("etat", col2))["direct_public"] is True
            rep = await banc.cmd("direct_public", col2, allume=False)
            assert rep == {"ok": True, "direct_public": False, "sortie": None}   # aucun point GPS
        finally:
            await banc.fermer_clients()
            await col2.arreter()
        assert banc.complet("SELECT valeur FROM reglages WHERE cle = 'direct_public'") == [("0",)]
        directs = banc.complet(
            "SELECT source, json FROM evenements WHERE t = 'direct' ORDER BY rowid")
        assert [(s, json.loads(j)["allume"]) for s, j in directs] == [("serveur", True),
                                                                      ("serveur", False)]
    executer(tmp_path, scenario)


def test_eteindre_meme_si_la_sortie_echoue(tmp_path, caplog, monkeypatch):   # R24
    def creer_direct(*args):
        raise RuntimeError("sortie impossible")

    monkeypatch.setattr(sorties, "creer_direct", creer_direct)

    async def scenario(banc):
        r = await banc.client("public")
        await banc.brancher()
        assert (await banc.cmd("direct_public", allume=True))["direct_public"] is True
        await banc.sim.emettre(GPS)
        await lire_jusqua(r, lambda ev: ev["t"] == "gps")
        rep = await banc.cmd("direct_public", allume=False)
        assert rep == {"ok": True, "direct_public": False, "sortie": None}
        lus = await lire_jusqua(r, lambda ev: ev["t"] == "direct")
        assert lus[-1]["allume"] is False
        # plus rien de public ensuite, ni en direct ni dans public.db
        await banc.sim.emettre(GPS)
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(r.readline(), 0.5)
        r2 = await banc.client("public")
        assert await lire_jusqua(r2, lambda ev: True) == [lus[-1]]   # photo : l'annonce seule
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(r2.readline(), 0.3)
        await banc.col.vider()
        assert banc.public("SELECT COUNT(*) FROM gps") == [(0,)]
        assert banc.complet("SELECT COUNT(*) FROM gps") == [(2,)]
        assert banc.complet("SELECT valeur FROM reglages WHERE cle = 'direct_public'") == [("0",)]
        # au redemarrage, le Direct reste eteint
        await banc.col.arreter()
        col2 = Collecteur(banc.config)
        try:
            await col2.demarrer()
            assert (await banc.cmd("etat", col2))["direct_public"] is False
        finally:
            await banc.fermer_clients()
            await col2.arreter()
    executer(tmp_path, scenario)
    assert "sortie impossible" in caplog.text


def test_eteindre_meme_si_le_reglage_echoue(tmp_path, caplog, monkeypatch):   # R24
    vrai = base.regler

    def regler(conn, cle, valeur):
        if (cle, valeur) == ("direct_public", "0"):
            raise sqlite3.OperationalError("disk I/O error")
        vrai(conn, cle, valeur)

    monkeypatch.setattr(base, "regler", regler)

    async def scenario(banc):
        r = await banc.client("public")
        await banc.brancher()
        await banc.cmd("direct_public", allume=True)
        rep = await banc.cmd("direct_public", allume=False)
        assert rep == {"ok": True, "direct_public": False, "sortie": None}
        lus = await lire_jusqua(r, lambda ev: ev["t"] == "direct" and ev["allume"] is False)
        await banc.sim.emettre(GPS)
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(r.readline(), 0.5)
        assert lus[-1]["allume"] is False
        assert (await banc.cmd("etat"))["direct_public"] is False
    executer(tmp_path, scenario)
    critiques = [r for r in caplog.records if r.levelname == "CRITICAL"]
    assert len(critiques) == 1 and "arret non enregistre" in critiques[0].getMessage()
    assert "disk I/O error" in caplog.text


def test_commandes_mal_formees(tmp_path):   # point a surveiller 5
    async def scenario(banc):
        adresse = banc.col.adresses["commandes"]
        for requete in ({"cmd": "direct_public", "allume": "oui"}, {"cmd": "direct_public"},
                        {"cmd": "direct_public", "allume": 1}, {"cmd": "dater"},
                        {"cmd": "dater", "fichier": True, "debut_ms": 1},
                        {"cmd": "dater", "fichier": 1, "debut_ms": "1"},
                        {"cmd": "dater", "fichier": 999, "debut_ms": 1},
                        {"cmd": "sortie_publier", "id": 999, "publiee": True},
                        {"cmd": "sortie_publier", "id": True, "publiee": True},
                        {"cmd": "sortie_publier", "id": 1, "publiee": 1},
                        {"cmd": "sortie_modifier", "id": 999, "nom": "x"},
                        {"cmd": "sortie_modifier", "id": 1.5},
                        {"cmd": "spectateur"}, {"cmd": "spectateur", "id": ""},
                        {"cmd": "spectateur", "id": 7}, {"cmd": "zut"}, {"pas": "de cmd"}):
            rep = await envoyer(adresse, requete)
            assert rep["ok"] is False, requete
            assert isinstance(rep["erreur"], str) and rep["erreur"]
        rep = await envoyer(adresse, {"cmd": "direct_public", "allume": "oui"})
        assert rep["erreur"] == "allume : booleen attendu"
        rep = await envoyer(adresse, {"cmd": "dater", "fichier": True, "debut_ms": 1})
        assert rep["erreur"] == "fichier : entier attendu"
        # JSON casse sur une connexion brute : reponse d'erreur, la connexion reste utilisable
        r, w = await banc.connexion("commandes")
        w.write(b"{pas du json\n")
        assert json.loads(await r.readline()) == {"ok": False, "erreur": "json invalide"}
        w.write(b'{"cmd":"etat"}\n')
        assert json.loads(await r.readline())["ok"] is True
        etat = await envoyer(adresse, {"cmd": "etat"})
        assert etat["ok"] is True and etat["direct_public"] is False and etat["spectateurs"] == 0
        assert set(etat["liaison"]) == {"connecte", "reseau", "dernier_ms"}
    executer(tmp_path, scenario)


def test_import_dossier(tmp_path):
    async def scenario(banc):
        dossier = banc.config.dossier_import
        ecrire_boite(dossier, NOM_BOITE, boite_synthetique())
        (dossier / "photo.jpg").write_bytes(b"\xff\xd8\xff")
        rep = await banc.cmd("importer")
        par_nom = {r["nom"]: r for r in rep["resultats"]}
        assert set(par_nom) == {NOM_BOITE, "photo.jpg"}
        assert par_nom[NOM_BOITE]["statut"] == "importe"
        assert isinstance(par_nom[NOM_BOITE]["fichier_id"], int)
        assert par_nom["photo.jpg"]["statut"] == "refuse"
        assert par_nom["photo.jpg"]["fichier_id"] is None and par_nom["photo.jpg"]["erreur"]
        restants = sorted(p.relative_to(dossier).as_posix()
                          for p in dossier.rglob("*") if p.is_file())
        assert restants == ["refuses/photo.jpg"]
        assert (banc.config.dossier_archive / NOM_BOITE).is_file()
        assert (await banc.cmd("sorties"))["sorties"] == []   # 2 s de mouvement : sous DUREE_MIN_MS
        fichiers = (await banc.cmd("fichiers"))["fichiers"]
        assert [(f["nom"], f["a_dater"]) for f in fichiers] == [(NOM_BOITE, False)]
        assert banc.complet("SELECT COUNT(*), MIN(source) FROM imu") == [(10, "boite")]
        # un second refus du meme nom n'ecrase pas le premier
        (dossier / "photo.jpg").write_bytes(b"autre")
        await banc.cmd("importer")
        assert (dossier / "refuses" / "photo.jpg").read_bytes() == b"\xff\xd8\xff"
        assert (dossier / "refuses" / "photo.jpg.1").read_bytes() == b"autre"
        # en tache de fond : un fichier n'est pris que si sa taille n'a pas bouge
        # depuis le passage precedent
        nom2 = "boite_000002_20261213-101010.jsonl"
        ecrire_boite(dossier, nom2, boite_synthetique(up0=900_000, numero=2))
        assert await banc.col.importer_dossier(attendre_stable=True) == []
        assert (dossier / nom2).is_file()
        resultats = await banc.col.importer_dossier(attendre_stable=True)
        assert [(r["nom"], r["statut"]) for r in resultats] == [(nom2, "importe")]
        assert not (dossier / nom2).exists()
        # un fichier cache est une copie en cours : jamais pris
        (dossier / ".boite_000003_20261214-101010.jsonl.part").write_bytes(b"{")
        assert (await banc.cmd("importer"))["resultats"] == []
        assert (dossier / ".boite_000003_20261214-101010.jsonl.part").is_file()
    executer(tmp_path, scenario)


def test_boite_refusee_sans_bloquer_les_suivantes(tmp_path, caplog, monkeypatch):   # R18, R23
    # une erreur imprevue (un bug du serveur) sur un fichier le range dans refuses/ sans bloquer
    # les suivants ; une valeur abimee dans un fichier ne l'empeche pas d'entrer (NULL, R23)
    vraie = importation.importer

    def importer(conn, chemin, *args):
        if chemin.name.startswith(("boite_000001", "boite_000003")):
            raise RuntimeError("bug du serveur")
        return vraie(conn, chemin, *args)

    monkeypatch.setattr(importation, "importer", importer)

    async def scenario(banc):
        dossier = banc.config.dossier_import
        ecrire_boite(dossier, NOM_BOITE, boite_synthetique())
        nom2 = "boite_000002_20261213-101010.jsonl"
        abimee = boite_synthetique(up0=900_000, numero=2)
        abimee[1]["roulis"] = [1, 2]   # liste dans une colonne numerique
        ecrire_boite(dossier, nom2, abimee)
        rep = await banc.cmd("importer")
        assert rep["ok"] is True
        par_nom = {r["nom"]: r for r in rep["resultats"]}
        assert set(par_nom) == {NOM_BOITE, nom2}
        assert par_nom[NOM_BOITE]["statut"] == "refuse"
        assert par_nom[NOM_BOITE]["fichier_id"] is None
        assert par_nom[NOM_BOITE]["erreur"] == "RuntimeError : bug du serveur"
        assert par_nom[nom2]["statut"] == "importe"
        restants = sorted(p.relative_to(dossier).as_posix()
                          for p in dossier.rglob("*") if p.is_file())
        assert restants == [f"refuses/{NOM_BOITE}"]
        # rien du fichier refuse en base ; le second y est, sa valeur abimee a NULL
        assert [f["nom"] for f in (await banc.cmd("fichiers"))["fichiers"]] == [nom2]
        assert banc.complet("SELECT COUNT(*), COUNT(roulis), MIN(fichier_id) FROM imu") == [
            (10, 9, par_nom[nom2]["fichier_id"])]
        assert banc.complet("SELECT COUNT(*) FROM gps") == [(10,)]
        # la tache de fond passe aussi, sans lever
        ecrire_boite(dossier, "boite_000003_20261214-101010.jsonl", boite_synthetique())
        assert await banc.col.importer_dossier(attendre_stable=True) == []
        resultats = await banc.col.importer_dossier(attendre_stable=True)
        assert [r["statut"] for r in resultats] == ["refuse"]
    executer(tmp_path, scenario)
    assert f"import de {NOM_BOITE}" in caplog.text and "RuntimeError" in caplog.text


def test_import_garde_son_statut_si_la_suite_echoue(tmp_path, caplog, monkeypatch):
    # l'import est valide et le fichier archive : une erreur en recalculant sorties et
    # public.db est journalisee, le fichier n'est pas refuse
    def reprendre(self, plages, avant):
        raise RuntimeError("reprise impossible")

    monkeypatch.setattr(Collecteur, "_reprendre", reprendre)

    async def scenario(banc):
        dossier = banc.config.dossier_import
        ecrire_boite(dossier, NOM_BOITE, boite_synthetique())
        resultats = (await banc.cmd("importer"))["resultats"]
        assert [(r["nom"], r["statut"]) for r in resultats] == [(NOM_BOITE, "importe")]
        assert isinstance(resultats[0]["fichier_id"], int)
        assert [p for p in dossier.rglob("*") if p.is_file()] == []
        assert (banc.config.dossier_archive / NOM_BOITE).is_file()
        assert banc.complet("SELECT COUNT(*) FROM imu") == [(10,)]
    executer(tmp_path, scenario)
    assert "reprise impossible" in caplog.text and "Traceback" in caplog.text
    assert "refuse" not in caplog.text


def test_lien_relance_apres_une_erreur(tmp_path, caplog, monkeypatch):   # R19
    # une ligne du bateau qui fait lever lire_ligne (RecursionError sur un JSON tres imbrique) :
    # le lien s'arrete ; le collecteur le journalise, marque la liaison coupee et le relance
    vraie = evenements.lire_ligne
    levees = []

    def lire_ligne(ligne):
        if isinstance(ligne, str) and '"boum"' in ligne and not levees:
            levees.append(ligne)
            raise RecursionError("maximum recursion depth exceeded while decoding a JSON array")
        return vraie(ligne)

    monkeypatch.setattr(evenements, "lire_ligne", lire_ligne)
    monkeypatch.setattr(collecteur, "PAUSE_RELANCE_S", 0.1, raising=False)

    async def scenario(banc):
        r = await banc.client("complet")
        await banc.brancher()
        await banc.sim.emettre({"t": "boum"})
        await lire_jusqua(r, lambda ev: ev["t"] == "liaison" and ev["connecte"] is False)
        await lire_jusqua(r, lambda ev: ev["t"] == "liaison" and ev["connecte"] is True)
        assert levees and banc.sim.connexions == 2
        await banc.brancher()
        await banc.sim.emettre({"t": "imu", "roulis": 5})
        await lire_jusqua(r, lambda ev: ev["t"] == "imu" and ev.get("roulis") == 5)
        await banc.col.vider()
        assert banc.complet("SELECT roulis FROM imu") == [(5,)]
        liaisons = banc.complet("SELECT json FROM evenements WHERE t = 'liaison' ORDER BY rowid")
        assert [json.loads(j)["connecte"] for (j,) in liaisons] == [True, False, True]
    executer(tmp_path, scenario)
    assert "lien bateau" in caplog.text and "RecursionError" in caplog.text


def test_arreter_journalise_une_tache_tombee(tmp_path, caplog, monkeypatch):   # R19
    async def tombe(self, nom, periode_s, action):
        raise RuntimeError(f"tache {nom} tombee")

    monkeypatch.setattr(Collecteur, "_periodique", tombe)

    async def scenario(banc):
        await asyncio.sleep(0.05)
    executer(tmp_path, scenario)
    assert "tache ecriture tombee" in caplog.text


def test_import_pendant_le_direct_public(tmp_path):   # R4
    async def scenario(banc):
        await banc.cmd("direct_public", allume=True)
        depuis = int(banc.complet(
            "SELECT valeur FROM reglages WHERE cle = 'direct_public_depuis'")[0][0])
        # boite noire du Direct en cours : ses points remplacent le direct, public.db les garde
        lignes = boite_synthetique(up0=1000, decalage=depuis + 100 - 1000)
        ecrire_boite(banc.config.dossier_import, NOM_BOITE, lignes)
        resultats = (await banc.cmd("importer"))["resultats"]
        assert [r["statut"] for r in resultats] == ["importe"]
        assert banc.public("SELECT COUNT(*), MIN(ts) FROM gps") == [(10, depuis + 300)]
    executer(tmp_path, scenario)


def test_dater_et_sorties(tmp_path):
    async def scenario(banc):
        jour1 = 1_797_000_000_000
        jour2 = jour1 + 86_400_000
        # fichier jamais synchronise, 700 points a 2 m/s toutes les 200 ms : une sortie de 140 s
        ecrire_boite(banc.config.dossier_import, NOM_BOITE, boite_synthetique(n=700, synchro=0))
        resultats = (await banc.cmd("importer"))["resultats"]
        assert [r["statut"] for r in resultats] == ["a_dater"]
        fid = resultats[0]["fichier_id"]
        rep = await banc.cmd("dater", fichier=fid, debut_ms=jour1)
        assert rep == {"ok": True, "plages": [[jour1, jour1 + 140_000]]}
        sorties = (await banc.cmd("sorties"))["sorties"]
        assert [(s["debut_ms"], s["fin_ms"]) for s in sorties] == [(jour1 + 200, jour1 + 140_000)]
        # dater a nouveau : la sortie suit, l'ancienne periode est nettoyee
        rep = await banc.cmd("dater", fichier=fid, debut_ms=jour2)
        assert rep["plages"] == [[jour2, jour2 + 140_000]]
        sorties = (await banc.cmd("sorties"))["sorties"]
        assert [(s["debut_ms"], s["fin_ms"]) for s in sorties] == [(jour2 + 200, jour2 + 140_000)]
        sid = sorties[0]["id"]
        assert banc.public("SELECT COUNT(*) FROM gps") == [(0,)]
        # publier copie dans public.db
        assert await banc.cmd("sortie_publier", id=sid, publiee=True) == {"ok": True}
        assert banc.public("SELECT COUNT(*) FROM gps") == [(700,)]
        # renommer et raccourcir : public.db suit, sur l'ancienne et la nouvelle periode
        rep = await banc.cmd("sortie_modifier", id=sid, nom="Essai Come", fin_ms=jour2 + 70_000)
        assert rep == {"ok": True}
        assert banc.public("SELECT COUNT(*) FROM gps") == [(350,)]
        assert banc.public("SELECT id, nom FROM sorties") == [(sid, "Essai Come")]
        rep = await banc.cmd("sortie_modifier", id=sid, nom="  ")   # nom vide refuse (R16)
        assert rep["ok"] is False
        rep = await banc.cmd("sortie_modifier", id=sid, debut_ms=jour2 + 80_000)   # fin avant debut
        assert rep["ok"] is False
        sortie = (await banc.cmd("sorties"))["sorties"][0]
        assert (sortie["nom"], sortie["debut_ms"]) == ("Essai Come", jour2 + 200)
        # retirer efface de public.db
        assert await banc.cmd("sortie_publier", id=sid, publiee=False) == {"ok": True}
        assert banc.public("SELECT COUNT(*) FROM gps") == [(0,)]
        assert banc.public("SELECT COUNT(*) FROM sorties") == [(0,)]
    executer(tmp_path, scenario)


def test_evenement_abime_ne_perd_pas_le_lot(tmp_path, caplog, monkeypatch):   # R17, R23
    # une valeur abimee est ecrite NULL (R23), un id de batterie inutilisable ne sort pas (I5) ;
    # un evenement que l'ecriture ou le filtre refuse malgre tout ("boum" ici) est journalise et
    # abandonne sans faire perdre le reste du lot (R17)
    vraie = base.inserer
    vrai_filtre = public.FiltrePublic.filtrer

    def inserer(conn, evenements, *args, **options):
        evenements = list(evenements)
        if any(ev.get("t") == "boum" for ev in evenements):
            raise RuntimeError("ecriture refusee")
        return vraie(conn, evenements, *args, **options)

    def filtrer(self, ev):
        if ev.get("t") == "boum":
            raise RuntimeError("filtre en erreur")
        return vrai_filtre(self, ev)

    monkeypatch.setattr(base, "inserer", inserer)
    monkeypatch.setattr(public.FiltrePublic, "filtrer", filtrer)

    async def scenario(banc):
        r = await banc.client("complet")
        rp = await banc.client("public")
        await banc.brancher()
        await banc.cmd("direct_public", allume=True)
        await banc.sim.emettre({"t": "imu", "roulis": 1})
        await banc.sim.emettre({"t": "imu", "roulis": [1, 2]})        # liste dans une colonne typee
        await banc.sim.emettre({"t": "bms", "id": {"x": 1}, "temps": [250]})   # id inutilisable
        await banc.sim.emettre({"t": "boum"})
        await banc.sim.emettre({"t": "imu", "roulis": 3})
        await banc.sim.emettre(GPS)
        await lire_jusqua(r, lambda ev: ev["t"] == "gps")
        lus = await lire_jusqua(rp, lambda ev: ev["t"] == "gps")
        # le filtre public garde l'imu abime sans sa valeur inutilisable ; la batterie sans id
        # utilisable ne sort pas
        assert [ev.get("roulis") for ev in lus if ev["t"] == "imu"] == [1, None, 3]
        assert [ev["t"] for ev in lus if ev["t"] not in ("imu", "direct")] == ["gps"]
        await banc.col.vider()
        assert banc.complet("SELECT roulis FROM imu ORDER BY rowid") == [(1,), (None,), (3,)]
        assert banc.complet("SELECT COUNT(*) FROM gps") == [(1,)]
        assert banc.complet("SELECT COUNT(*) FROM bms") == [(1,)]
        assert banc.complet("SELECT COUNT(*) FROM evenements WHERE t = 'boum'") == [(0,)]
        assert banc.public("SELECT roulis FROM imu ORDER BY rowid") == [(1,), (None,), (3,)]
        assert banc.public("SELECT COUNT(*) FROM gps") == [(1,)]
        assert (await banc.cmd("etat"))["ok"] is True
    executer(tmp_path, scenario)
    assert "complet.db : evenement refuse" in caplog.text
    assert "filtre public : evenement 'boum' ignore" in caplog.text


def test_spectateur_reveille(tmp_path):
    async def scenario(banc):
        async def battement():
            while True:
                await banc.sim.emettre({"t": "hb"})
                await asyncio.sleep(0.1)

        r = await banc.client("complet")
        hb = asyncio.create_task(battement())
        try:
            # 4G, personne ne regarde : connexion courte puis 60 s de sondage
            await lire_jusqua(r, lambda ev: ev["t"] == "liaison" and ev["connecte"] is False)
            assert banc.sim.connexions == 1
            debut = time.monotonic()
            assert await banc.cmd("spectateur", id="a") == {"ok": True}
            await lire_jusqua(r, lambda ev: ev["t"] == "liaison" and ev["connecte"] is True,
                              delai=1.0)
            assert time.monotonic() - debut < 1.0
            # un spectateur actif : la connexion reste ouverte
            with pytest.raises(TimeoutError):
                await lire_jusqua(r, lambda ev: ev["t"] == "liaison", delai=0.5)
            etat = await banc.cmd("etat")
            assert etat["liaison"]["connecte"] is True and etat["liaison"]["reseau"] == "4g"
            assert etat["spectateurs"] == 1 and banc.sim.connexions == 2
        finally:
            hb.cancel()
            await asyncio.gather(hb, return_exceptions=True)
    executer(tmp_path, scenario, reseau="4g", sondage_s=60)


def test_suivi_permanent_garde_la_4g(tmp_path):
    async def scenario(banc):
        async def battement():
            while True:
                await banc.sim.emettre({"t": "hb"})
                await asyncio.sleep(0.1)

        r = await banc.client("complet")
        hb = asyncio.create_task(battement())
        try:
            # 4G, personne ne regarde : connexion courte puis 60 s de sondage
            await lire_jusqua(r, lambda ev: ev["t"] == "liaison" and ev["connecte"] is False)
            debut = time.monotonic()
            assert await banc.cmd("suivi_permanent", allume=True) == {
                "ok": True, "suivi_permanent": True}
            await lire_jusqua(r, lambda ev: ev["t"] == "liaison" and ev["connecte"] is True,
                              delai=1.0)
            assert time.monotonic() - debut < 1.0
            # aucun spectateur, aucun Direct public : la connexion reste ouverte
            with pytest.raises(TimeoutError):
                await lire_jusqua(r, lambda ev: ev["t"] == "liaison", delai=1.0)
            etat = await banc.cmd("etat")
            assert etat["liaison"]["connecte"] is True and etat["spectateurs"] == 0
            assert etat["suivi_permanent"] is True and etat["direct_public"] is False
            # idempotent ; ne touche ni au Direct public ni a public.db
            assert (await banc.cmd("suivi_permanent", allume=True))["suivi_permanent"] is True
            assert banc.complet("SELECT valeur FROM reglages WHERE cle = 'suivi_permanent'") \
                == [("1",)]
            assert banc.complet(
                "SELECT COUNT(*) FROM reglages WHERE cle LIKE 'direct_public%'") == [(0,)]
        finally:
            hb.cancel()
            await asyncio.gather(hb, return_exceptions=True)
    executer(tmp_path, scenario, reseau="4g", sondage_s=60)


def test_suivi_permanent_garde_apres_redemarrage(tmp_path):
    async def scenario(banc):
        assert (await banc.cmd("suivi_permanent", allume=True))["suivi_permanent"] is True
        await banc.col.arreter()
        col2 = Collecteur(banc.config)
        try:
            await col2.demarrer()
            assert (await banc.cmd("etat", col2))["suivi_permanent"] is True
            rep = await banc.cmd("suivi_permanent", col2, allume=False)
            assert rep == {"ok": True, "suivi_permanent": False}
            assert rep == await banc.cmd("suivi_permanent", col2, allume=False)   # idempotent
        finally:
            await col2.arreter()
        assert banc.complet("SELECT valeur FROM reglages WHERE cle = 'suivi_permanent'") \
            == [("0",)]
    executer(tmp_path, scenario)


def test_suivi_permanent_types(tmp_path):
    async def scenario(banc):
        for requete in ({"cmd": "suivi_permanent", "allume": "oui"}, {"cmd": "suivi_permanent"},
                        {"cmd": "suivi_permanent", "allume": 1}):
            assert (await envoyer(banc.col.adresses["commandes"], requete))["ok"] is False
        assert (await banc.cmd("etat"))["suivi_permanent"] is False
    executer(tmp_path, scenario)


def test_commande_main(tmp_path, capsys):
    def ecrire_conf(config, commandes):
        chemin = tmp_path / "serveur.conf"
        chemin.write_text(
            f"[bateau]\nflux = {config.url_flux}\n[stockage]\ndonnees = {config.dossier_donnees}\n"
            f"[local]\ncomplet = {LOCAL}\npublic = {LOCAL}\ncommandes = {commandes}\n",
            encoding="utf-8")
        return str(chemin)

    async def scenario(banc):
        conf = ecrire_conf(banc.config, banc.col.adresses["commandes"])
        assert await asyncio.to_thread(commande.main, ["--config", conf, '{"cmd":"etat"}']) == 0
        sortie = json.loads(capsys.readouterr().out)
        assert sortie["ok"] is True and sortie["direct_public"] is False
        assert await asyncio.to_thread(commande.main, ["--config", conf, '{"cmd":"zut"}']) == 1
        assert json.loads(capsys.readouterr().out)["erreur"] == "commande inconnue"
        # un collecteur qui raccroche sans repondre
        muet = await asyncio.start_server(lambda r, w: w.close(), "127.0.0.1", 0)
        try:
            conf = ecrire_conf(banc.config, f"tcp:127.0.0.1:{muet.sockets[0].getsockname()[1]}")
            assert await asyncio.to_thread(commande.main, ["--config", conf, '{"cmd":"etat"}']) == 2
            sorties = capsys.readouterr()
            assert sorties.out == "" and "collecteur" in sorties.err
        finally:
            muet.close()
            await muet.wait_closed()
    executer(tmp_path, scenario)
