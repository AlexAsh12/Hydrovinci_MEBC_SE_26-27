from pathlib import Path

from starlette.testclient import TestClient

from hydro_serveur.config import charger_console
from hydro_serveur.console.app import creer_app

EXEMPLE = Path(__file__).parent.parent / "serveur.conf.exemple"


def _app(tmp_path):
    texte = EXEMPLE.read_text(encoding="utf-8").split("\n[console]")[0].replace(
        "/var/lib/hydro-serveur", tmp_path.as_posix())
    p = tmp_path / "s.conf"
    p.write_text(texte + "\n[console]\norigine = http://localhost:8081\n", encoding="utf-8")
    cfg, cfgc = charger_console(p)
    return creer_app(cfg, cfgc, demarrer_direct=False)


def _fichier(tmp_path, nom="monde.pmtiles", taille=1_000_000):
    dossier = tmp_path / "carte"
    dossier.mkdir(exist_ok=True)
    contenu = bytes(i % 251 for i in range(taille))
    (dossier / nom).write_bytes(contenu)
    return contenu


def test_carte_range(tmp_path):
    contenu = _fichier(tmp_path, "carte.pmtiles")
    with TestClient(_app(tmp_path), base_url="http://localhost") as c:
        r = c.get("/carte/carte.pmtiles", headers={"Range": "bytes=100-199"})
        assert r.status_code == 206
        assert len(r.content) == 100 and r.content == contenu[100:200]
        assert r.headers["content-range"] == "bytes 100-199/1000000"
        assert r.headers["accept-ranges"] == "bytes"
        # plage hors du fichier : 416
        r = c.get("/carte/carte.pmtiles", headers={"Range": "bytes=2000000-2000100"})
        assert r.status_code == 416


def test_carte_complete_et_nom_pmtiles(tmp_path):
    contenu = _fichier(tmp_path, "zones.pmtiles", 5000)
    with TestClient(_app(tmp_path), base_url="http://localhost") as c:
        r = c.get("/carte/zones.pmtiles")
        assert r.status_code == 200 and r.content == contenu
        assert r.headers["accept-ranges"] == "bytes"


def test_carte_absente(tmp_path):
    with TestClient(_app(tmp_path), base_url="http://localhost") as c:
        assert c.get("/carte/monde.pmtiles").status_code == 404
    (tmp_path / "carte").mkdir()
    with TestClient(_app(tmp_path), base_url="http://localhost") as c:
        assert c.get("/carte/monde.pmtiles").status_code == 404


def test_carte_chemin(tmp_path):
    _fichier(tmp_path)
    (tmp_path / "console.db").write_bytes(b"secret")
    (tmp_path / "carte" / ".cache").write_bytes(b"x")
    (tmp_path / "carte" / "sous").mkdir()
    with TestClient(_app(tmp_path), base_url="http://localhost") as c:
        for url in ("/carte/../console.db", "/carte/%2e%2e/console.db",
                    "/carte/..%2Fconsole.db", "/carte/..%5Cconsole.db",
                    "/carte/.cache", "/carte/sous", "/carte/%2e%2e"):
            assert c.get(url).status_code == 404, url


def test_pages_communes(tmp_path):
    """Les modules de commun/ se servent a la meme adresse que les pages de la console, avec
    les bons types, et rien d'autre du paquet ne sort."""
    with TestClient(_app(tmp_path), base_url="http://localhost") as c:
        for url, sorte in (("/carte.js", "text/javascript"), ("/horloge.js", "text/javascript"),
                           ("/direct.js", "text/javascript"),
                           ("/lib/maplibre-gl.mjs", "text/javascript"),
                           ("/lib/three/three.module.js", "text/javascript"),
                           ("/modeles/bateau.glb", "model/gltf-binary"),
                           ("/lib/fonts/Noto%20Sans%20Regular/0-255.pbf", "application/x-protobuf")):
            r = c.get(url)
            assert r.status_code == 200, url
            assert r.headers["content-type"].startswith(sorte), url
        for url in ("/app.py", "/../pages.py", "/%2e%2e/pages.py", "/commun/carte.js"):
            assert c.get(url).status_code == 404, url
