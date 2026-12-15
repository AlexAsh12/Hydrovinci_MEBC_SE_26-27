import csv
import io
from datetime import datetime, timedelta

import pytest
from starlette.testclient import TestClient

from hydro_serveur import base
from hydro_serveur.collecteur import maintenant_ms
from hydro_serveur.console import acces, base_console, historique
from hydro_serveur.console.app import creer_app
from test_console_actions import _config

T0 = 1_797_000_000_000


def _remplir(tmp_path, evenements):
    conn = base.ouvrir(tmp_path / "complet" / "complet.db")
    with conn:
        base.inserer(conn, evenements, "test")
    conn.close()


@pytest.fixture
def _base(tmp_path):
    """Remplit complet.db et rend une connexion en lecture seule (fermee a la fin)."""
    ouvertes = []

    def ouvrir(tmp, evenements):
        _remplir(tmp, evenements)
        ouvertes.append(base.ouvrir_lecture(tmp / "complet" / "complet.db"))
        return ouvertes[-1]
    yield ouvrir
    for conn in ouvertes:
        conn.close()


def _imus(n, pas=1000):
    return [{"ts": T0 + i * pas, "t": "imu", "roulis": float(i), "tangage": -float(i)}
            for i in range(n)]


def test_series_brutes(tmp_path, _base):
    conn = _base(tmp_path, _imus(10))
    s = historique.series(conn, T0, T0 + 10_000, ["imu.roulis"], 100)["imu.roulis"]
    assert s["ts"] == [T0 + i * 1000 for i in range(10)]
    assert s["min"] == s["moy"] == s["max"] == [float(i) for i in range(10)]


def test_series_regroupees(tmp_path, _base):
    conn = _base(tmp_path, _imus(10_000, pas=10))
    fin = T0 + 100_000
    r = historique.series(conn, T0, fin, ["imu.roulis", "imu.tangage"], 100)
    s = r["imu.roulis"]
    assert 0 < len(s["ts"]) <= 100
    assert s["ts"] == sorted(s["ts"])
    pas = -(-(fin - T0 + 1) // 100)             # 1001 ms : 101 mesures par tranche
    k = 3
    mesures = [i for i in range(10_000) if (i * 10) // pas == k]
    assert s["ts"][k] == T0 + k * pas
    assert s["min"][k] == min(mesures) and s["max"][k] == max(mesures)
    assert s["moy"][k] == sum(mesures) / len(mesures)
    assert r["imu.tangage"]["max"][k] == -min(mesures)


def test_trace(tmp_path, _base):
    ev = [{"ts": T0 + i, "t": "gps", "fix": 0 if i < 50 else 1, "lat": 43.0 + i / 1e4,
           "lon": 7.0, "vit": 2.0, "cap": 90.0} for i in range(1000)]
    ev.append({"ts": T0 + 2000, "t": "gps", "fix": 1, "lat": None, "lon": 7.0})
    conn = _base(tmp_path, ev)
    t = historique.trace(conn, T0, T0 + 5000, 100)
    n = len(t["ts"])
    assert 0 < n <= 100
    assert all(v >= T0 + 50 for v in t["ts"]) and t["ts"] == sorted(t["ts"])
    assert t["ts"][0] == T0 + 50                 # un point sur n, le premier est gardé
    assert all(len(t[k]) == n for k in t)
    tout = historique.trace(conn, T0, T0 + 5000, 5000)
    assert len(tout["ts"]) == 950


def test_null_ignores(tmp_path, _base):
    ev = _imus(10)
    for e in ev[::2]:
        e["roulis"] = None
    conn = _base(tmp_path, ev)
    s = historique.series(conn, T0, T0 + 10_000, ["imu.roulis"], 100)["imu.roulis"]
    assert s["ts"] == [T0 + i * 1000 for i in range(1, 10, 2)]
    g = historique.series(conn, T0, T0 + 10_000, ["imu.roulis"], 2)["imu.roulis"]
    assert 0 < len(g["ts"]) <= 2 and None not in g["moy"]
    vide = historique.series(conn, T0, T0 + 10_000, ["imu.precision"], 100)["imu.precision"]
    assert vide == {"ts": [], "min": [], "moy": [], "max": []}


def test_demande_enorme(tmp_path, _base):
    conn = _base(tmp_path, _imus(10_000, pas=1000))
    siecle = 100 * 365 * 24 * 3600_000
    fin = T0 + 10_000_000
    r = historique.series(conn, T0 - siecle, fin, ["imu.roulis"], 10**9)["imu.roulis"]
    assert 0 < len(r["ts"]) <= historique.POINTS_MAX      # 10 000 mesures, 5 000 au plus rendues
    assert min(r["ts"]) >= fin - historique.PERIODE_MAX_MS
    assert historique.series(conn, T0 - siecle, T0 + siecle, ["imu.roulis"], 10**9)[
        "imu.roulis"]["ts"] == []                           # periode ramenee a 400 jours avant fin
    assert len(historique.trace(conn, T0 - siecle, T0 + siecle, 10**9)["ts"]) == 0
    assert len(historique.series(conn, T0, T0 + 10**7, ["imu.roulis"], -5)["imu.roulis"]["ts"]) == 1


def test_csv(tmp_path, _base):
    ev = [{"ts": T0, "t": "bms", "id": 1, "ok": 1, "tension": 48.5, "courant": 3.0,
           "soc": 90, "restant": 12.0, "cellules": [3.9, 4.0], "temps": [20, 21]},
          {"ts": T0 + 1000, "t": "bms", "id": 1}]
    conn = _base(tmp_path, ev)
    texte = "".join(historique.exporter_csv(conn, "bms", T0, T0 + 5000, "Europe/Paris"))
    lignes = list(csv.reader(io.StringIO(texte)))
    assert lignes[0] == ["ts_ms", "heure", "source", *base.COLONNES["bms"]]
    assert len(lignes) == 3
    heure = datetime.fromisoformat(lignes[1][1])
    assert heure.utcoffset() in (timedelta(hours=1), timedelta(hours=2))
    assert int(heure.timestamp() * 1000) == T0 == int(lignes[1][0])
    assert lignes[1][2] == "test"
    assert lignes[1][3:] == ["1", "1", "48.5", "3.0", "90", "12.0", "[3.9, 4.0]", "[20, 21]"]
    assert lignes[2][3:] == ["1"] + [""] * 7


def test_csv_par_lots(tmp_path, _base):
    conn = _base(tmp_path, _imus(5 * historique.LOT_CSV + 7, pas=1) +
                 [{"ts": T0, "t": "imu", "roulis": -1.0}] * 3)
    lignes = list(csv.reader(io.StringIO("".join(
        historique.exporter_csv(conn, "imu", T0, T0 + 10**6)))))
    assert len(lignes) == 1 + 5 * historique.LOT_CSV + 7 + 3   # ts identiques : aucune perte


def _client(tmp_path):
    cfg, cfgc = _config(tmp_path)
    conn = base_console.ouvrir(cfgc.dossier_console / "console.db")
    jeton = acces.ouvrir_session(conn, acces.creer_membre(conn, "Lea", maintenant_ms()),
                                 maintenant_ms())
    conn.close()
    c = TestClient(creer_app(cfg, cfgc, demarrer_direct=False), base_url="http://localhost")
    c.headers["Authorization"] = f"Bearer {jeton}"
    return c


def test_champs():
    cs = historique.champs()
    assert cs == sorted(cs) and "imu.roulis" in cs and "gps.vit" in cs
    assert "bms.cellules" not in cs and "gps.heure" not in cs and "vitesse.src" not in cs
    assert "temp.sondes" not in cs


def test_champ_inconnu(tmp_path):
    _remplir(tmp_path, _imus(3))
    with _client(tmp_path) as c:
        p = {"debut": T0, "fin": T0 + 5000}
        for champs in ("imu.x", "bms.cellules", "imu.roulis,gps.heure", "", ",", "nimporte"):
            assert c.get("/api/series", params={**p, "champs": champs}).status_code == 400
        assert c.get("/api/series", params=p).status_code == 400
        trop = ",".join(["imu.roulis"] * 21)
        assert c.get("/api/series", params={**p, "champs": trop}).status_code == 400
        ok = c.get("/api/series", params={**p, "champs": "imu.roulis,imu.tangage"})
        assert ok.status_code == 200 and set(ok.json()) == {"imu.roulis", "imu.tangage"}
        assert c.get("/api/export.csv", params={**p, "sorte": "evenements"}).status_code == 400
        assert c.get("/api/export.csv", params={**p, "sorte": "imu;x"}).status_code == 400
        assert c.get("/api/champs").json() == historique.champs()


def test_periode_invalide(tmp_path):
    _remplir(tmp_path, _imus(3))
    with _client(tmp_path) as c:
        for p in ({"debut": 5, "fin": 5}, {"debut": 9, "fin": 5}, {"debut": "a", "fin": 5},
                  {"debut": 1}, {}):
            for chemin in ("/api/trace", "/api/series?champs=imu.roulis", "/api/export.csv?sorte=imu"):
                assert c.get(chemin, params=p).status_code == 400
        assert c.get("/api/trace", params={"debut": 1, "fin": 5, "points": "x"}).status_code == 400


def test_session_exigee(tmp_path):
    _remplir(tmp_path, _imus(3))
    with _client(tmp_path) as c:
        del c.headers["Authorization"]
        for chemin in ("/api/champs", "/api/series", "/api/trace", "/api/export.csv"):
            assert c.get(chemin).status_code == 401


def test_routes_donnees(tmp_path):
    _remplir(tmp_path, _imus(10) + [
        {"ts": T0 + i, "t": "gps", "fix": 1, "lat": 43.0, "lon": 7.0} for i in range(300)])
    with _client(tmp_path) as c:
        r = c.get("/api/trace", params={"debut": T0, "fin": T0 + 5000, "points": 100})
        assert r.status_code == 200 and 0 < len(r.json()["ts"]) <= 100
        r = c.get("/api/export.csv", params={"sorte": "imu", "debut": T0, "fin": T0 + 20000})
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/csv")
        assert r.headers["content-disposition"] == (
            f'attachment; filename="imu_{T0}_{T0 + 20000}.csv"')
        assert len(r.text.strip().split("\n")) == 11
        r = c.get("/api/export.csv", params={"sorte": "vitesse", "debut": T0, "fin": T0 + 1})
        assert r.status_code == 200 and r.text.startswith("ts_ms,heure,source,src,ms,sigma")


def test_base_indisponible(tmp_path):
    with _client(tmp_path) as c:         # pas de complet.db
        p = {"debut": T0, "fin": T0 + 5000}
        for chemin, extra in (("/api/series", {"champs": "imu.roulis"}), ("/api/trace", {}),
                              ("/api/export.csv", {"sorte": "imu"})):
            r = c.get(chemin, params={**p, **extra})
            assert r.status_code == 503
            assert r.json() == {"erreur": "base indisponible, reessayer"}
