"""Cartes : archives PMTiles, adresses des tuiles (console et site), fabrication du fond."""
import gzip
import importlib.util
import json
import os
import struct
import sys
from pathlib import Path

import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

from hydro_serveur import cartes, pmtiles

CARTE = Path(__file__).parent.parent / "carte"
BORNES = (7.0, 43.0, 8.0, 44.0)


def _archive(dossier, nom="fond", tuiles=None, *, sorte=pmtiles.MVT, compression=pmtiles.GZIP):
    if tuiles is None:
        tuiles = {(0, 0, 0): gzip.compress(b"monde"), (1, 1, 0): gzip.compress(b"est")}
    dossier.mkdir(exist_ok=True)
    chemin = dossier / f"{nom}.pmtiles"
    chemin.write_bytes(pmtiles.ecrire(tuiles, BORNES, {}, sorte=sorte, compression=compression))
    return chemin


def _client(dossier):
    app = Starlette(routes=cartes.routes)
    app.state.cartes = cartes.Cartes(dossier)
    return TestClient(app)


# --- archives ----------------------------------------------------------------------------

def test_numero_de_tuile():
    """Valeurs de la specification PMTiles v3."""
    assert [pmtiles.numero(*t) for t in ((0, 0, 0), (1, 0, 0), (1, 0, 1), (1, 1, 1), (1, 1, 0),
                                         (2, 0, 0))] == [0, 1, 2, 3, 4, 5]
    assert pmtiles.numero(12, 3423, 1763) == 19078479


def test_archive_au_bit_pres():
    tuiles = {(0, 0, 0): b"monde", (1, 0, 0): b"mer", (1, 1, 1): b"mer"}
    a = pmtiles.ecrire(tuiles, BORNES, {"name": "relief"}, sorte=pmtiles.PNG,
                       compression=pmtiles.AUCUNE)
    assert a[:8] == b"PMTiles\x03"
    o_rep, l_rep, o_meta, l_meta, _, l_feuilles, o_don, l_don, adressees, entrees, contenus = (
        struct.unpack("<11Q", a[8:96]))
    assert (adressees, entrees, contenus) == (3, 3, 2)          # la mer n'est ecrite qu'une fois
    assert json.loads(gzip.decompress(a[o_meta:o_meta + l_meta])) == {"name": "relief"}
    assert l_feuilles == 0 and a[o_don:] == b"mondemer" and len(a) == o_don + l_don
    rep = gzip.decompress(a[o_rep:o_rep + l_rep])
    # nombre, ecarts des numeros (0, 1, 3), suites, tailles, positions + 1
    assert list(rep) == [3, 0, 1, 2, 1, 1, 1, 5, 3, 3, 1, 6, 6]


def test_grande_archive_relue(tmp_path):
    """Assez de tuiles pour des repertoires feuilles ; les trous restent des trous."""
    tuiles = {(7, x, y): os.urandom(20 + (x * y) % 50) for x in range(128) for y in range(0, 128, 2)}
    chemin = _archive(tmp_path, tuiles=tuiles)
    assert struct.unpack("<Q", chemin.read_bytes()[48:56])[0] > 0        # taille des feuilles
    a = pmtiles.Archive(chemin)
    assert all(a.tuile(*zxy) == corps for zxy, corps in tuiles.items())
    assert a.tuile(7, 3, 5) is None and a.tuile(6, 0, 0) is None and a.tuile(8, 0, 0) is None
    assert a.tuile(7, 128, 0) is None and a.tuile(7, 0, -2) is None
    assert a.entete.bornes == BORNES and (a.entete.zoom_min, a.entete.zoom_max) == (7, 7)


def test_suites_et_positions_implicites():
    """Ecritures plus compactes que les notres, faites par d'autres outils."""
    rep = gzip.compress(bytes([2, 4, 3, 3, 1, 10, 20, 1, 0]))
    assert pmtiles.lire_repertoire(rep) == [(4, 3, 10, 0), (7, 1, 20, 10)]


@pytest.mark.parametrize("contenu", [b"", b"x" * 500, b"PMTiles\x02" + bytes(200),
                                     b"PMTiles\x03" + bytes(200)])
def test_archive_abimee(tmp_path, contenu):
    (tmp_path / "fond.pmtiles").write_bytes(contenu)
    with pytest.raises(pmtiles.ErreurArchive):
        pmtiles.Archive(tmp_path / "fond.pmtiles")
    with _client(tmp_path) as c:
        assert c.get("/carte/index.json").json() == {}
        assert c.get("/carte/fond/x/0/0/0").status_code == 404


def test_archive_coupee(tmp_path):
    entiere = _archive(tmp_path).read_bytes()
    (tmp_path / "fond.pmtiles").write_bytes(entiere[:140])
    with pytest.raises(pmtiles.ErreurArchive):
        pmtiles.Archive(tmp_path / "fond.pmtiles")


# --- adresses ----------------------------------------------------------------------------

def test_index_et_tuiles(tmp_path):
    _archive(tmp_path)
    _archive(tmp_path, "relief", {(0, 0, 0): b"\x89PNG"}, sorte=pmtiles.PNG,
             compression=pmtiles.AUCUNE)
    with _client(tmp_path) as c:
        r = c.get("/carte/index.json")
        assert r.headers["cache-control"] == "no-cache" and set(r.json()) == {"fond", "relief"}
        fond = r.json()["fond"]
        assert (fond["zoom_min"], fond["zoom_max"], fond["bornes"]) == (0, 1, list(BORNES))
        base = f"/carte/fond/{fond['version']}"
        r = c.get(base + "/1/1/0", headers={"Accept-Encoding": "gzip"})
        assert r.content == b"est" and r.headers["content-encoding"] == "gzip"
        assert r.headers["content-type"] == "application/x-protobuf"
        assert "immutable" in r.headers["cache-control"]
        r = c.get(base + "/1/1/0", headers={"Accept-Encoding": "identity"})
        assert r.content == b"est" and "content-encoding" not in r.headers
        r = c.get(base + "/1/0/0")                      # trou : garde aussi par le navigateur
        assert r.status_code == 404 and "immutable" in r.headers["cache-control"]
        r = c.get(f"/carte/relief/{c.get('/carte/index.json').json()['relief']['version']}/0/0/0")
        assert r.content == b"\x89PNG" and r.headers["content-type"] == "image/png"
        assert "content-encoding" not in r.headers


def test_carte_remplacee(tmp_path):
    """Une page restee ouverte recoit la nouvelle tuile, mais ne la garde pas."""
    chemin = _archive(tmp_path)
    with _client(tmp_path) as c:
        ancienne = c.get("/carte/index.json").json()["fond"]["version"]
        _archive(tmp_path, tuiles={(0, 0, 0): gzip.compress(b"nouveau monde")})
        os.utime(chemin, ns=(1, 1))
        nouvelle = c.get("/carte/index.json").json()["fond"]["version"]
        assert nouvelle != ancienne
        for version, garde in ((ancienne, "no-store"), (nouvelle, cartes.GARDE)):
            r = c.get(f"/carte/fond/{version}/0/0/0")
            assert r.content == b"nouveau monde" and r.headers["cache-control"] == garde
        chemin.unlink()
        assert c.get("/carte/index.json").json() == {}
        assert c.get(f"/carte/fond/{nouvelle}/0/0/0").status_code == 404


def test_adresses_refusees(tmp_path):
    _archive(tmp_path / "carte")
    (tmp_path / "console.db").write_bytes(b"secret")
    with _client(tmp_path / "carte") as c:
        for url in ("/carte/fond.pmtiles", "/carte/fond", "/carte/../console.db",
                    "/carte/%2e%2e/console.db", "/carte/..%2Fconsole.db",
                    "/carte/..%2Ffond/v/0/0/0", "/carte/autre/v/0/0/0", "/carte/fond/v/0/0/-1",
                    "/carte/fond/v/0/0/1", "/carte/fond/v/99/0/0", "/carte/fond/v/0/0/٠",
                    "/carte/fond/v/0/0/" + "9" * 5000, "/carte/fond/v/a/b/c"):
            assert c.get(url).status_code == 404, url
        assert c.post("/carte/fond/v/0/0/0").status_code == 405


# --- fabrication du fond -----------------------------------------------------------------

@pytest.fixture(scope="module")
def preparer():
    sys.path.insert(0, str(CARTE))
    try:
        spec = importlib.util.spec_from_file_location("preparer_carte", CARTE / "preparer_carte.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        sys.path.remove(str(CARTE))
    return module


def _couche(nom: str) -> bytes:
    corps = b"\x78\x02" + b"\x0a" + bytes([len(nom)]) + nom.encode() + b"\x28\x80\x20"
    return b"\x1a" + bytes([len(corps)]) + corps


def test_alleger(preparer):
    tuile = gzip.compress(b"".join(map(_couche, ("landuse", "water", "pois", "buildings"))))
    def noms(zoom):
        reste = gzip.decompress(preparer.alleger(zoom, tuile))
        return [n for n in ("landuse", "water", "pois", "buildings") if _couche(n) in reste]
    assert noms(7) == ["water"] and noms(11) == ["landuse", "water"]
    assert noms(13) == ["landuse", "water", "pois"] and len(noms(15)) == 4
    with pytest.raises(ValueError):
        preparer.alleger(7, gzip.compress(b"\x08\x01"))


def test_zones_et_tuiles_voulues(preparer):
    zooms, rectangles = preparer.lire_zones(preparer.ZONES)
    assert zooms["monde"] < zooms["alentours"] < zooms["zone"]
    voulues = preparer.tuiles_voulues(zooms, rectangles)
    assert (0, 0, 0) in voulues and len(voulues) < 20_000
    # le port de Monaco et les essais du 12e arrondissement de Paris ont leurs rues
    for lat, lon in ((43.7350, 7.4250), (48.8350, 2.3870)):
        assert (15, *preparer.tuile(lat, lon, 15)) in voulues


def test_grouper(preparer):
    proches, loin = {(0, 10), (10, 5), (1000, 10)}, (10_000_000, 7)
    assert preparer.grouper(proches | {loin}) == [
        (0, 1010, sorted(proches)), (10_000_000, 7, [loin])]
