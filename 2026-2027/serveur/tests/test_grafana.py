"""Tableaux Grafana : chaque requete tourne sur une vraie base et rend des mesures justes."""
import importlib.util
from pathlib import Path

import pytest

from hydro_serveur import base, dev

DOSSIER = Path(__file__).parent.parent / "grafana"
_spec = importlib.util.spec_from_file_location("tableaux", DOSSIER / "tableaux.py")
tableaux = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tableaux)
T0 = 1_797_000_000_000
FIN = T0 + 600_000


@pytest.fixture(scope="module")
def conn(tmp_path_factory):
    chemin = tmp_path_factory.mktemp("grafana") / "complet.db"
    c = base.ouvrir(chemin)
    with c:
        base.inserer(c, dev.sortie_demo(T0), "boite")
        base.inserer(c, [{"t": "presence", "ts": T0 - 5000, "en_ligne": True},
                         {"t": "presence", "ts": T0 + 60_000, "en_ligne": False},
                         {"t": "signal_gps", "ts": T0 + 1000, "signal": "satellites"}], "serveur")
        c.execute("INSERT INTO sorties (debut_ms, fin_ms, nom, distance_m, vmax_ms) "
                  "VALUES (?, ?, 'Essai', 1200, 6)", (T0, FIN))
    c.close()
    lecture = base.ouvrir_lecture(chemin)
    yield lecture
    lecture.close()


def _lire(conn, sql, debut=T0, fin=FIN, pas=1000):
    for nom, v in (("$__from", debut), ("$__to", fin), ("$__interval_ms", pas)):
        sql = sql.replace(nom, str(v))
    return [dict(r) for r in conn.execute(sql)]


def _panneaux():
    return {f"{nom}/{p['title']}": p for nom, t in tableaux.tableaux().items() for p in t["panels"]}


def _requete(nom):
    return _panneaux()[nom]["targets"][0]["queryText"]


@pytest.mark.parametrize("nom", sorted(_panneaux()))
def test_chaque_requete_rend_des_mesures(conn, nom):
    lignes = _lire(conn, _requete(nom))
    assert lignes
    valeurs = [c for c in lignes[0] if c not in ("time", "metric")]
    for colonne in valeurs:
        assert any(r[colonne] is not None for r in lignes), colonne
    _lire(conn, _requete(nom), 0, 1000)              # periode vide : pas d'erreur


def test_valeurs(conn):
    puissance = _lire(conn, _requete("energie/Puissance"), pas=10_000)
    brut = conn.execute("SELECT AVG(mw) / 1000.0 FROM power").fetchone()[0]
    assert puissance[0]["time"] % 10 == 0
    assert sum(r["Puissance"] for r in puissance) / len(puissance) == pytest.approx(brut, rel=0.05)
    duree_h = conn.execute("SELECT (MAX(ts) - MIN(ts)) / 3.6e6 FROM power").fetchone()[0]
    assert _lire(conn, _requete("energie/Énergie utilisée"))[0]["total"] == pytest.approx(
        brut * duree_h, rel=0.01)
    etats = _lire(conn, _requete("liaison/Bateau en ligne"))
    assert [(r["time"] * 1000 - T0, r["Bateau"]) for r in etats] == [(0, "En ligne"), (60_000, "Hors ligne")]


def test_tableaux_bien_formes():
    for nom, t in tableaux.tableaux().items():
        assert t["uid"] == f"hydro-{nom}" and t["panels"]
        places = {(p["gridPos"]["x"], p["gridPos"]["y"]) for p in t["panels"]}
        assert len(places) == len(t["panels"])
        assert all(p["gridPos"]["x"] + p["gridPos"]["w"] <= 24 for p in t["panels"])


def test_requetes_par_index(conn):
    """Aucune requete sur une periode ne relit toute une table de mesures."""
    for nom, p in _panneaux().items():
        sql = p["targets"][0]["queryText"]
        for a in ("$__from", "$__to", "$__interval_ms"):
            sql = sql.replace(a, "1000")
        for r in conn.execute("EXPLAIN QUERY PLAN " + sql):
            assert not any(r["detail"].startswith(f"SCAN {t}") for t in (*base.COLONNES, "evenements", "b", "s")
                           if "VIRTUAL" not in r["detail"] and "sorties" not in r["detail"]), (nom, r["detail"])
