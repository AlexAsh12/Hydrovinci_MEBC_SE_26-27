"""Routes de la console sur le bateau : presence, cadence du GPS, forfait, copie de l'ecran."""
import httpx

from hydro_serveur import base
from hydro_serveur.console import ecran

from test_console_actions import _journal, bateau, console, lancer


def test_cadence_gps(tmp_path):
    async def scenario():
        async with bateau() as (sim, url), console(tmp_path, url_bateau=url) as c:
            r = await c.post("/api/gps", {"hz": 10})
            assert r.status_code == 200 and sim.cadences == ["10"]
            for mauvais in ({"hz": 3}, {"hz": "10"}, {"hz": True}, {}):
                assert (await c.post("/api/gps", mauvais)).status_code == 400
            assert sim.cadences == ["10"]
            assert _journal(c)[0]["action"] == "gps" and _journal(c)[0]["detail"]["hz"] == 10
        async with console(tmp_path, url_bateau="http://127.0.0.1:1") as c:
            assert (await c.post("/api/gps", {"hz": 1})).status_code == 502
    lancer(scenario())


def test_presence(tmp_path):
    async def scenario():
        async with console(tmp_path) as c:
            assert (await c.get("/api/presence?debut=0&fin=1000")).json() == {"periodes": []}
            conn = base.ouvrir(c.app.state.cfg.base_complete)
            with conn:
                base.inserer(conn, [{"t": "presence", "ts": 500, "en_ligne": True}], "serveur")
            conn.close()
            p = (await c.get("/api/presence?debut=0&fin=1000")).json()["periodes"]
            assert p == [{"debut_ms": 500, "fin_ms": 1000, "en_ligne": True, "reseau": None}]
            for q in ("", "?debut=5&fin=2", "?debut=a&fin=2", "?debut=0&fin=99999999999999"):
                assert (await c.get("/api/presence" + q)).status_code == 400
    lancer(scenario())


def test_forfait(tmp_path):
    async def scenario():
        async with console(tmp_path) as c:
            assert (await c.get("/api/forfait")).json() == {"forfait": None}
            conn = base.ouvrir(c.app.state.cfg.base_complete)
            # reste donne avant tout compteur du bateau : refuse, rien a recaler
            corps = {"total_go": 20, "jour": 5, "reste_go": 12.5}
            assert (await c.post("/api/forfait", corps)).status_code == 409
            with conn:
                base.inserer(conn, [{"t": "reseau", "ts": 1000, "octets_4g": 7}], "direct")
            f = (await c.post("/api/forfait", corps)).json()["forfait"]
            assert f["reste_octets"] == 12_500_000_000 and f["mesure_ms"] == 1000
            with conn:
                base.inserer(conn, [{"t": "reseau", "ts": 2000, "octets_4g": 500_000_007}], "direct")
            conn.close()
            assert (await c.get("/api/forfait")).json()["forfait"]["reste_octets"] == 12_000_000_000
            for mauvais in ({"total_go": 0, "jour": 5}, {"total_go": 20, "jour": 31},
                            {"total_go": 20, "jour": 5, "reste_go": 21}, {"jour": 5},
                            {"total_go": "20", "jour": 5}):
                assert (await c.post("/api/forfait", mauvais)).status_code == 400, mauvais
    lancer(scenario())


def test_copie_de_l_ecran(tmp_path, monkeypatch):
    pages = tmp_path / "web"
    pages.mkdir()
    for nom in ecran.FICHIERS:
        (pages / nom).write_bytes(b"a" if nom != "index.html" else b'<script src="x.js"></script>')
    monkeypatch.setattr(ecran, "DOSSIERS", (tmp_path / "absent", pages))

    async def scenario():
        async with bateau() as (sim, url), console(tmp_path, url_bateau=url) as c:
            async with httpx.AsyncClient(headers={"Host": "localhost"}) as http:   # sans session
                r = await http.get(c.url + "/ecran/?kiosque")
                assert r.status_code == 200 and r.text.startswith('<script src="pont.js">')
                # montrable dans un cadre, mais seulement par la console
                assert r.headers["x-frame-options"] == "SAMEORIGIN"
                assert "frame-ancestors 'self'" in r.headers["content-security-policy"]
                for nom, sorte in (("pont.js", "text/javascript"), ("tableau.css", "text/css")):
                    r = await http.get(c.url + "/ecran/" + nom)
                    assert r.status_code == 200 and r.headers["content-type"].startswith(sorte)
                for nom in ("app.py", "..%2Fweb%2Fcarte.js", "absent.js"):
                    assert (await http.get(c.url + "/ecran/" + nom)).status_code == 404
                for prive in ("/api/ecran", "/api/ecran/trace", "/api/ecran/tuiles/1/0/0.png"):
                    assert (await http.get(c.url + prive)).status_code == 401
            assert len((await c.get("/api/ecran")).json()["version"]) == 16
            assert (await c.get("/api/ecran/trace")).json() == {"points": []}
            assert (await c.get("/api/ecran/tuiles/1/0/0.png")).status_code == 404
            assert (await c.get("/api/ecran/tuiles/1/2/0.png")).status_code == 404
            assert (await c.get("/api/direct-inconnu")).headers["x-frame-options"] == "DENY"
    lancer(scenario())


def test_tuile_demandee_une_seule_fois(tmp_path, monkeypatch):
    demandes = []

    async def demander(request, chemin):
        demandes.append(chemin)
        return b"png"
    monkeypatch.setattr(ecran, "_demander", demander)

    async def scenario():
        async with console(tmp_path) as c:
            for _ in range(3):
                r = await c.get("/api/ecran/tuiles/14/8300/5600.png")
                assert r.content == b"png" and r.headers["content-type"] == "image/png"
            assert demandes == ["/tuiles/14/8300/5600.png"]
    lancer(scenario())


def test_empreinte_comme_le_bateau(tmp_path):
    """Meme calcul que tableau_bord.c : valeur obtenue avec le programme du bateau pour des
    fichiers qui contiennent leur propre nom."""
    assert ecran.dossier() is not None
    for nom in ecran.FICHIERS:
        (tmp_path / nom).write_bytes(nom.encode())
    assert ecran.empreinte(tmp_path) == "69aeb69e5c7b07af"
