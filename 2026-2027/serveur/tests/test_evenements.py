from outils import boite_synthetique, ecrire_boite

from hydro_serveur.evenements import (NOM_VALIDE, empreinte, lire_fichier,
                                      lire_ligne, premiere_ligne)


def test_lire_ligne():
    assert lire_ligne('{"t":"imu","roulis":5}') == {"t": "imu", "roulis": 5}
    assert lire_ligne(b'{"t":"hb"}\n') == {"t": "hb"}
    assert lire_ligne('{"roulis":5}') is None
    assert lire_ligne('[1,2]') is None
    assert lire_ligne('{"t":"imu"') is None
    assert lire_ligne('{"t":5}') is None
    assert lire_ligne(b'{"t":"\xff"}') is None


def test_lire_fichier_saute_lignes_abimees(tmp_path):
    p = tmp_path / "boite_000001_20261212-195919.jsonl"
    p.write_text('{"ts":1,"up":1,"t":"session"}\n{"t":"imu"\n{"ts":2,"t":"imu"}\n{"ts":3,"up":3,"t":"hb"}\n')
    assert [e["t"] for e in lire_fichier(p)] == ["session", "hb"]


def test_lire_fichier_gz_tronque(tmp_path):   # point a surveiller 1
    lignes = boite_synthetique(n=2000)
    p = ecrire_boite(tmp_path, "boite_000001_20261212-195919.jsonl.gz", lignes, gz=True, tronquer=200)
    ev = lire_fichier(p)
    assert 0 < len(ev) < len(lignes)
    assert ev[0]["t"] == "session"


def test_premiere_ligne_identique_gz_ou_non(tmp_path):
    lignes = boite_synthetique()
    a = ecrire_boite(tmp_path, "boite_000001_20261212-195919.jsonl", lignes)
    b = ecrire_boite(tmp_path, "boite_000001_20261212-195919.jsonl.gz", lignes, gz=True)
    assert premiere_ligne(a) == premiere_ligne(b)
    assert empreinte(a) != empreinte(b)


def test_nom_valide():
    assert NOM_VALIDE.match("boite_000123_20261212-195919.jsonl.gz").group(1) == "000123"
    assert NOM_VALIDE.match("photo.jpg") is None
    assert NOM_VALIDE.match("boite_12_x.jsonl") is None
