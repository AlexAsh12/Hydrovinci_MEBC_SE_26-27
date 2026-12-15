import sqlite3
from contextlib import closing

import pytest

from hydro_serveur.base import (effacer, effacer_fichier, inserer, lire, ouvrir,
                                ouvrir_lecture, reglage, regler)


def test_aller_retour(tmp_path):
    ev = [{"t": "imu", "ts": 10, "roulis": 5, "tangage": -3, "cap": 9000, "precision": 3, "incertitude": -1},
          {"t": "bms", "ts": 20, "id": 1, "ok": 1, "tension": 5000, "courant": -120, "soc": 800,
           "restant": 4000, "cellules": [3300, 3310], "temps": [251, 260]},
          {"t": "sim", "ts": 30, "actif": 1, "signal": 18},
          {"t": "gps", "ts": 40, "fix": 0}]
    with closing(ouvrir(tmp_path / "c.db")) as c:
        with c:
            assert inserer(c, ev, "direct") == 4
        assert lire(c, 0, 100) == ev
        assert lire(c, 0, 100, ["bms"]) == [ev[1]]
        assert lire(c, 15, 35) == ev[1:3]


def test_effacer_par_source(tmp_path):
    with closing(ouvrir(tmp_path / "c.db")) as c:
        with c:
            inserer(c, [{"t": "imu", "ts": 10, "roulis": 1}], "direct")
            inserer(c, [{"t": "imu", "ts": 10, "roulis": 2}], "boite", fichier_id=7)
            effacer(c, 0, 100, source="direct")
        assert [r["source"] for r in c.execute("SELECT source FROM imu")] == ["boite"]


def test_effacer_fichier(tmp_path):
    with closing(ouvrir(tmp_path / "c.db")) as c:
        with c:
            inserer(c, [{"t": "hb", "ts": 1}], "boite", fichier_id=7)
            inserer(c, [{"t": "hb", "ts": 2}], "boite", fichier_id=8)
            effacer_fichier(c, 7)
        assert [e["ts"] for e in lire(c, 0, 10)] == [2]


def test_sans_ts_refuse(tmp_path):
    with closing(ouvrir(tmp_path / "c.db")) as c:
        with pytest.raises(ValueError):
            inserer(c, [{"t": "imu"}], "direct")


def test_reglages(tmp_path):
    with closing(ouvrir(tmp_path / "c.db")) as c:
        assert reglage(c, "x") is None and reglage(c, "x", "d") == "d"
        regler(c, "x", "1"); regler(c, "x", "0")
        assert reglage(c, "x") == "0"


def test_lecture_seule(tmp_path):
    ouvrir(tmp_path / "c.db").close()
    with closing(ouvrir_lecture(tmp_path / "c.db")) as lecteur:
        with pytest.raises(sqlite3.OperationalError):
            lecteur.execute("INSERT INTO reglages VALUES ('a','b')")


def test_ouvrir_idempotent_et_dossier(tmp_path):
    chemin = tmp_path / "sous" / "c.db"
    with closing(ouvrir(chemin)) as c:
        with c:
            inserer(c, [{"t": "hb", "ts": 1}], "direct")
    with closing(ouvrir(chemin)) as c:
        assert [e["ts"] for e in lire(c, 0, 10)] == [1]


def test_champs_hors_colonnes_ignores_et_types_gardes(tmp_path):
    ev = [{"t": "gps", "ts": 1, "fix": 1, "lat": 45.5, "heure": "12:00:00"},
          {"t": "sim", "ts": 2, "nom": "\u00e9", "x": 1.5, "n": 3}]
    with closing(ouvrir(tmp_path / "c.db")) as c:
        with c:
            inserer(c, [dict(ev[0], pt=[1, 2]), ev[1]], "direct")
        assert lire(c, 0, 10) == ev
        # sortes demandees : evenements filtres sur t
        assert lire(c, 0, 10, ["sim"]) == [ev[1]]
        assert lire(c, 0, 10, ["gps", "sim"]) == ev


def test_effacer_bornes_incluses_et_evenements(tmp_path):
    with closing(ouvrir(tmp_path / "c.db")) as c:
        with c:
            inserer(c, [{"t": "imu", "ts": 10, "roulis": 1}, {"t": "hb", "ts": 20},
                        {"t": "hb", "ts": 21}], "direct")
            effacer(c, 10, 20)
        assert [e["ts"] for e in lire(c, 0, 100)] == [21]
