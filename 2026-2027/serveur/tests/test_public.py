import sqlite3

from hydro_serveur.base import inserer, ouvrir
from hydro_serveur.public import FiltrePublic, inserer_public, ouvrir_public, rafraichir
from hydro_serveur.sorties import creer_direct, lister, publier

MIN = 60_000
ENERGIE = {"soc", "tension", "courant", "restant", "cellules", "mv", "ma", "mw"}
TOUT = [
    {"t": "bms", "ts": 1, "id": 1, "ok": 1, "tension": 5000, "courant": 10, "soc": 800, "restant": 1,
     "cellules": [3300], "temps": [251]},
    {"t": "power", "ts": 1, "mv": 12000, "ma": 500, "mw": 6000},
    {"t": "sim", "ts": 1, "signal": 20}, {"t": "reseau", "ts": 1, "actif": "4g"},
    {"t": "mouv", "ts": 1, "acc_avant": 3}, {"t": "hello", "ts": 1}, {"t": "sms", "ts": 1, "texte": "x"},
    {"t": "alerte", "ts": 1, "code": 1}, {"t": "log", "ts": 1, "texte": "x"}, {"t": "pilot", "ts": 1, "ok": 1},
    {"t": "gps", "ts": 1, "fix": 1, "lat": 43.7, "lon": 7.4, "vit": 2.0, "cap": -1.0, "alt": 3.0, "heure": "x"},
    {"t": "imu", "ts": 1, "roulis": 1, "tangage": 2, "cap": 3, "precision": 3, "incertitude": 4},
    {"t": "vitesse", "ts": 1, "src": "gps", "ms": 2.0, "sigma": 0.1},
]


def test_aucun_champ_energie():
    f = FiltrePublic(frozenset(), "Batterie")
    sortis = [p for ev in TOUT for p in f.filtrer(ev)]
    assert {p["t"] for p in sortis} == {"gps", "imu", "vitesse", "batteries"}
    assert all(not (set(p) & ENERGIE) for p in sortis)
    assert [p for p in sortis if p["t"] == "gps"][0] == {"t": "gps", "ts": 1, "lat": 43.7, "lon": 7.4, "vit": 2.0}


def test_batteries():
    f = FiltrePublic(frozenset({"28AA"}), "Batterie")
    [b] = f.filtrer({"t": "bms", "ts": 1000, "id": 1, "temps": [251, 262]})
    assert b == {"t": "batteries", "ts": 1000, "max": 26.2,
                 "liste": [{"nom": "Batterie 1 - capteur 1", "c": 25.1}, {"nom": "Batterie 1 - capteur 2", "c": 26.2}]}
    [b] = f.filtrer({"t": "temp", "ts": 2000, "sondes": [
        {"rom": "28AA", "c": 3050}, {"rom": "28BB", "c": 2000, "nom": "Batterie arriere"},
        {"rom": "28CC", "c": 4000, "nom": "Moteur"}]})
    assert {x["nom"] for x in b["liste"]} == {"28AA", "Batterie arriere", "Batterie 1 - capteur 1", "Batterie 1 - capteur 2"}
    assert b["max"] == 30.5


def test_batterie_perimee():
    f = FiltrePublic(frozenset(), "Batterie")
    f.filtrer({"t": "bms", "ts": 0, "id": 1, "temps": [251]})
    assert f.filtrer({"t": "temp", "ts": 31_000, "sondes": []}) == []


def test_sans_ts_entier_et_gps_incomplets():
    f = FiltrePublic(frozenset(), "Batterie")
    assert f.filtrer({"t": "gps", "fix": 1, "lat": 1.0, "lon": 2.0}) == []
    assert f.filtrer({"t": "gps", "ts": 1.5, "fix": 1, "lat": 1.0, "lon": 2.0}) == []
    assert f.filtrer({"t": "gps", "ts": 1, "fix": 1, "lat": 1.0}) == []
    assert f.filtrer({"t": "gps", "ts": 1, "fix": 0, "lat": 1.0, "lon": 2.0}) == []
    assert f.filtrer({"t": "gps", "ts": 1, "fix": 1, "lat": 1.0, "lon": 2.0, "cap": 0.0}) == [
        {"t": "gps", "ts": 1, "lat": 1.0, "lon": 2.0, "cap": 0.0}]
    assert f.filtrer({"t": "vitesse", "ts": 1, "ms": None}) == []
    assert f.filtrer({"t": "liaison", "ts": 1, "connecte": True, "dernier_ms": 5, "ip": "x"}) == [
        {"t": "liaison", "ts": 1, "connecte": True, "dernier_ms": 5}]
    assert f.filtrer({"t": "direct", "ts": 1, "allume": True, "x": 1}) == [{"t": "direct", "ts": 1, "allume": True}]


def test_bms_invalide_ignore():
    f = FiltrePublic(frozenset(), "Batterie")
    assert f.filtrer({"t": "bms", "ts": 1, "id": 1, "ok": 0, "temps": [251]}) == []


def _complet(tmp_path):
    c = ouvrir(tmp_path / "c.db")
    with c:
        inserer(c, [{"t": "gps", "ts": MIN * m, "fix": 1, "lat": 43.73 + m * 1e-4, "lon": 7.42, "vit": 2.0}
                    for m in range(0, 21)], "direct")
    return c


def _minutes(p):
    return [r["ts"] // MIN for r in p.execute("SELECT ts FROM gps ORDER BY ts")]


def test_rafraichir(tmp_path):
    c = _complet(tmp_path)
    p = ouvrir_public(tmp_path / "p.db")
    sid = creer_direct(c, 5 * MIN, 10 * MIN, "Europe/Paris")
    rafraichir(c, p, 0, 20 * MIN, frozenset(), "Batterie", None)
    assert _minutes(p) == [5, 6, 7, 8, 9, 10]
    assert p.execute("SELECT COUNT(*) FROM sorties").fetchone()[0] == 1
    publier(c, sid, False)
    rafraichir(c, p, 0, 20 * MIN, frozenset(), "Batterie", None)
    assert _minutes(p) == []
    assert p.execute("SELECT COUNT(*) FROM sorties").fetchone()[0] == 0


def test_rafraichir_direct(tmp_path):
    c = _complet(tmp_path)
    p = ouvrir_public(tmp_path / "p.db")
    rafraichir(c, p, 0, 20 * MIN, frozenset(), "Batterie", 15 * MIN)
    assert _minutes(p) == [15, 16, 17, 18, 19, 20]
    rafraichir(c, p, 0, 20 * MIN, frozenset(), "Batterie", 25 * MIN)
    assert _minutes(p) == []


def test_rafraichir_zones_qui_se_chevauchent(tmp_path):
    c = _complet(tmp_path)
    p = ouvrir_public(tmp_path / "p.db")
    creer_direct(c, 5 * MIN, 10 * MIN, "Europe/Paris")
    rafraichir(c, p, 0, 20 * MIN, frozenset(), "Batterie", 8 * MIN)
    assert _minutes(p) == [5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20]


def test_inserer_public_ignore_liaison_et_direct(tmp_path):
    p = ouvrir_public(tmp_path / "p.db")
    n = inserer_public(p, [{"t": "liaison", "ts": 1, "connecte": True},
                           {"t": "direct", "ts": 1, "allume": True},
                           {"t": "vitesse", "ts": 1, "ms": 2.0}])
    assert n == 1


def test_aucune_energie_dans_public_db(tmp_path):
    c = _complet(tmp_path)
    with c:
        inserer(c, [
            {"t": "bms", "ts": 6 * MIN, "id": 1, "ok": 1, "tension": 5123987, "courant": 4567890121, "soc": 7771234,
             "restant": 8881357, "cellules": [3311246, 3322468], "temps": [251]},
            {"t": "power", "ts": 6 * MIN, "mv": 1234597, "ma": 6789012, "mw": 9990123}], "direct")
    sid = creer_direct(c, 5 * MIN, 10 * MIN, "Europe/Paris")
    assert [s["publiee"] for s in lister(c) if s["id"] == sid] == [1]
    p = ouvrir_public(tmp_path / "p.db")
    rafraichir(c, p, 0, 20 * MIN, frozenset(), "Batterie", None)
    assert p.execute("SELECT COUNT(*) FROM batteries").fetchone()[0] == 1
    interdits = ["5123987", "4567890121", "7771234", "8881357", "3311246", "3322468", "1234597", "6789012", "9990123"] + sorted(ENERGIE)
    tables = [r[0] for r in p.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
    for table in tables:
        colonnes = [r[1] for r in p.execute(f"PRAGMA table_info({table})")]
        assert not (set(colonnes) & ENERGIE) and table not in ("bms", "power")
        for ligne in p.execute(f"SELECT * FROM {table}"):
            texte = " ".join(str(v) for v in tuple(ligne))
            for mot in interdits:
                assert mot not in texte, (table, mot, texte)
