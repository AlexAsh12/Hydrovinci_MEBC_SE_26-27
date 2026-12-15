from contextlib import closing
from datetime import datetime, timezone

import pytest

from hydro_serveur.base import inserer, ouvrir
from hydro_serveur.sorties import (ErreurSortie, creer_direct, detecter, lister, modifier,
                                   mettre_a_jour, nom_auto, publier, resumer)

MIN = 60_000


def test_detecter():
    pts = [(0, 0.0)] + [(MIN * i, 2.0) for i in range(1, 6)] + [(MIN * 30, 2.0), (MIN * 33, 2.0), (MIN * 60, 2.0)]
    assert detecter(pts) == [(MIN, 5 * MIN), (30 * MIN, 33 * MIN)]


def test_pause_de_15_min_ne_coupe_pas():
    assert detecter([(0, 2.0), (15 * MIN, 2.0), (16 * MIN, 2.0)]) == [(0, 16 * MIN)]


def test_resumer():
    d, v = resumer([(0, 43.0, 7.0, 1.0), (1000, 43.001, 7.0, 3.0)])
    assert d == pytest.approx(111.2, abs=0.5) and v == 3.0


def test_nom_auto():
    t = int(datetime(2026, 12, 15, 13, 5, tzinfo=timezone.utc).timestamp() * 1000)
    assert nom_auto(t, "Europe/Paris") == "Sortie du 15/12/2026 14:05"


def gps(c, de_min, a_min, vit=2.0):
    with c:
        inserer(c, [{"t": "gps", "ts": MIN * m, "fix": 1, "lat": 43.73 + m * 1e-4, "lon": 7.42, "vit": vit}
                    for m in range(de_min, a_min + 1)], "direct")


def test_mettre_a_jour_cree_puis_reprend(tmp_path):
    with closing(ouvrir(tmp_path / "c.db")) as c:
        gps(c, 0, 10); mettre_a_jour(c, 0, 10 * MIN, "Europe/Paris")
        [s] = lister(c)
        assert s["distance_m"] > 0 and s["vmax_ms"] == 2.0
        gps(c, 11, 20); mettre_a_jour(c, 11 * MIN, 20 * MIN, "Europe/Paris")
        [s2] = lister(c)
        assert s2["id"] == s["id"] and s2["nom"] == s["nom"] and s2["fin_ms"] == 20 * MIN


def test_sortie_manuelle_protegee(tmp_path):
    with closing(ouvrir(tmp_path / "c.db")) as c:
        gps(c, 0, 10); mettre_a_jour(c, 0, 10 * MIN, "Europe/Paris")
        [s] = lister(c); publier(c, s["id"], True)
        gps(c, 11, 20); mettre_a_jour(c, 11 * MIN, 20 * MIN, "Europe/Paris")
        assert [(x["id"], x["fin_ms"], x["manuelle"], x["publiee"]) for x in lister(c)] == [(s["id"], 10 * MIN, 1, 1)]


def test_creer_direct(tmp_path):
    with closing(ouvrir(tmp_path / "c.db")) as c:
        assert creer_direct(c, 0, 10 * MIN, "Europe/Paris") is None
        gps(c, 0, 1)
        i = creer_direct(c, 0, 10 * MIN, "Europe/Paris")
        [s] = lister(c)
        assert s["id"] == i and s["publiee"] == 1 and s["nom"].startswith("Direct du ")


def test_modifier_refuse_fin_avant_debut(tmp_path):
    with closing(ouvrir(tmp_path / "c.db")) as c:
        gps(c, 0, 10); mettre_a_jour(c, 0, 10 * MIN, "Europe/Paris")
        [s] = lister(c)
        with pytest.raises(ErreurSortie):
            modifier(c, s["id"], fin_ms=0)
        with pytest.raises(ErreurSortie):
            modifier(c, 999, nom="x")
        assert lister(c) == [s]
        modifier(c, s["id"], nom="Essais", fin_ms=5 * MIN)
        [m] = lister(c)
        assert (m["nom"], m["fin_ms"], m["manuelle"]) == ("Essais", 5 * MIN, 1)
        assert 0 < m["distance_m"] < s["distance_m"]


def test_points_mal_formes_ignores(tmp_path):   # lignes d'avant R23
    with closing(ouvrir(tmp_path / "c.db")) as c:
        gps(c, 0, 10)
        lat5 = 43.73 + 5 * 1e-4
        with c:
            c.executemany("INSERT INTO gps (ts, source, fix, lat, lon, vit) VALUES (?, 'direct', 1, ?, ?, ?)",
                          [(MIN * 5 + 1, "45.81", 7.42, 2.0), (MIN * 5 + 2, lat5, 7.42, "vite"),
                           (MIN * 5 + 3, lat5, 7.42, float("inf")), (MIN * 5 + 4, float("-inf"), 7.42, 2.0)])
        mettre_a_jour(c, 0, 10 * MIN, "Europe/Paris")
        [s] = lister(c)
        assert s["vmax_ms"] == 2.0 and s["distance_m"] == pytest.approx(111.2, abs=1)
        i = creer_direct(c, 0, 10 * MIN, "Europe/Paris")
        assert [x["vmax_ms"] for x in lister(c) if x["id"] == i] == [2.0]
