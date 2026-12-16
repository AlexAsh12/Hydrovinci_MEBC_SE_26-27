"""Site public : ferme par defaut, aucune donnee d'energie, bornes des sorties, limites."""
import asyncio
import gzip
import json
import threading
from contextlib import asynccontextmanager, closing
from pathlib import Path

import httpx
import pytest
from starlette.requests import Request
from starlette.responses import FileResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from hydro_serveur import pmtiles, public
from hydro_serveur.config import ErreurConfig, charger_site
from hydro_serveur.local import Canal, adresse_reelle, ouvrir_serveur
from hydro_serveur.site import direct as mod_direct, rejeu
from hydro_serveur.site.__main__ import creer_serveur
from hydro_serveur.site.app import creer_app
from hydro_serveur.site.direct import DirectPublic, partie
from hydro_serveur.site.lectures import A_LA_FOIS, EN_ATTENTE_MAX, Lectures, Occupe
from hydro_serveur.site.limites import VISITEURS_MAX, Limites

EXEMPLE = Path(__file__).parent.parent / "serveur.conf.exemple"
LOCAL = "tcp:127.0.0.1:0"
ENERGIE = ("soc", "tension", "courant", "restant", "cellules", "mv", "ma", "mw", "bms", "power")
DEBUT, FIN = 1_000_000_000, 1_000_400_000          # sortie publiee, 400 s


def lancer(coro, delai=10.0):
    async def borne():
        return await asyncio.wait_for(coro, delai)
    return asyncio.run(borne())


async def attendre(condition, delai=3.0):
    fin = asyncio.get_running_loop().time() + delai
    while not condition():
        assert asyncio.get_running_loop().time() < fin, "condition jamais vraie"
        await asyncio.sleep(0.01)


def _config(tmp_path, adresse_public="tcp:127.0.0.1:9", **site):
    texte = EXEMPLE.read_text(encoding="utf-8")
    texte = texte.replace("/var/lib/hydro-serveur", tmp_path.as_posix())
    texte = texte.replace("unix:/run/hydro-serveur/public.sock", adresse_public)
    texte += "".join(f"\n{k} = {v}" for k, v in site.items()) + "\n"
    p = tmp_path / "s.conf"
    p.write_text(texte, encoding="utf-8")
    return charger_site(p)


def _base(tmp_path):
    """public.db : une sortie publiee, et des mesures juste avant et juste apres elle."""
    cfg, cfgs = _config(tmp_path)
    with closing(public.ouvrir_public(cfg.base_publique)) as conn, conn:
        evs = []
        for k in range(-10, 411):
            ts = DEBUT + k * 1000
            evs.append({"t": "gps", "ts": ts, "lat": 43.73 + k * 1e-5, "lon": 7.43, "cap": 10.0})
            evs.append({"t": "vitesse", "ts": ts, "ms": 4.0})
            evs.append({"t": "batteries", "ts": ts, "liste": [{"nom": "Batterie 1", "c": 30.5}],
                        "max": 30.5})
        evs += [{"t": "imu", "ts": DEBUT + k * 100, "roulis": k % 50, "tangage": 3, "cap": 9000}
                for k in range(4000)]
        public.inserer_public(conn, evs)
        conn.execute("INSERT INTO sorties VALUES (7, ?, ?, 'Essai', 1234.5, 5.1)", (DEBUT, FIN))
    return cfg, cfgs


def _client(tmp_path, **kw):
    return TestClient(creer_app(*_base(tmp_path), **kw))


# --- rejeu -------------------------------------------------------------------------------

def test_sorties(tmp_path):
    with _client(tmp_path) as c:
        r = c.get("/api/sorties")
        assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
        assert r.json() == [{"id": 7, "nom": "Essai", "debut_ms": DEBUT, "fin_ms": FIN,
                             "distance_m": 1234.5, "vmax_ms": 5.1, "lieu": "Monaco"}]


def test_sortie_et_tranches_dans_les_bornes(tmp_path):
    with _client(tmp_path) as c:
        s = c.get("/api/sorties/7").json()
        assert s["tranche_ms"] == rejeu.TRANCHE_MS
        assert s["trace"][0][0] == DEBUT and s["trace"][-1][0] == FIN
        un, deux = (c.get(f"/api/sorties/7/tranches/{n}").json() for n in (0, 1))
        for nom in ("gps", "vitesse", "batteries"):
            assert un[nom]["ts"][0] == DEBUT, nom
            assert DEBUT + rejeu.TRANCHE_MS <= deux[nom]["ts"][0] and deux[nom]["ts"][-1] <= FIN, nom
        assert all(len(v) == len(un["imu"]["ts"]) for v in un["imu"].values())
        assert 1400 < len(un["imu"]["ts"]) <= 1500                 # 10 Hz ramenes a 5 Hz
        assert un["batteries"]["liste"][0] == [{"nom": "Batterie 1", "c": 30.5}]
        for url in ("/api/sorties/8", "/api/sorties/8/tranches/0", "/api/sorties/7/tranches/2",
                    "/api/sorties/7/tranches/99999999999999999999999", "/api/sorties/-7",
                    "/api/sorties/99999999999999999999999", "/api/sorties/x",
                    "/api/sorties/" + "9" * 5000, "/api/sorties/7/tranches/x"):
            assert c.get(url).status_code == 404, url


def test_sortie_retiree_en_cours_de_rejeu(tmp_path):
    with _client(tmp_path) as c:
        assert c.get("/api/sorties/7/tranches/0").status_code == 200
        with closing(public.ouvrir_public(_config(tmp_path)[0].base_publique)) as conn, conn:
            conn.execute("DELETE FROM sorties")
        assert c.get("/api/sorties/7/tranches/1").status_code == 404
        assert c.get("/api/sorties").json() == []


def test_trace_coupee_aux_trous_et_allegee(tmp_path):
    cfg, _ = _config(tmp_path)
    with closing(public.ouvrir_public(cfg.base_publique)) as conn, conn:
        public.inserer_public(conn, [{"t": "gps", "ts": t * 1000, "lat": 1.0, "lon": 2.0}
                                     for t in (*range(5000), *range(6000, 6003))])
    points = rejeu.trace_direct(cfg.base_publique, 0)
    assert points[0] == [0, 1.0, 2.0] and points[-1][0] == 6_002_000
    assert points.count(None) == 1 and len(points) < rejeu.TRACE_POINTS + 10
    i = points.index(None)
    assert points[i + 1][0] == 6_000_000


def test_base_absente(tmp_path):
    with TestClient(creer_app(*_config(tmp_path))) as c:
        assert c.get("/api/sorties").status_code == 503
        assert c.get("/api/trace").json() == []


def test_lieu():
    assert rejeu.lieu(45.8, 9.07) == "Lac de Côme"
    assert rejeu.lieu(0, 0) is None and rejeu.lieu(None, 7.4) is None


# --- direct ------------------------------------------------------------------------------

def test_partie_champs_nommes_seulement():
    """Meme si le collecteur laissait passer autre chose, rien d'inconnu ne sort."""
    piege = {c: 12 for c in ENERGIE}
    assert partie({"t": "gps", "ts": 1, "lat": 43.7, "lon": 7.4, "cap": 5, "alt": 3, **piege}) == (
        "gps", {"ts": 1, "lat": 43.7, "lon": 7.4, "cap": 5})
    assert partie({"t": "imu", "ts": 1, "roulis": 4, "cap": "x", **piege}) == (
        "imu", {"ts": 1, "roulis": 4})
    assert partie({"t": "batteries", "ts": 1, "liste": [{"nom": "B", "c": 20, **piege}, 3,
                                                        {"nom": "C", "c": None}], **piege}) == (
        "batteries", {"ts": 1, "liste": [{"nom": "B", "c": 20}], "max": 20})
    assert partie({"t": "liaison", "ts": 1, "connecte": True, "reseau": "4g"}) == (
        "liaison", {"connecte": True})
    for t in ("bms", "power", "temp", "message", "reseau", "sim", "sorties", None, ["gps"]):
        assert partie({"t": t, "ts": 1, "lat": 1, "lon": 1, "ms": 1, **piege}) is None
    assert partie({"t": "gps", "ts": 1, "lat": float("nan"), "lon": 7}) is None
    assert partie({"t": "gps", "ts": None, "lat": 1, "lon": 7}) is None
    assert partie({"t": "batteries", "ts": 1, "liste": []}) is None


class FauxCollecteur:
    """Un vrai Canal (flux public) sur un port local."""

    def __init__(self):
        self.canal = Canal()
        self.adresse = LOCAL
        self._ecrivains = []

    async def _client(self, reader, writer):
        self._ecrivains.append(writer)
        await self.canal.servir(reader, writer)

    async def ouvrir(self):
        self._srv = await ouvrir_serveur(self.adresse, self._client)
        self.adresse = adresse_reelle(self._srv, self.adresse)

    def couper(self):
        self._srv.close()
        for w in self._ecrivains:
            w.transport.abort()
        self._ecrivains.clear()

    async def __aenter__(self):
        await self.ouvrir()
        return self

    async def __aexit__(self, *_):
        self.couper()
        await self._srv.wait_closed()


@asynccontextmanager
async def direct_en_marche(faux):
    direct = DirectPublic(faux.adresse, lambda: 5000)
    tache = asyncio.create_task(direct.tourner())
    try:
        await attendre(lambda: faux.canal.abonnes == 1)
        yield direct
    finally:
        tache.cancel()
        await asyncio.gather(tache, return_exceptions=True)


async def _suivant(file, delai=2.0):
    ligne = await asyncio.wait_for(file.get(), delai)
    return None if ligne is None else json.loads(ligne.removeprefix(b"data: "))


GPS = {"t": "gps", "ts": 4000, "lat": 43.7, "lon": 7.4}
ALLUME = {"t": "direct", "ts": 3000, "allume": True, "depuis_ms": 1000}
ETEINT = {"t": "direct", "ts": 4500, "allume": False}


def test_direct_ferme_tant_que_rien_n_est_annonce():
    """Une position recue sans annonce "allume" (collecteur defaillant) n'est pas montree."""
    async def scenario():
        async with FauxCollecteur() as faux, direct_en_marche(faux) as direct:
            faux.canal.publier(GPS)
            await attendre(lambda: direct._etat)
            file = direct.abonner()
            assert await _suivant(file) == {"direct": False}
            assert file.empty() and not direct.allume
            faux.canal.publier(ALLUME)
            assert await _suivant(file) == {
                "direct": True, "maintenant": 5000, "depuis": 1000,
                "gps": {"ts": 4000, "lat": 43.7, "lon": 7.4}}
    lancer(scenario())


def test_direct_regroupe_et_n_envoie_que_ce_qui_change():
    async def scenario():
        async with FauxCollecteur() as faux, direct_en_marche(faux) as direct:
            faux.canal.publier(ALLUME)
            faux.canal.publier(GPS)
            await attendre(lambda: direct.allume and direct._etat)
            await asyncio.sleep(mod_direct.PERIODE_S * 1.5)
            file = direct.abonner()
            assert "gps" in await _suivant(file)
            for k in range(30):
                faux.canal.publier({"t": "vitesse", "ts": 4000 + k, "ms": k})
            recus = [await _suivant(file)]
            while recus[-1]["vitesse"]["ms"] != 29:
                recus.append(await _suivant(file))
            assert len(recus) <= 3 and all("gps" not in r for r in recus)
    lancer(scenario())


def test_extinction_vide_l_etat_et_les_files():
    async def scenario():
        async with FauxCollecteur() as faux, direct_en_marche(faux) as direct:
            faux.canal.publier(ALLUME)
            faux.canal.publier(GPS)
            await attendre(lambda: direct.allume and direct._etat)
            file = direct.abonner()
            file.put_nowait(b"data: {\"gps\":1}\n\n")          # position en attente d'envoi
            faux.canal.publier(ETEINT)
            await attendre(lambda: not direct.allume)
            assert await _suivant(file) == {"direct": False}
            assert file.empty() and not direct._etat
            assert await _suivant(direct.abonner()) == {"direct": False}
            await asyncio.sleep(mod_direct.PERIODE_S * 1.5)
            assert file.empty()
    lancer(scenario())


def test_collecteur_perdu_puis_revenu(monkeypatch):
    monkeypatch.setattr(mod_direct, "ATTENTE_MIN_S", 0.05)

    async def scenario():
        async with FauxCollecteur() as faux, direct_en_marche(faux) as direct:
            faux.canal.publier(ALLUME)
            faux.canal.publier(GPS)
            await attendre(lambda: direct.allume and direct._etat)
            file = direct.abonner()
            await _suivant(file)
            faux.couper()
            while (await _suivant(file))["direct"]:
                pass
            assert not direct.allume and not direct._etat
            await faux.ouvrir()
            await attendre(lambda: direct.allume)              # photo renvoyee par le collecteur
    lancer(scenario())


def test_visiteur_lent_coupe_sans_gener_les_autres():
    async def scenario():
        direct = DirectPublic(LOCAL, lambda: 1)
        lent, normal = direct.abonner(), direct.abonner()
        for _ in range(mod_direct.TAILLE_FILE + 1):
            while not normal.empty():
                normal.get_nowait()
            direct._diffuser(b"data: {}\n\n")
        assert lent.get_nowait() is None and direct.abonnes == 1
    lancer(scenario())


def test_de_bout_en_bout(tmp_path):
    """Vrai serveur : flux, trace, places rendues, arret sans attendre les flux ouverts."""
    async def scenario():
        async with FauxCollecteur() as faux:
            _base(tmp_path)
            cfg, cfgs = _config(tmp_path, faux.adresse, port=1)
            app = creer_app(cfg, cfgs)
            serveur = creer_serveur(app, cfgs)
            serveur.config.port = 0
            tache = asyncio.create_task(serveur.serve())
            await attendre(lambda: serveur.started, 5)
            port = serveur.servers[0].sockets[0].getsockname()[1]
            async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=5) as c:
                assert (await c.get("/api/trace")).json() == []
                faux.canal.publier({**ALLUME, "depuis_ms": DEBUT})
                faux.canal.publier(GPS)
                await attendre(lambda: app.state.direct.allume)
                trace = (await c.get("/api/trace")).json()
                assert trace[0][0] == DEBUT                      # rien d'avant le direct
                async with c.stream("GET", "/api/direct") as r:
                    assert r.headers["content-type"].startswith("text/event-stream")
                    assert "content-encoding" not in r.headers
                    async for ligne in r.aiter_lines():
                        if ligne.startswith("data: "):
                            assert json.loads(ligne[6:])["direct"] is True
                            break
                    assert app.state.limites._flux == {"inconnu": 1}
                await attendre(lambda: app.state.limites._flux == {})
                async with c.stream("GET", "/api/direct") as r:
                    serveur._finir_flux()
                    serveur.should_exit = True
                    async for _ in r.aiter_lines():
                        pass
            await asyncio.wait_for(tache, 5)
    lancer(scenario(), 20)


# --- limites -----------------------------------------------------------------------------

def _requete(valeur, entete="x-forwarded-for"):
    return Request({"type": "http", "method": "GET", "path": "/", "headers":
                    [(entete.encode(), v.encode()) for v in valeur]})


def test_adresse_du_visiteur():
    lim = Limites("X-Forwarded-For")
    assert lim.visiteur(_requete(["1.2.3.4"])) == "1.2.3.4"
    # le visiteur peut ecrire le debut de l'en-tete, pas la fin
    assert lim.visiteur(_requete(["9.9.9.9, 1.2.3.4"])) == "1.2.3.4"
    assert lim.visiteur(_requete(["9.9.9.9", "1.2.3.4"])) == "1.2.3.4"
    assert lim.visiteur(_requete(["2001:db8:1:2:aaaa::1"])) == "2001:db8:1::/56"
    assert lim.visiteur(_requete(["::ffff:1.2.3.4"])) == "1.2.3.4"
    assert lim.visiteur(_requete(["n'importe quoi"])) == lim.visiteur(_requete([])) == "inconnu"


def test_seaux():
    t = [0.0]
    lim = Limites("X", rafale=3, debit=1.0, horloge=lambda: t[0])
    assert [lim.requete("a") for _ in range(4)] == [0, 0, 0, 1]
    assert lim.requete("b") == 0                                # un autre visiteur passe
    t[0] = 2.0
    assert [lim.requete("a") for _ in range(3)] == [0, 0, 1]


def test_memoire_des_visiteurs_bornee():
    t = [0.0]
    lim = Limites("X", horloge=lambda: t[0])
    for k in range(VISITEURS_MAX * 2):
        t[0] += 0.03
        lim.requete(str(k))
    assert lim.visiteurs <= VISITEURS_MAX


def test_flux_par_visiteur_et_au_total():
    lim = Limites("X", flux_visiteur=2, flux_total=3)
    assert [lim.ouvrir_flux("a") for _ in range(3)] == [True, True, False]
    assert [lim.ouvrir_flux("b") for _ in range(2)] == [True, False]
    lim.fermer_flux("a")
    assert lim.ouvrir_flux("b")


def test_trop_de_demandes(tmp_path):
    with _client(tmp_path, limites=Limites("X-Forwarded-For", rafale=2, debit=0.1)) as c:
        a, b = {"X-Forwarded-For": "1.1.1.1"}, {"X-Forwarded-For": "2.2.2.2"}
        assert [c.get("/api/sorties", headers=a).status_code for _ in range(3)] == [200, 200, 429]
        r = c.get("/api/sorties", headers=a)
        assert int(r.headers["retry-after"]) >= 1 and "content-security-policy" in r.headers
        assert c.get("/api/sorties", headers=b).status_code == 200
        assert c.get("/", headers=a).status_code == 200         # les pages ne comptent pas


def test_reponses_simultanees_par_visiteur():
    lim = Limites("X", reponses=2)
    assert [lim.entrer("a") for _ in range(3)] == [True, True, False]
    assert lim.entrer("b")
    lim.sortir("a")
    assert lim.entrer("a")


def test_direct_hors_du_debit_total():
    lim = Limites("X", horloge=lambda: 0.0)
    lim._total.jetons = 0
    assert lim.requete("a") > 0 and lim.requete("a", total=False) == 0


def test_lecteurs_lents_comptes_jusqu_au_bout(tmp_path):
    """Un visiteur qui ne lit pas ses reponses n'occupe que ses propres places."""
    (tmp_path / "gros.bin").write_bytes(bytes(8_000_000))

    async def scenario():
        app = creer_app(*_base(tmp_path), limites=Limites("X-Forwarded-For", reponses=4))
        app.router.routes.insert(0, Route("/gros", lambda _: FileResponse(tmp_path / "gros.bin")))
        serveur = creer_serveur(app, _config(tmp_path)[1])
        serveur.config.port = 0
        tache = asyncio.create_task(serveur.serve())
        await attendre(lambda: serveur.started, 5)
        port = serveur.servers[0].sockets[0].getsockname()[1]
        ouvertes = []
        for _ in range(4):
            _, w = cnx = await asyncio.open_connection("127.0.0.1", port, limit=1000)
            ouvertes.append(cnx)
            w.write("GET /gros HTTP/1.1\r\nHost: x\r\nX-Forwarded-For: 1.1.1.1\r\n\r\n"
                    .encode())
        await attendre(lambda: app.state.limites._reponses == {"1.1.1.1": 4})
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=5) as c:
            r = await c.get("/", headers={"X-Forwarded-For": "1.1.1.1"})
            assert r.status_code == 429 and r.headers["retry-after"] == "1"
            assert (await c.get("/", headers={"X-Forwarded-For": "2.2.2.2"})).status_code == 200
        for _, w in ouvertes:
            w.transport.abort()
        await attendre(lambda: app.state.limites._reponses == {})
        serveur.should_exit = True
        await asyncio.wait_for(tache, 5)
    lancer(scenario(), 20)


# --- lectures partagees -------------------------------------------------------------------

def test_lecture_faite_une_fois_puis_gardee():
    t, appels = [0.0], []

    def lire(x):
        appels.append(x)
        return {"x": x}

    async def scenario():
        l = Lectures(lambda: t[0])
        corps = await asyncio.gather(*(l.lire("a", 10, lire, 1) for _ in range(50)))
        assert {c.octets for c in corps} == {b'{"x":1}'} and appels == [1]
        t[0] = 9
        await l.lire("a", 10, lire, 1)
        assert appels == [1]
        t[0] = 11
        await l.lire("a", 10, lire, 1)
        assert appels == [1, 1]
        assert await l.lire("b", 10, lambda: None) is None and "b" not in l._gardes
    lancer(scenario())


def test_trop_de_lectures_en_attente():
    feu = threading.Event()

    async def scenario():
        l = Lectures()
        taches = [asyncio.create_task(l.lire(k, 1, lambda: feu.wait(5)))
                  for k in range(A_LA_FOIS + EN_ATTENTE_MAX)]
        await asyncio.sleep(0)
        with pytest.raises(Occupe):
            await l.lire("de trop", 1, lambda: 1)
        feu.set()
        await asyncio.gather(*taches)
        assert (await l.lire("ensuite", 1, lambda: 1)).octets == b"1" and not l._en_cours
    lancer(scenario())


def test_memoire_des_lectures_bornee(monkeypatch):
    monkeypatch.setattr("hydro_serveur.site.lectures.MEMOIRE_MAX", 2500)

    async def scenario():
        l = Lectures()
        for k in range(20):
            await l.lire(k, 100, lambda: "x" * 900)
        assert len(l._gardes) == 2 and 19 in l._gardes
        assert l._memoire == sum(len(c.octets) for _, c in l._gardes.values())
    lancer(scenario())


def test_direct_eteint_pendant_la_lecture_de_la_trace(tmp_path, monkeypatch):
    with _client(tmp_path) as c:
        direct = c.app.state.direct
        direct.depuis = DEBUT
        assert c.get("/api/trace").json()

        def eteindre(base, depuis):
            direct.depuis = None
            return [[DEBUT, 43.7, 7.4]]
        direct.depuis = DEBUT + 1
        monkeypatch.setattr(rejeu, "trace_direct", eteindre)
        assert c.get("/api/trace").json() == []


def test_trop_de_spectateurs(tmp_path):
    with _client(tmp_path, limites=Limites("X", flux_total=0)) as c:
        r = c.get("/api/direct")
        assert r.status_code == 429 and r.headers["retry-after"] == "30"


# --- pages et en-tetes -------------------------------------------------------------------

def test_pages_compressees_et_en_tetes(tmp_path):
    with _client(tmp_path) as c:
        r = c.get("/")
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
        csp = r.headers["content-security-policy"]
        assert "default-src 'none'" in csp and "http" not in csp and "unsafe-eval" not in csp
        assert "set-cookie" not in r.headers
        for url in ("/lib/three/three.module.js", "/carte.js", "/eau3d.js", "/mer3d.js", "/houle.js",
                    "/modeles/bateau.glb"):
            brut = c.get(url, headers={"Accept-Encoding": "identity"})
            with c.stream("GET", url, headers={"Accept-Encoding": "gzip"}) as r:
                assert r.status_code == 200 and r.headers["content-encoding"] == "gzip", url
                corps = b"".join(r.iter_raw())
            assert int(r.headers["content-length"]) == len(corps) < len(brut.content)
            assert gzip.decompress(corps) == brut.content
            assert r.headers["content-type"] == brut.headers["content-type"]
            assert c.get(url, headers={"If-None-Match": r.headers["etag"]}).status_code == 304
        assert "max-age" in c.get("/lib/maplibre-gl.mjs").headers["cache-control"]
        assert c.get("/carte.js").headers["cache-control"] == "no-cache"
        for url in ("/app.py", "/verif/vue3d.html", "/%2e%2e/app.py", "/console.css", "/inconnu"):
            assert c.get(url).status_code == 404, url


def test_lecture_seule(tmp_path):
    with _client(tmp_path) as c:
        for url in ("/", "/api/sorties", "/api/direct", "/api/sorties/7"):
            for methode in ("POST", "PUT", "DELETE", "PATCH"):
                assert c.request(methode, url).status_code == 405, (methode, url)


def test_page_sans_script_en_ligne_ni_adresse_exterieure():
    """La CSP bloquerait un script en ligne ; aucune page ne charge rien d'ailleurs."""
    dossier = Path(mod_direct.__file__).parent / "pages"
    html = (dossier / "index.html").read_text(encoding="utf-8")
    assert "<script>" not in html and " onclick" not in html and " style=" not in html
    for f in dossier.glob("*.*"):
        if f.suffix in (".html", ".js", ".css"):
            texte = f.read_text(encoding="utf-8")
            for attribut in ('src="http', "url(http", 'fetch("http', 'from "http', "document.cookie"):
                assert attribut not in texte, (f.name, attribut)


def test_carte_du_site(tmp_path):
    """Tuiles gardees par le navigateur, avec les memes en-tetes de securite que les pages."""
    (tmp_path / "carte").mkdir()
    (tmp_path / "carte" / "fond.pmtiles").write_bytes(pmtiles.ecrire(
        {(0, 0, 0): gzip.compress(b"monde")}, (7, 43, 8, 44), {}, sorte=pmtiles.MVT,
        compression=pmtiles.GZIP))
    with _client(tmp_path) as c:
        version = c.get("/carte/index.json").json()["fond"]["version"]
        r = c.get(f"/carte/fond/{version}/0/0/0")
        assert r.content == b"monde" and "immutable" in r.headers["cache-control"]
        assert "default-src 'none'" in r.headers["content-security-policy"]
        assert c.get("/carte/fond.pmtiles").status_code == 404      # jamais le fichier entier


def test_aucune_donnee_d_energie(tmp_path):
    """Rien d'energetique dans aucune reponse de l'API."""
    with _client(tmp_path) as c:
        textes = [c.get(u).text for u in ("/api/sorties", "/api/sorties/7",
                                          "/api/sorties/7/tranches/0", "/api/trace")]
    for mot in ENERGIE:
        assert all(f'"{mot}"' not in t for t in textes), mot


def test_configuration(tmp_path):
    _, cfgs = _config(tmp_path)
    assert (cfgs.adresse, cfgs.port, cfgs.entete_visiteur) == ("127.0.0.1", 8082, "X-Forwarded-For")
    with pytest.raises(ErreurConfig):
        _config(tmp_path, port="x")
