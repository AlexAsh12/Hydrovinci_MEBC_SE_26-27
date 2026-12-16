import asyncio
import json
import logging
import math

import httpx

from hydro_serveur import dev, evenements, pmtiles
from hydro_serveur.commande import envoyer
from outils import boite_synthetique, ecrire_boite


def lancer(coro, delai=20.0):
    async def borne():
        return await asyncio.wait_for(coro, delai)
    return asyncio.run(borne())


async def _attendre_json(client, url, entetes, condition, delai=8.0):
    fin = asyncio.get_running_loop().time() + delai
    while True:
        r = await client.get(url, headers=entetes)
        if r.status_code == 200 and condition(r.json()):
            return r.json()
        assert asyncio.get_running_loop().time() < fin, f"{url} : {r.status_code} {r.text}"
        await asyncio.sleep(0.1)


async def _premier_gps(client, entetes) -> dict:
    async with client.stream("GET", "/api/direct", headers=entetes) as r:
        assert r.status_code == 200
        async for ligne in r.aiter_lines():
            if ligne.startswith("data: "):
                ev = json.loads(ligne[6:])
                if ev.get("t") == "gps" and ev.get("fix"):
                    return ev
    raise AssertionError("flux termine sans gps")


def _verifier(d):
    assert d.url == f"http://localhost:{d.port}/#jeton={d.jeton}"
    entetes = {"Authorization": f"Bearer {d.jeton}"}

    async def scenario():
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{d.port}", timeout=5) as c:
            r = await c.get("/api/ping")
            assert r.status_code == 200
            assert (await c.get("/api/etat")).status_code == 401   # sans jeton
            # bateau simule -> collecteur -> console ; la page ouverte fait un spectateur,
            # qui garde la liaison ouverte meme en 4G
            gps = await asyncio.wait_for(_premier_gps(c, entetes), 8)
            await _attendre_json(c, "/api/etat", entetes, lambda e: e["liaison"]["connecte"])
            return gps
    return scenario()


async def _site(d):
    """Site public : vide, puis le direct des que l'equipe l'allume dans la console."""
    async def premier(c, voulu):
        async with c.stream("GET", "/api/direct") as r:
            async for ligne in r.aiter_lines():
                if ligne.startswith("data: ") and voulu(etat := json.loads(ligne[6:])):
                    return etat
    async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{d.port_site}", timeout=5) as c:
        assert (await c.get("/api/sorties")).json() == []
        assert await premier(c, lambda e: True) == {"direct": False}
        await envoyer(d.collecteur.adresses["commandes"], {"cmd": "direct_public", "allume": True})
        assert 43.72 < (await asyncio.wait_for(premier(c, lambda e: "gps" in e), 8))["gps"]["lat"]


def test_dev_demarre(caplog):
    """Sortie de demonstration : tout repond, puis arret propre et dossier efface."""
    caplog.set_level(logging.WARNING)

    async def scenario():
        d = await dev.demarrer(port=0, vitesse=10)
        try:
            gps = await _verifier(d)
            assert 43.72 < gps["lat"] < 43.75 and 7.41 < gps["lon"] < 7.445   # Monaco
            await _site(d)
        finally:
            await d.arreter()
        assert not d.dossier.exists()
    lancer(scenario())
    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []


def test_dev_fichier(tmp_path):
    boite = ecrire_boite(tmp_path, "boite.jsonl", boite_synthetique(n=50))

    async def scenario():
        d = await dev.demarrer(fichier=boite, port=0, vitesse=10)
        try:
            gps = await _verifier(d)
            assert gps["lon"] == 7.42
        finally:
            await d.arreter()
        assert not d.dossier.exists()
    lancer(scenario())
    assert boite.exists()   # le fichier donne n'est pas touche


def test_dev_carte(tmp_path):
    (tmp_path / "carte").mkdir()
    (tmp_path / "carte" / "fond.pmtiles").write_bytes(pmtiles.ecrire(
        {(0, 0, 0): b"monde"}, (7, 43, 8, 44), {}, sorte=pmtiles.MVT, compression=pmtiles.AUCUNE))

    async def scenario():
        d = await dev.demarrer(port=0, carte=tmp_path / "carte")
        try:
            async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{d.port}", timeout=5) as c:
                assert list((await c.get("/carte/index.json")).json()) == ["fond"]
                assert (await c.get("/carte/fond/v/0/0/0")).content == b"monde"
        finally:
            await d.arreter()
    lancer(scenario())


def test_sortie_de_demonstration(tmp_path):
    chemin = dev.ecrire_demo(tmp_path / "demo.jsonl")
    evs = evenements.lire_fichier(chemin)
    sortes = {e["t"] for e in evs}
    assert {"session", "gps", "imu", "mouv", "vitesse", "power", "bms", "temp",
            "reseau", "sim"} <= sortes
    assert {e["id"] for e in evs if e["t"] == "bms"} == {1, 2}
    duree_s = (evs[-1]["up"] - evs[0]["up"]) / 1000
    assert 120 <= duree_s <= 600
    gps = [e for e in evs if e["t"] == "gps"]
    assert all(e["vit"] * 1.943844 > 1 for e in gps)          # plus d'1 noeud
    assert all(43.72 < e["lat"] < 43.75 and 7.41 < e["lon"] < 7.445 for e in gps)
    # la boucle se referme : la boite peut tourner en rond sans saut
    premier, dernier = gps[0], gps[-1]
    ecart_m = math.dist((premier["lat"] * 111_000, premier["lon"] * 80_000),
                        (dernier["lat"] * 111_000, dernier["lon"] * 80_000))
    assert ecart_m < 50
    # dans l'ordre du temps, horloge synchronisee
    assert [e["up"] for e in evs] == sorted(e["up"] for e in evs)
    assert all(e["ts"] - e["up"] == evs[0]["ts"] - evs[0]["up"] for e in evs)
