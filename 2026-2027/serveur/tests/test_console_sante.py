import asyncio
import collections
import dataclasses

from hydro_serveur.console import base_console, sante
from test_console_actions import _config, console, lancer

Usage = collections.namedtuple("Usage", "total used free")
MO = 1024 * 1024


def _ecrire(chemin, octets):
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_bytes(b"x" * octets)


def _preparer(tmp_path, monkeypatch, libre_mo=500, seuil=1000):
    cfg, cfgc = _config(tmp_path)
    cfgc = dataclasses.replace(cfgc, seuil_place_mo=seuil)
    vus = []

    def usage(chemin):
        vus.append(chemin)
        return Usage(8000 * MO, 7500 * MO, libre_mo * MO + 12345)
    monkeypatch.setattr(sante.shutil, "disk_usage", usage)
    monkeypatch.setattr(sante, "CHEMIN_TEMPERATURE", tmp_path / "absent")
    return cfg, cfgc, vus


def test_mesures(tmp_path, monkeypatch):
    cfg, cfgc, vus = _preparer(tmp_path, monkeypatch, libre_mo=500, seuil=1000)
    _ecrire(cfg.base_complete, 2 * MO)
    _ecrire(cfg.base_complete.with_name("complet.db-wal"), MO // 2)
    _ecrire(cfg.base_publique, MO)
    _ecrire(cfgc.dossier_console / "console.db", MO // 4)
    _ecrire(cfg.dossier_archive / "a.jsonl", MO)
    _ecrire(cfg.dossier_archive / "sous" / "b.jsonl.gz", 3 * MO)
    temp = tmp_path / "temp"
    temp.write_text("48312\n")
    monkeypatch.setattr(sante, "CHEMIN_TEMPERATURE", temp)

    async def pas_de_service(nom):
        return None
    monkeypatch.setattr(sante, "_etat_service", pas_de_service)

    m = lancer(sante.mesurer(cfg, cfgc))
    assert vus == [cfg.dossier_donnees]
    assert (m["place_libre_mo"], m["place_totale_mo"], m["alerte_place"]) == (500, 8000, True)
    assert m["tailles_mo"] == {"complet": 2.5, "public": 1.0, "console": 0.2, "boite_noire": 4.0}
    assert m["temperature_c"] == 48.3

    cfg, cfgc, _ = _preparer(tmp_path, monkeypatch, libre_mo=1000, seuil=1000)
    assert lancer(sante.mesurer(cfg, cfgc))["alerte_place"] is False


def test_fichiers_absents(tmp_path, monkeypatch):
    cfg, cfgc, _ = _preparer(tmp_path, monkeypatch)
    m = lancer(sante.mesurer(cfg, cfgc))
    assert m["tailles_mo"] == {"complet": 0.0, "public": 0.0, "console": 0.0, "boite_noire": 0.0}
    assert m["temperature_c"] is None


def test_sans_systemctl(tmp_path, monkeypatch):
    cfg, cfgc, _ = _preparer(tmp_path, monkeypatch)

    async def absent(*args, **kw):
        raise FileNotFoundError("systemctl")
    monkeypatch.setattr(sante.asyncio, "create_subprocess_exec", absent)
    m = lancer(sante.mesurer(cfg, cfgc))
    assert m["services"] == dict.fromkeys(sante.SERVICES)


def test_services_etat_et_delai(tmp_path, monkeypatch):
    class Faux:
        def __init__(self, sortie, bloque=False):
            self.sortie, self.bloque, self.tue, self.attendu = sortie, bloque, False, False

        async def communicate(self):
            if self.bloque:
                await asyncio.sleep(60)
            return self.sortie, b""

        def kill(self):
            self.tue = True

        async def wait(self):
            self.attendu = True

    procs = {"hydro-collecteur": Faux(b"inactive\n"), "hydro-console": Faux(b"", bloque=True),
             "hydro-site": Faux(b"active\n")}

    async def faux(*args, **kw):
        assert args[:2] == ("systemctl", "is-active")
        return procs[args[2]]
    monkeypatch.setattr(sante.asyncio, "create_subprocess_exec", faux)
    monkeypatch.setattr(sante, "DELAI_SERVICE_S", 0.05)
    assert lancer(sante.etats_services()) == {
        "hydro-collecteur": "inactive", "hydro-console": None, "hydro-site": "active"}
    assert procs["hydro-console"].tue and procs["hydro-console"].attendu


def test_route_sante(tmp_path, monkeypatch):
    async def scenario():
        async with console(tmp_path) as c:
            monkeypatch.setattr(sante.shutil, "disk_usage",
                                lambda p: Usage(8000 * MO, 1, 5000 * MO))

            async def rien(nom):
                return None
            monkeypatch.setattr(sante, "_etat_service", rien)
            r = await c.get("/api/sante")
            assert r.status_code == 200
            assert r.json()["place_libre_mo"] == 5000
    lancer(scenario())


def test_grafana_facultatif(tmp_path, monkeypatch):
    """Sans Grafana, ni lien ni service en panne ; avec, les deux."""
    cfg, cfgc, _ = _preparer(tmp_path, monkeypatch)

    async def actif(nom):
        return "active"
    monkeypatch.setattr(sante, "_etat_service", actif)
    assert "grafana-server" not in lancer(sante.mesurer(cfg, cfgc))["services"]
    cfgc = dataclasses.replace(cfgc, grafana="https://pi.exemple.ts.net:8444/")
    assert lancer(sante.mesurer(cfg, cfgc))["services"]["grafana-server"] == "active"

    async def scenario():
        async with console(tmp_path) as c:
            assert (await c.get("/api/grafana")).json() == {"adresse": None}
            c.app.state.cfgc = cfgc
            assert (await c.get("/api/grafana")).json() == {"adresse": cfgc.grafana}
    lancer(scenario())


def test_journal_pagine(tmp_path):
    async def scenario():
        async with console(tmp_path) as c:
            conn = c.app.state.console_db
            for i in range(250):
                base_console.journaliser(conn, "Lea", None, "test", {"i": i})
            premiere = (await c.get("/api/journal")).json()
            assert len(premiere) == 100
            assert premiere[0]["id"] > premiere[-1]["id"]
            suite = (await c.get(f"/api/journal?avant={premiere[-1]['id']}")).json()
            assert len(suite) == 100
            assert suite[0]["id"] == premiere[-1]["id"] - 1
            reste = (await c.get(f"/api/journal?avant={suite[-1]['id']}")).json()
            assert len(reste) == 50
            assert len((await c.get("/api/journal?n=10")).json()) == 10
            assert len((await c.get("/api/journal?n=1000000")).json()) == 250
            for i in range(250, 550):
                base_console.journaliser(conn, "Lea", None, "test", {"i": i})
            assert len((await c.get("/api/journal?n=1000000")).json()) == 500
            assert len((await c.get("/api/journal?n=0")).json()) == 1
            assert (await c.get("/api/journal?n=abc")).status_code == 400
            assert (await c.get("/api/journal?avant=x")).status_code == 400
    lancer(scenario())


def test_journal_et_sante_exigent_une_session(tmp_path):
    import httpx

    async def scenario():
        async with console(tmp_path) as c:
            async with httpx.AsyncClient() as h:
                for chemin in ("/api/sante", "/api/journal"):
                    r = await h.get(c.url + chemin, headers={"Host": "localhost"})
                    assert r.status_code == 401
    lancer(scenario())


def test_taille_illisible(tmp_path, monkeypatch):
    """Un fichier qu'on ne peut pas lire (droits) vaut None, pas 0 ; absent vaut 0."""
    cfg, cfgc, _ = _preparer(tmp_path, monkeypatch)
    _ecrire(cfg.base_complete, MO)
    _ecrire(cfg.dossier_archive / "a.jsonl", MO)
    stat = sante.os.stat

    def stat_refuse(chemin, *a, **kw):
        if sante.Path(chemin).name.startswith(sante.Path(cfg.base_publique).name):
            raise PermissionError(13, "permission refusee", str(chemin))
        return stat(chemin, *a, **kw)
    monkeypatch.setattr(sante.os, "stat", stat_refuse)
    m = lancer(sante.mesurer(cfg, cfgc))
    assert m["tailles_mo"] == {"complet": 1.0, "public": None, "console": 0.0, "boite_noire": 1.0}


def test_dossier_illisible(tmp_path, monkeypatch):
    cfg, cfgc, _ = _preparer(tmp_path, monkeypatch)
    _ecrire(cfg.dossier_archive / "a.jsonl", MO)

    def walk(dossier, onerror=None):
        onerror(PermissionError(13, "permission refusee", str(dossier)))
        return iter(())
    monkeypatch.setattr(sante.os, "walk", walk)
    assert lancer(sante.mesurer(cfg, cfgc))["tailles_mo"]["boite_noire"] is None
