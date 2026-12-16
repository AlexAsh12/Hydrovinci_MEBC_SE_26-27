from pathlib import Path

from starlette.testclient import TestClient

from hydro_serveur import pmtiles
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


def test_carte_servie(tmp_path):
    (tmp_path / "carte").mkdir()
    with TestClient(_app(tmp_path), base_url="http://localhost") as c:
        assert c.get("/carte/index.json").json() == {}
        (tmp_path / "carte" / "fond.pmtiles").write_bytes(pmtiles.ecrire(
            {(0, 0, 0): b"monde"}, (7, 43, 8, 44), {}, sorte=pmtiles.MVT,
            compression=pmtiles.AUCUNE))
        version = c.get("/carte/index.json").json()["fond"]["version"]
        assert c.get(f"/carte/fond/{version}/0/0/0").content == b"monde"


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


def test_pages_compressees(tmp_path):
    with TestClient(_app(tmp_path), base_url="http://localhost") as c:
        for url in ("/carte.js", "/lib/maplibre-gl.mjs"):
            clair = c.get(url, headers={"Accept-Encoding": "identity"})
            r = c.get(url, headers={"Accept-Encoding": "gzip"})
            assert r.headers["content-encoding"] == "gzip" and "content-encoding" not in clair.headers
            assert r.content == clair.content and r.headers["vary"] == "Accept-Encoding"
        assert "max-age" in r.headers["cache-control"]                  # bibliotheque
        r = c.get("/carte.js")
        assert r.headers["cache-control"] == "no-cache"                 # mise a jour vue de suite
        assert c.get("/carte.js", headers={"If-None-Match": r.headers["etag"]}).status_code == 304
