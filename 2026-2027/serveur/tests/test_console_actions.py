import asyncio
import dataclasses
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import uvicorn

from hydro_serveur.collecteur import maintenant_ms
from hydro_serveur.config import charger_console
from hydro_serveur.console import acces, actions, base_console
from hydro_serveur.console.app import creer_app
from hydro_serveur.local import Commandes, adresse_reelle, ouvrir_serveur
from hydro_serveur.simulateur import Simulateur

EXEMPLE = Path(__file__).parent.parent / "serveur.conf.exemple"
ORIGINE = "http://localhost:8081"
LOCAL = "tcp:127.0.0.1:0"
TAILSCALE = "alex@exemple.org"


def lancer(coro, delai=15.0):
    async def borne():
        return await asyncio.wait_for(coro, delai)
    return asyncio.run(borne())


async def attendre(condition, delai=3.0):
    fin = asyncio.get_running_loop().time() + delai
    while not condition():
        assert asyncio.get_running_loop().time() < fin, "condition jamais vraie"
        await asyncio.sleep(0.01)


def _config(tmp_path):
    texte = EXEMPLE.read_text(encoding="utf-8").split("\n[console]")[0].replace(
        "/var/lib/hydro-serveur", tmp_path.as_posix())
    p = tmp_path / "s.conf"
    p.write_text(texte + f"\n[console]\norigine = {ORIGINE}\n", encoding="utf-8")
    return charger_console(p)


class FauxCollecteur:
    """De vraies Commandes qui notent chaque requete recue et repondent `reponse`."""

    def __init__(self, reponse=None, attente=0.0):
        self.recues: list[dict] = []
        self.reponse = {} if reponse is None else reponse
        self.attente = attente

    async def _gerer(self, req):
        self.recues.append(req)
        await asyncio.sleep(self.attente)
        if self.reponse is Exception:
            raise ValueError("refuse")
        return self.reponse

    async def __aenter__(self):
        noms = ["etat", "direct_public", "suivi_permanent", "sorties", "sortie_publier",
                "sortie_modifier", "fichiers", "dater"]
        self._srv = await ouvrir_serveur(LOCAL, Commandes({n: self._gerer for n in noms}).servir)
        self.adresse = adresse_reelle(self._srv, LOCAL)
        return self

    async def __aexit__(self, *_):
        self._srv.close()
        await self._srv.wait_closed()


@asynccontextmanager
async def bateau(nom=None):
    sim = Simulateur([], nom=nom)
    port = await sim.demarrer(lecture=False)
    try:
        yield sim, f"http://127.0.0.1:{port}"
    finally:
        await sim.arreter()


class Console:
    def __init__(self, url, jeton, app, cfgc):
        self.url, self.jeton, self.app, self.cfgc = url, jeton, app, cfgc

    async def post(self, chemin, json=None, content=None):
        entetes = {"Authorization": f"Bearer {self.jeton}", "Host": "localhost",
                   "Origin": self.cfgc.origine, "Tailscale-User-Login": TAILSCALE}
        async with httpx.AsyncClient(timeout=10) as c:
            return await c.post(self.url + chemin, json=json, content=content, headers=entetes)

    async def get(self, chemin):
        entetes = {"Authorization": f"Bearer {self.jeton}", "Host": "localhost"}
        async with httpx.AsyncClient(timeout=10) as c:
            return await c.get(self.url + chemin, headers=entetes)


@asynccontextmanager
async def console(tmp_path, adresse_commandes="tcp:127.0.0.1:1", url_bateau=None, prets=(),
                  hote_bateau=None):
    cfg, cfgc = _config(tmp_path)
    cfgc = dataclasses.replace(cfgc, messages_prets=prets)
    cfg = dataclasses.replace(cfg, adresse_commandes=adresse_commandes, hote_bateau=hote_bateau)
    if url_bateau:
        cfgc = dataclasses.replace(cfgc, url_bateau=url_bateau)
    conn = base_console.ouvrir(cfgc.dossier_console / "console.db")
    jeton = acces.ouvrir_session(conn, acces.creer_membre(conn, "Lea", maintenant_ms()),
                                 maintenant_ms())
    conn.close()
    app = creer_app(cfg, cfgc, demarrer_direct=False)
    serveur = uvicorn.Server(uvicorn.Config(
        app, host="127.0.0.1", port=0, lifespan="on", log_level="warning",
        timeout_graceful_shutdown=2))
    tache = asyncio.create_task(serveur.serve())
    try:
        await attendre(lambda: serveur.started or tache.done())
        assert serveur.started
        port = serveur.servers[0].sockets[0].getsockname()[1]
        yield Console(f"http://127.0.0.1:{port}", jeton, app, cfgc)
    finally:
        serveur.should_exit = True
        await asyncio.wait_for(tache, 5)


def _journal(c):
    return base_console.journal(c.app.state.console_db)


def _messages(c):
    return [dict(l) for l in c.app.state.console_db.execute("SELECT * FROM messages ORDER BY id")]


def test_message_au_pilote(tmp_path):
    async def scenario():
        async with bateau() as (sim, url):
            async with console(tmp_path, url_bateau=url) as c:
                r = await c.post("/api/message", json={"texte": "Rentre au port"})
                assert r.status_code == 200 and r.json() == {"statut": 200}
                assert sim.messages == ["Rentre au port"]
                [m] = _messages(c)
                assert (m["membre"], m["texte"], m["statut"], m["erreur"]) == (
                    "Lea", "Rentre au port", "200", None)
                [j] = _journal(c)
                assert (j["membre"], j["tailscale"], j["action"]) == ("Lea", TAILSCALE, "message")
                assert j["detail"] == {"texte": "Rentre au port", "octets": 14, "ok": True}
                r = await c.get("/api/messages")
                assert [x["texte"] for x in r.json()] == ["Rentre au port"]
    lancer(scenario())


def test_messages_100_derniers_plus_recent_d_abord(tmp_path):
    async def scenario():
        async with console(tmp_path) as c:
            conn = c.app.state.console_db
            with conn:
                conn.executemany(
                    "INSERT INTO messages (ts, membre, texte, statut) VALUES (?, 'x', ?, '200')",
                    [(i, f"m{i}") for i in range(120)])
            r = await c.get("/api/messages")
            textes = [m["texte"] for m in r.json()]
            assert len(textes) == 100 and textes[0] == "m119" and textes[-1] == "m20"
    lancer(scenario())


def test_messages_prets(tmp_path):
    async def scenario():
        async with console(tmp_path, prets=("Ralentis", "Tout va bien ?")) as c:
            r = await c.get("/api/messages/prets")
            assert r.json() == ["Ralentis", "Tout va bien ?"]
    lancer(scenario())


def test_message_300_octets(tmp_path):
    async def scenario():
        async with bateau() as (sim, url):
            async with console(tmp_path, url_bateau=url) as c:
                ok = "a" * 300
                assert (await c.post("/api/message", json={"texte": ok})).status_code == 200
                for trop in ("a" * 301, "é" * 151):   # 301 et 302 octets
                    r = await c.post("/api/message", json={"texte": trop})
                    assert r.status_code == 400 and "erreur" in r.json()
                for mauvais in ({"texte": ""}, {"texte": "  "}, {"texte": 5}, {}, {"texte": None}):
                    assert (await c.post("/api/message", json=mauvais)).status_code == 400
                assert (await c.post("/api/message", content=b"pas du json")).status_code == 400
                assert (await c.post("/api/message", content=b"[1]")).status_code == 400
                assert sim.messages == [ok]
                assert len(_messages(c)) == 1
        (tmp_path / "b").mkdir()
        async with bateau() as (sim, url):
            async with console(tmp_path / "b", url_bateau=url) as c:
                r = await c.post("/api/message", json={"texte": "é" * 150})   # 300 octets
                assert r.status_code == 200 and sim.messages == ["é" * 150]
    lancer(scenario())


def test_priorite(tmp_path):
    async def scenario():
        async with bateau() as (sim, url):
            async with console(tmp_path, url_bateau=url) as c:
                r = await c.post("/api/reseau", json={"priorite": "4g"})
                assert r.status_code == 200 and r.json() == {"statut": 200}
                assert sim.priorites == ["4g"]
                for mauvais in ({"priorite": "5g"}, {"priorite": 4}, {}):
                    assert (await c.post("/api/reseau", json=mauvais)).status_code == 400
                assert sim.priorites == ["4g"]
                [j] = _journal(c)
                assert (j["action"], j["detail"], j["membre"]) == (
                    "reseau", {"priorite": "4g", "ok": True}, "Lea")
    lancer(scenario())


def test_bateau_injoignable(tmp_path):
    async def scenario():
        async with console(tmp_path, url_bateau="http://127.0.0.1:1") as c:
            r = await c.post("/api/message", json={"texte": "Ralentis"})
            assert r.status_code == 502
            [m] = _messages(c)
            assert (m["texte"], m["statut"]) == ("Ralentis", "injoignable") and m["erreur"]
            r = await c.post("/api/reseau", json={"priorite": "wifi"})
            assert r.status_code == 502
            j = _journal(c)
            assert [x["action"] for x in j] == ["reseau", "message"]
            # le journal garde l'issue : l'ordre n'est pas passe
            assert all(x["detail"]["erreur"].startswith("bateau injoignable") for x in j)
            assert all("ok" not in x["detail"] for x in j)
    lancer(scenario())


def test_bateau_refuse(tmp_path, monkeypatch):
    """Reponse non 2xx du bateau : 502, statut du bateau garde dans le message."""
    async def scenario():
        async with bateau() as (sim, url):
            sim_post = sim._repondre

            async def refuse(ecrivain, statut):
                await sim_post(ecrivain, "403 Forbidden" if statut == "200 OK" else statut)
            monkeypatch.setattr(sim, "_repondre", refuse)
            async with console(tmp_path, url_bateau=url) as c:
                r = await c.post("/api/message", json={"texte": "Salut"})
                assert r.status_code == 502
                [m] = _messages(c)
                assert m["statut"] == "403" and "403" in m["erreur"]
    lancer(scenario())


def test_commandes_relayees(tmp_path):
    async def scenario():
        async with FauxCollecteur({"x": 1}) as faux:
            async with console(tmp_path, adresse_commandes=faux.adresse) as c:
                for chemin in ("/api/etat", "/api/sorties", "/api/fichiers"):
                    r = await c.get(chemin)
                    assert r.status_code == 200 and r.json() == {"ok": True, "x": 1}
                cas = [
                    ("/api/direct_public", {"allume": True}),
                    ("/api/suivi_permanent", {"allume": False}),
                    ("/api/sorties/publier", {"id": 3, "publiee": True}),
                    ("/api/sorties/modifier", {"id": 3, "nom": "Essai", "debut_ms": 10, "fin_ms": 20}),
                    ("/api/sorties/modifier", {"id": 4}),
                    ("/api/fichiers/dater", {"fichier": 7, "debut_ms": 99}),
                ]
                for chemin, corps in cas:
                    r = await c.post(chemin, json=corps)
                    assert r.status_code == 200, (chemin, r.text)
                assert faux.recues == [
                    {"cmd": "etat"}, {"cmd": "sorties"}, {"cmd": "fichiers"},
                    {"cmd": "direct_public", "allume": True},
                    {"cmd": "suivi_permanent", "allume": False},
                    {"cmd": "sortie_publier", "id": 3, "publiee": True},
                    {"cmd": "sortie_modifier", "id": 3, "nom": "Essai", "debut_ms": 10, "fin_ms": 20},
                    {"cmd": "sortie_modifier", "id": 4},
                    {"cmd": "dater", "fichier": 7, "debut_ms": 99},
                ]
    lancer(scenario())


def test_corps_invalides_et_liste_blanche(tmp_path):
    async def scenario():
        async with FauxCollecteur() as faux:
            async with console(tmp_path, adresse_commandes=faux.adresse) as c:
                for chemin, corps in [
                        ("/api/direct_public", {"allume": "oui"}),
                        ("/api/direct_public", {}),
                        ("/api/sorties/publier", {"id": "3", "publiee": True}),
                        ("/api/sorties/publier", {"id": True, "publiee": True}),
                        ("/api/sorties/modifier", {"id": 1, "nom": 5}),
                        ("/api/sorties/modifier", {"id": 1, "debut_ms": 1.5}),
                        ("/api/fichiers/dater", {"fichier": 1})]:
                    r = await c.post(chemin, json=corps)
                    assert r.status_code == 400 and "erreur" in r.json(), (chemin, corps)
                assert (await c.post("/api/suivi_permanent", content=b"{")).status_code == 400
                assert faux.recues == []
                # champs inconnus jamais relayes (pas de "cmd" detourne)
                r = await c.post("/api/direct_public", json={"allume": True, "cmd": "importer", "z": 1})
                assert r.status_code == 200
                assert faux.recues == [{"cmd": "direct_public", "allume": True}]
    lancer(scenario())


def test_collecteur_refuse(tmp_path):
    async def scenario():
        async with FauxCollecteur(Exception) as faux:
            async with console(tmp_path, adresse_commandes=faux.adresse) as c:
                r = await c.post("/api/sorties/publier", json={"id": 1, "publiee": True})
                assert r.status_code == 400 and r.json() == {"erreur": "refuse"}
                [j] = _journal(c)
                assert j["detail"] == {"id": 1, "publiee": True, "erreur": "refuse"}
    lancer(scenario())


def test_collecteur_injoignable(tmp_path):
    async def scenario():
        async with console(tmp_path, adresse_commandes="tcp:127.0.0.1:1") as c:
            for r in (await c.get("/api/etat"), await c.get("/api/sorties"),
                      await c.post("/api/direct_public", json={"allume": True})):
                assert r.status_code == 503
                assert r.json() == {"erreur": "collecteur injoignable"}
            [j] = _journal(c)
            assert (j["action"], j["detail"]) == (
                "direct_public", {"allume": True, "erreur": "collecteur injoignable"})
    lancer(scenario())


def test_ecritures_journalisees(tmp_path):
    async def scenario():
        async with FauxCollecteur() as faux, bateau() as (sim, url):
            async with console(tmp_path, adresse_commandes=faux.adresse, url_bateau=url) as c:
                await c.post("/api/direct_public", json={"allume": True})
                await c.post("/api/suivi_permanent", json={"allume": True})
                await c.post("/api/sorties/publier", json={"id": 1, "publiee": False})
                await c.post("/api/sorties/modifier", json={"id": 1, "nom": "N"})
                await c.post("/api/fichiers/dater", json={"fichier": 2, "debut_ms": 5})
                await c.post("/api/message", json={"texte": "Hop"})
                await c.post("/api/reseau", json={"priorite": "wifi"})
                await c.get("/api/etat")   # une lecture n'est pas journalisee
                j = list(reversed(_journal(c)))
                assert [x["action"] for x in j] == [
                    "direct_public", "suivi_permanent", "sortie_publier", "sortie_modifier",
                    "dater", "message", "reseau"]
                assert all(x["membre"] == "Lea" and x["tailscale"] == TAILSCALE for x in j)
                assert j[0]["detail"] == {"allume": True, "ok": True}
                assert j[3]["detail"] == {"id": 1, "nom": "N", "ok": True}
                assert all(x["detail"]["ok"] is True for x in j)
    lancer(scenario())


def test_session_et_origine_exigees(tmp_path):
    async def scenario():
        async with console(tmp_path) as c:
            async with httpx.AsyncClient(timeout=5) as h:
                r = await h.get(c.url + "/api/etat", headers={"Host": "localhost"})
                assert r.status_code == 401
                r = await h.post(c.url + "/api/message", json={"texte": "x"}, headers={
                    "Host": "localhost", "Authorization": f"Bearer {c.jeton}",
                    "Origin": "http://autre.exemple"})
                assert r.status_code == 403
    lancer(scenario())


def test_commandes_longues(tmp_path, monkeypatch):
    """dater relit l'archive, publier et modifier une sortie recalculent public.db : ces
    commandes ont le delai d'un import, les autres le delai court."""
    monkeypatch.setattr(actions, "DELAI_S", 0.2)
    monkeypatch.setattr(actions, "DELAI_IMPORT_S", 5.0)

    async def scenario():
        async with FauxCollecteur(attente=0.5) as faux:
            async with console(tmp_path, adresse_commandes=faux.adresse) as c:
                for chemin, corps in [
                        ("/api/fichiers/dater", {"fichier": 7, "debut_ms": 99}),
                        ("/api/sorties/publier", {"id": 3, "publiee": True}),
                        ("/api/sorties/modifier", {"id": 3, "nom": "Essai"})]:
                    r = await c.post(chemin, json=corps)
                    assert r.status_code == 200, (chemin, r.text)
                r = await c.post("/api/direct_public", json={"allume": True})
                assert r.status_code == 503
                assert (await c.get("/api/etat")).status_code == 503
    lancer(scenario())


def test_corps_limite_a_64_ko(tmp_path):
    """Corps des requetes JSON : 64 Ko au plus, annonces (Content-Length) ou non (envoi
    par morceaux), routes sans session comprises. Les envois de fichiers ont leurs limites."""
    async def morceaux(n):
        for _ in range(n):
            yield b"x" * 1024

    async def scenario():
        async with FauxCollecteur() as faux:
            async with console(tmp_path, adresse_commandes=faux.adresse) as c:
                entetes = {"Authorization": f"Bearer {c.jeton}", "Host": "localhost",
                           "Origin": c.cfgc.origine}
                gros = b'{"allume": true, "x": "' + b"a" * 70_000 + b'"}'
                async with httpx.AsyncClient(timeout=10) as h:
                    for chemin in ("/api/direct_public", "/api/acces/connexion/debut",
                                   "/api/acces/inscription/debut"):
                        r = await h.post(c.url + chemin, content=gros, headers=entetes)
                        assert r.status_code == 413, chemin
                        r = await h.post(c.url + chemin, content=morceaux(65), headers=entetes)
                        assert r.status_code == 413, chemin
                    assert faux.recues == []
                    # juste sous la limite, et par morceaux : servi normalement
                    corps = b'{"allume": true, "x": "' + b"a" * 65_000 + b'"}'
                    r = await h.post(c.url + "/api/direct_public", content=corps, headers=entetes)
                    assert r.status_code == 200
                    r = await h.post(c.url + "/api/direct_public", headers=entetes,
                                     content=_un_morceau(b'{"allume": false}'))
                    assert r.status_code == 200
                    assert faux.recues == [{"cmd": "direct_public", "allume": True},
                                           {"cmd": "direct_public", "allume": False}]
                    # un envoi de fichier n'est pas borne a 64 Ko
                    r = await h.put(c.url + "/api/imports/b.jsonl", headers=entetes,
                                    content=b"{}\n" * 40_000)
                    assert r.status_code != 413
    lancer(scenario())


async def _un_morceau(donnees):
    yield donnees


def test_message_avec_le_nom_du_bateau(tmp_path):
    """Derriere `tailscale serve`, le bateau ne repond qu'a son nom (en-tete Host)."""
    async def scenario():
        async with bateau(nom="hydro-mebc.exemple.ts.net") as (sim, url):
            async with console(tmp_path, url_bateau=url,
                               hote_bateau="hydro-mebc.exemple.ts.net") as c:
                r = await c.post("/api/message", json={"texte": "Cap au port"})
                assert r.status_code == 200 and r.json() == {"statut": 200}
                assert sim.messages == ["Cap au port"]
    lancer(scenario())
