import csv
import io
import math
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


# --- R16 : batteries separees, etat a l'instant, moyenne des caps ------------------------

def _bms(n, pas=100):
    """Deux BMS au meme instant, charges differentes."""
    ev = []
    for i in range(n):
        ev.append({"ts": T0 + i * pas, "t": "bms", "id": 1, "ok": 1, "soc": 900, "tension": 4800})
        ev.append({"ts": T0 + i * pas, "t": "bms", "id": 2, "ok": 1, "soc": 800, "tension": 4700})
    return ev


def test_champs_bms_par_batterie():
    cs = historique.champs()
    assert "bms1.soc" in cs and "bms2.soc" in cs and "bms4.tension" in cs
    assert not any(c.startswith("bms.") for c in cs)
    assert "bms1.id" not in cs and "bms1.cellules" not in cs and "bms5.soc" not in cs


def test_series_bms_par_batterie(tmp_path, _base):
    conn = _base(tmp_path, _bms(1000))
    fin = T0 + 100_000
    brut = historique.series(conn, T0, fin, ["bms1.soc", "bms2.soc", "bms2.tension"], 5000)
    assert len(brut["bms1.soc"]["ts"]) == len(brut["bms2.soc"]["ts"]) == 1000
    assert set(brut["bms1.soc"]["moy"]) == {900} and set(brut["bms2.soc"]["moy"]) == {800}
    assert set(brut["bms2.tension"]["moy"]) == {4700}
    groupe = historique.series(conn, T0, fin, ["bms1.soc", "bms2.soc"], 10)
    for champ, soc in (("bms1.soc", 900), ("bms2.soc", 800)):
        s = groupe[champ]
        assert 0 < len(s["ts"]) <= 10
        assert set(s["min"]) == set(s["moy"]) == set(s["max"]) == {soc}
    for mauvais in (["bms.soc"], ["bms5.soc"], ["bms0.soc"], ["bms01.soc"], ["bms1.id"],
                    ["bms1.cellules"], ["bms1 OR 1=1.soc"]):
        with pytest.raises(ValueError):
            historique.series(conn, T0, fin, mauvais, 10)


def test_series_cap_moyenne_circulaire(tmp_path, _base):
    # tranche 0 : caps de 355,00 a 4,90 deg (passe par le nord) ; tranche 1 : 90 deg
    imu = [{"ts": T0 + i * 10, "t": "imu", "cap": (35500 + i * 10) % 36000 if i < 100 else 9000}
           for i in range(200)]
    gps = [{"ts": T0 + i * 10, "t": "gps", "fix": 1, "lat": 43.0, "lon": 7.0,
            "cap": float((350 + i) % 360) if i < 20 else 90.0} for i in range(200)]
    conn = _base(tmp_path, imu + gps)
    r = historique.series(conn, T0, T0 + 1999, ["imu.cap", "gps.cap"], 2)   # tranches de 1 s
    assert r["imu.cap"]["ts"] == [T0, T0 + 1000]
    assert r["imu.cap"]["moy"][0] == pytest.approx(35995)     # moyenne de -500..490 : -5
    assert r["imu.cap"]["moy"][1] == pytest.approx(9000)
    assert r["imu.cap"]["min"][0] == 0 and r["imu.cap"]["max"][0] == 35990
    caps = [(350 + i) % 360 for i in range(20)] + [90] * 80    # tranche 0 du gps
    sin = sum(math.sin(math.radians(c)) for c in caps) / 100
    cos = sum(math.cos(math.radians(c)) for c in caps) / 100
    assert r["gps.cap"]["moy"][0] == pytest.approx(math.degrees(math.atan2(sin, cos)) % 360)
    assert r["gps.cap"]["moy"][1] == pytest.approx(90)
    brut = historique.series(conn, T0, T0 + 1999, ["imu.cap"], 5000)["imu.cap"]
    assert brut["moy"][:3] == [35500, 35510, 35520]           # mode brut : valeurs telles quelles


def test_instant(tmp_path, _base):
    sondes = [{"rom": "28A", "c": 3100, "nom": "Batterie 1"}, {"rom": "28B", "c": 4200}]
    ev = _imus(21) + [
        {"ts": T0 + 2000, "t": "gps", "fix": 1, "lat": 43.0, "lon": 7.0},       # trop vieux
        {"ts": T0 + 12_000, "t": "bms", "id": 1, "ok": 1, "soc": 900, "temps": [281, 275]},
        {"ts": T0 + 14_000, "t": "bms", "id": 1, "ok": 1, "soc": 890, "temps": [282, 276]},
        {"ts": T0 + 13_000, "t": "bms", "id": 2, "ok": 1, "soc": 800},
        {"ts": T0 + 11_000, "t": "temp", "sondes": sondes},
        {"ts": T0 + 15_001, "t": "power", "mv": 47000, "ma": 1000, "mw": 47000},  # apres t
        {"ts": T0 + 10_000, "t": "vitesse", "src": "gps+imu", "ms": 4.5, "sigma": 0.1},
    ]
    conn = _base(tmp_path, ev)
    r = historique.instant(conn, T0 + 15_000)
    assert set(r) == {"imu", "bms1", "bms2", "temp", "vitesse"}
    assert r["imu"] == {"t": "imu", "ts": T0 + 15_000, "roulis": 15.0, "tangage": -15.0}
    assert r["bms1"] == {"t": "bms", "ts": T0 + 14_000, "id": 1, "ok": 1, "soc": 890,
                         "temps": [282, 276]}
    assert r["bms2"]["soc"] == 800 and r["bms2"]["id"] == 2
    assert r["temp"] == {"t": "temp", "ts": T0 + 11_000, "sondes": sondes}
    assert r["vitesse"]["src"] == "gps+imu" and r["vitesse"]["ms"] == 4.5   # pile 10 s avant
    # rien de plus vieux que 10 s : bms1 (14 s) pile a 10 s garde, bms2 (13 s) ecarte
    plus_tard = historique.instant(conn, T0 + 24_000)
    assert plus_tard.keys() == {"imu", "bms1", "power"}
    assert plus_tard["imu"]["ts"] == T0 + 20_000
    assert historique.instant(conn, T0 + 24_001).keys() == {"imu", "power"}
    assert historique.instant(conn, T0 - 1) == {}


def test_route_instant(tmp_path):
    _remplir(tmp_path, _imus(5))
    with _client(tmp_path) as c:
        r = c.get("/api/instant", params={"t": T0 + 3500})
        assert r.status_code == 200
        assert r.json() == {"imu": {"t": "imu", "ts": T0 + 3000, "roulis": 3.0, "tangage": -3.0}}
        for p in ({}, {"t": "x"}, {"t": "1.5"}, {"t": ""}):
            assert c.get("/api/instant", params=p).status_code == 400
        assert c.get("/api/series", params={"debut": T0, "fin": T0 + 5000,
                                            "champs": "bms.soc"}).status_code == 400
        assert c.get("/api/series", params={"debut": T0, "fin": T0 + 5000,
                                            "champs": "bms1.soc,bms2.soc"}).status_code == 200
        del c.headers["Authorization"]
        assert c.get("/api/instant", params={"t": T0}).status_code == 401


def test_instant_base_indisponible(tmp_path):
    with _client(tmp_path) as c:         # pas de complet.db
        r = c.get("/api/instant", params={"t": T0})
        assert r.status_code == 503 and r.json() == {"erreur": "base indisponible, reessayer"}


def test_trigo_de_secours():
    """sqlite compile sans fonctions mathematiques : SIN et COS viennent de Python."""
    class SansMaths:
        def __init__(self):
            self.ajoutees = {}

        def execute(self, sql):
            raise historique.sqlite3.OperationalError("no such function: SIN")

        def create_function(self, nom, n, f, deterministic=False):
            self.ajoutees[nom] = (n, f, deterministic)

    conn = SansMaths()
    historique._trigo(conn)
    assert conn.ajoutees == {"SIN": (1, math.sin, True), "COS": (1, math.cos, True)}


def test_series_cap_invalide(tmp_path, _base):
    """Route GPS invalide (-1, ecrite par le bateau quand le cap n'est pas valide) : jamais
    melee a la moyenne circulaire ; une tranche toute invalide reste a -1."""
    gps = [{"ts": T0 + i * 10, "t": "gps", "fix": 1, "lat": 43.0, "lon": 7.0,
            "cap": -1.0 if i < 100 or i % 2 else 90.0} for i in range(200)]
    conn = _base(tmp_path, gps)
    r = historique.series(conn, T0, T0 + 1999, ["gps.cap"], 2)["gps.cap"]   # tranches de 1 s
    assert r["ts"] == [T0, T0 + 1000]
    assert r["min"][0] == r["moy"][0] == r["max"][0] == -1       # tout invalide : -1
    assert r["moy"][1] == pytest.approx(90)                       # moitie invalide : 90
    assert r["min"][1] == r["max"][1] == 90


def test_bms_hors_ligne_ignore(tmp_path, _base):
    """Comme le direct (courbes et instruments) : les mesures d'un BMS a ok = 0 ne comptent
    pas ; la serie "ok" elle-meme garde toutes les lignes."""
    ev = []
    for i in range(1000):
        ok = i % 2
        ev.append({"ts": T0 + i * 100, "t": "bms", "id": 1, "ok": ok, "soc": 900 if ok else 0,
                   "tension": 4800 if ok else 0, "courant": 150 if ok else 0,
                   "cellules": [3300] if ok else [], "temps": [250] if ok else []})
    conn = _base(tmp_path, ev)
    fin = T0 + 100_000
    brut = historique.series(conn, T0, fin, ["bms1.soc", "bms1.tension", "bms1.ok"], 5000)
    assert len(brut["bms1.soc"]["ts"]) == 500 and set(brut["bms1.soc"]["moy"]) == {900}
    assert set(brut["bms1.tension"]["moy"]) == {4800}
    assert len(brut["bms1.ok"]["ts"]) == 1000
    groupe = historique.series(conn, T0, fin, ["bms1.soc", "bms1.courant", "bms1.ok"], 10)
    assert set(groupe["bms1.soc"]["min"]) == set(groupe["bms1.soc"]["moy"]) == {900}
    assert set(groupe["bms1.courant"]["moy"]) == {150}
    assert all(0.45 < m < 0.55 for m in groupe["bms1.ok"]["moy"])   # ok = 0 compte

    # a l'instant : la derniere ligne (ok = 0) dit "hors ligne", sans ses mesures
    assert historique.instant(conn, T0 + 999 * 100 + 50)["bms1"]["ok"] == 1
    hors_ligne = historique.instant(conn, T0 + 998 * 100 + 50)["bms1"]
    assert hors_ligne == {"t": "bms", "ts": T0 + 998 * 100, "id": 1, "ok": 0}


def test_csv_lot_ne_relit_pas_le_debut(tmp_path, _base):
    """Chaque lot de l'export part de la position du lot d'avant dans l'index : le travail
    de sqlite (instructions comptees, pas le temps) est le meme au premier et au dernier
    lot. Sinon l'export est quadratique en la longueur de la periode."""
    conn = _base(tmp_path, _imus(20 * historique.LOT_CSV, pas=1))
    pas_vm = 0

    def compter():
        nonlocal pas_vm
        pas_vm += 1
        return 0
    conn.set_progress_handler(compter, 100)
    travail, apres = [], None
    while True:
        pas_vm = 0
        _, apres = historique.lot_csv(conn, "imu", T0, T0 + 10**6, apres, "Europe/Paris")
        if apres is None:
            break
        travail.append(pas_vm)
    conn.set_progress_handler(None, 0)
    assert len(travail) == 20
    assert travail[-1] < 2 * travail[0], travail
