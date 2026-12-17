from pathlib import Path

from starlette.testclient import TestClient

from hydro_serveur.config import charger_console
from hydro_serveur.console.app import creer_app
from hydro_serveur.pages import empreinte

EXEMPLE = Path(__file__).parent.parent / "serveur.conf.exemple"


def _app(tmp_path):
    texte = EXEMPLE.read_text(encoding="utf-8").split("\n[console]")[0].replace(
        "/var/lib/hydro-serveur", tmp_path.as_posix())
    p = tmp_path / "s.conf"
    p.write_text(texte + "\n[console]\norigine = http://localhost:8081\n", encoding="utf-8")
    cfg, cfgc = charger_console(p)
    return creer_app(cfg, cfgc, demarrer_direct=False)


def test_ping_et_hote(tmp_path):
    with TestClient(_app(tmp_path), base_url="http://localhost") as c:
        r = c.get("/api/ping")
        assert r.status_code == 200 and r.json() == {"ok": True}
        assert c.get("/api/ping", headers={"Host": "evil.example"}).status_code == 400


def test_page_servie(tmp_path):
    with TestClient(_app(tmp_path), base_url="http://localhost") as c:
        r = c.get("/")
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/html")


def test_version_des_pages(tmp_path):
    """Une page ouverte compare la version recue a son chargement et celle de chaque reponse."""
    with TestClient(_app(tmp_path), base_url="http://localhost") as c:
        assert "./mise_a_jour.js" in c.get("/").text and c.get("/mise_a_jour.js").status_code == 200
        versions = {c.get(url).headers["x-version-pages"]
                    for url in ("/", "/api/ping", "/api/etat", "/absent.js")}
        assert len(versions) == 1 and len(versions.pop()) == 16


def test_empreinte_des_pages(tmp_path):
    (tmp_path / "a.js").write_bytes(b"1")
    avant = empreinte(tmp_path)
    assert empreinte(tmp_path) == avant
    (tmp_path / "a.js").write_bytes(b"2")
    change = empreinte(tmp_path)
    (tmp_path / "a.js").rename(tmp_path / "b.js")
    assert len({avant, change, empreinte(tmp_path)}) == 3


def test_pages_fixes(tmp_path):
    """R13 : pages/ servi hors /api, sans session, types explicites ; seules les bibliotheques
    sont gardees par le navigateur."""
    with TestClient(_app(tmp_path), base_url="http://localhost") as c:
        r = c.get("/lib/maplibre-gl.mjs")
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/javascript")
        assert r.headers["cache-control"] == "public, max-age=86400"
        r = c.get("/lib/fonts/Noto%20Sans%20Regular/0-255.pbf")
        assert r.status_code == 200
        assert r.headers["content-type"] == "application/x-protobuf"
        r = c.get("/lib/sprites/light@2x.png")
        assert r.status_code == 200 and r.headers["content-type"] == "image/png"
        r = c.get("/lib/sprites/light.json")
        assert r.status_code == 200 and r.headers["content-type"].startswith("application/json")
        for nom in ("api.js", "carte.js", "connexion.js", "courbes.js", "direct.js",
                    "instruments.js"):
            r = c.get("/" + nom)
            assert r.status_code == 200, nom
            assert r.headers["content-type"].startswith("text/javascript")
            assert r.headers["cache-control"] == "no-cache"
        r = c.get("/console.css")
        assert r.headers["content-type"].startswith("text/css")
        assert r.headers["cache-control"] == "no-cache"
        r = c.get("/index.html")
        assert r.headers["content-type"].startswith("text/html")
        assert r.headers["cache-control"] == "no-cache"
        assert c.get("/").headers["cache-control"] == "no-cache"


def test_pages_historique(tmp_path):
    """Vue Historique : modules du rejeu et page de verification de l'horloge servis."""
    with TestClient(_app(tmp_path), base_url="http://localhost") as c:
        for nom in ("rejeu.js", "horloge.js"):
            r = c.get("/" + nom)
            assert r.status_code == 200, nom
            assert r.headers["content-type"].startswith("text/javascript")
            assert r.headers["cache-control"] == "no-cache"
        r = c.get("/verif/horloge.html")
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/html")
        assert r.headers["cache-control"] == "no-cache"
        assert '"../horloge.js"' in r.text
        page = c.get("/").text
        assert 'data-vue="historique"' in page and "./rejeu.js" in page


def test_pages_administration(tmp_path):
    """Sections d'administration : modules servis en JavaScript, onglets dans la page."""
    modules = ("admin.js", "admin_outils.js", "admin_sorties.js", "admin_imports.js",
               "admin_messages.js", "admin_membres.js", "admin_sante.js", "admin_journal.js",
               "bateau.js", "ecran.js", "etat_bateau.js", "flux_direct.js", "message_pilote.js")
    with TestClient(_app(tmp_path), base_url="http://localhost") as c:
        for nom in modules:
            r = c.get("/" + nom)
            assert r.status_code == 200, nom
            assert r.headers["content-type"].startswith("text/javascript"), nom
            assert r.headers["cache-control"] == "no-cache", nom
        page = c.get("/").text
        assert "./admin.js" in page
        for vue in ("bateau", "ecran", "sorties", "balises", "imports", "messages", "membres", "sante", "journal"):
            assert f'data-vue="{vue}"' in page, vue
            assert f'id="vue-{vue}"' in page, vue


def test_pages_chemin(tmp_path):
    """Aucun chemin ne sort de pages/ ; les routes /api et /carte gardent la main."""
    with TestClient(_app(tmp_path), base_url="http://localhost") as c:
        for url in ("/..%2Fapp.py", "/%2e%2e/app.py", "/lib/..%2F..%2Fapp.py",
                    "/..%5Capp.py", "/lib/%2e%2e/%2e%2e/acces.py", "/absent.js"):
            assert c.get(url).status_code == 404, url
        assert c.get("/api/etat").status_code == 401
        assert c.get("/api/inconnue").status_code == 401   # pas de page servie sous /api
        assert c.get("/carte/fond.pmtiles").status_code == 404
        assert c.post("/index.html", headers={"Origin": "http://localhost:8081"}).status_code == 405


def test_pas_d_encadrement(tmp_path):
    """Aucune page de la console ne peut etre montree dans un cadre d'un autre site."""
    with TestClient(_app(tmp_path), base_url="http://localhost") as c:
        reponses = [c.get("/"), c.get("/direct.js"), c.get("/api/ping"), c.get("/api/etat"),
                    c.get("/absent.js"), c.get("/api/ping", headers={"Host": "evil.example"})]
        assert [r.status_code for r in reponses] == [200, 200, 200, 401, 404, 400]
        for r in reponses:
            assert r.headers["x-frame-options"] == "DENY"
            assert r.headers["content-security-policy"] == "frame-ancestors 'none'"
