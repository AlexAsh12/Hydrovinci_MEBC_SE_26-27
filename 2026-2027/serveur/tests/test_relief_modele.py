"""Outils de carte/ : relief de la vue 3D et modele du bateau."""
import gzip
import importlib.util
import json
import struct
from pathlib import Path

import pytest

CARTE = Path(__file__).parent.parent / "carte"


def _module(nom):
    spec = importlib.util.spec_from_file_location(nom, CARTE / f"{nom}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


relief = _module("preparer_relief")
modele = _module("modele_bateau")


def _rvb(metres: float) -> bytes:
    v = round((metres + 32768) * 256)
    return bytes((v >> 16, v >> 8 & 255, v & 255))


def _metres(rvb: bytes) -> float:
    return (rvb[0] << 16 | rvb[1] << 8 | rvb[2]) / 256 - 32768


def test_png_aller_retour():
    rvb = bytes((i * 37 + i // 7) % 256 for i in range(5 * 4 * 3))
    assert relief.lire_png(relief.ecrire_png(5, 4, rvb)) == (5, 4, rvb)
    with pytest.raises(ValueError):
        relief.lire_png(b"GIF89a")


def test_aplanir_mer_et_demi_metre():
    lu = relief.aplanir(_rvb(-812.3) + _rvb(0) + _rvb(197.7) + _rvb(1234.2))
    assert [_metres(lu[i:i + 3]) for i in range(0, 12, 3)] == [0, 0, 197.5, 1234.0]


def test_numero_de_tuile():
    """Valeurs de la specification PMTiles v3."""
    assert [relief.numero(*t) for t in ((0, 0, 0), (1, 0, 0), (1, 0, 1), (1, 1, 1), (1, 1, 0),
                                        (2, 0, 0))] == [0, 1, 2, 3, 4, 5]
    assert relief.numero(12, 3423, 1763) == 19078479


def test_archive_pmtiles():
    tuiles = {(0, 0, 0): b"monde", (1, 0, 0): b"mer", (1, 1, 1): b"mer"}
    a = relief.ecrire_pmtiles(tuiles, (7.0, 43.0, 8.0, 44.0), 0, 1, {"name": "relief"})
    assert a[:8] == b"PMTiles\x03"
    o_rep, l_rep, o_meta, l_meta, _, _, o_don, l_don, adressees, entrees, contenus = (
        struct.unpack("<11Q", a[8:96]))
    assert (adressees, entrees, contenus) == (3, 3, 2)          # la mer n'est ecrite qu'une fois
    assert json.loads(gzip.decompress(a[o_meta:o_meta + l_meta])) == {"name": "relief"}
    assert a[o_don:] == b"mondemer" and len(a) == o_don + l_don
    rep = gzip.decompress(a[o_rep:o_rep + l_rep])
    # nombre, ecarts des numeros (0, 1, 3), suites, tailles, positions + 1
    assert list(rep) == [3, 0, 1, 2, 1, 1, 1, 5, 3, 3, 1, 6, 6]


def test_zones_de_relief():
    zones = relief.lire_zones(relief.ZONES)
    assert {z[0] for z in zones} >= {"monaco", "come"}
    tuiles = relief.tuiles_des_zones(zones)
    assert (0, 0, 0) in tuiles and len(tuiles) < 1000


def _lire_glb(donnees: bytes) -> tuple[dict, bytes]:
    magie, version, taille = struct.unpack("<4sII", donnees[:12])
    assert (magie, version, taille) == (b"glTF", 2, len(donnees))
    l_json, sorte = struct.unpack("<I4s", donnees[12:20])
    assert sorte == b"JSON"
    l_bin, sorte = struct.unpack("<I4s", donnees[20 + l_json:28 + l_json])
    assert sorte == b"BIN\x00" and 28 + l_json + l_bin == len(donnees)
    return json.loads(donnees[20:20 + l_json]), donnees[28 + l_json:]


def test_modele_du_bateau():
    """Le fichier servi respecte le contrat, quel que soit l'outil qui l'a fait : le modele
    definitif passera par ce test."""
    doc, _ = _lire_glb(modele.CIBLE.read_bytes())
    assert "extensionsRequired" not in doc                       # ni Draco ni Meshopt
    assert modele.CIBLE.stat().st_size < 5_000_000
    assert all("uri" not in x for x in doc["buffers"] + doc.get("images", []))   # autonome
    positions = {p["attributes"]["POSITION"] for m in doc["meshes"] for p in m["primitives"]}
    mini = [min(doc["accessors"][i]["min"][k] for i in positions) for k in range(3)]
    maxi = [max(doc["accessors"][i]["max"][k] for i in positions) for k in range(3)]
    assert all(isinstance(v, (int, float)) for v in mini + maxi)
    if not any("scale" in n or "matrix" in n for n in doc["nodes"]):
        assert 3 < maxi[2] - mini[2] < 12                        # metres, longueur selon z


def test_modele_dessine_normales_vers_l_exterieur():
    """Volume signe positif : les faces sont tournees vers l'exterieur (sinon invisibles)."""
    volume = 0.0
    for a, b, c, _ in modele.dessiner().triangles["coque"]:
        volume += (a[0] * (b[1] * c[2] - b[2] * c[1]) + a[1] * (b[2] * c[0] - b[0] * c[2])
                   + a[2] * (b[0] * c[1] - b[1] * c[0])) / 6
    assert volume > 0.5
    doc, _ = _lire_glb(modele.glb(modele.dessiner()))
    assert doc["asset"]["version"] == "2.0"
