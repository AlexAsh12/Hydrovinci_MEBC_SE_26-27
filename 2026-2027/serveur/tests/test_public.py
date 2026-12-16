import json
from contextlib import closing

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


def mots(o):
    """Toutes les cles et chaines d'une structure JSON, a tous les niveaux."""
    if isinstance(o, dict):
        for k, v in o.items():
            yield k
            yield from mots(v)
    elif isinstance(o, list):
        for v in o:
            yield from mots(v)
    elif isinstance(o, str):
        yield o


def valeurs(o):
    if isinstance(o, dict):
        for v in o.values():
            yield from valeurs(v)
    elif isinstance(o, list):
        for v in o:
            yield from valeurs(v)
    else:
        yield o


def test_aucun_champ_energie():
    f = FiltrePublic(frozenset(), "Batterie")
    sortis = [p for ev in TOUT for p in f.filtrer(ev)]
    assert {p["t"] for p in sortis} == {"gps", "imu", "vitesse", "batteries"}
    assert all(not (set(p) & ENERGIE) for p in sortis)
    assert all(not (set(mots(p)) & ENERGIE) for p in sortis)
    assert all(v not in (5000, 10, 800, 3300, 12000, 500, 6000) for p in sortis for v in valeurs(p))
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
    assert f.filtrer({"t": "direct", "ts": 5, "allume": True, "depuis_ms": 2}) == [
        {"t": "direct", "ts": 5, "allume": True, "depuis_ms": 2}]
    assert f.filtrer({"t": "direct", "ts": 5, "allume": False, "depuis_ms": 2}) == [
        {"t": "direct", "ts": 5, "allume": False}]
    for mauvais in ("2", True, -1, 1.5, None):
        assert "depuis_ms" not in f.filtrer(
            {"t": "direct", "ts": 5, "allume": True, "depuis_ms": mauvais})[0]


MAUVAIS = [{"soc": 800, "mv": 12000}, [1], "x", True, float("nan"), float("inf")]
BOOLS_MAUVAIS = [{"soc": 800}, [1], "x", 1, 0, float("nan")]


def test_valeurs_de_mauvais_type_ne_sortent_pas():
    f = FiltrePublic(frozenset({"28AA"}), "Batterie")
    modeles = {
        "gps": ({"t": "gps", "ts": 1, "fix": 1, "lat": 1.0, "lon": 2.0, "vit": 3.0, "cap": 4.0},
                ("lat", "lon"), ("vit", "cap"), MAUVAIS),
        "imu": ({"t": "imu", "ts": 1, "roulis": 1.0, "tangage": 2.0, "cap": 3.0},
                (), ("roulis", "tangage", "cap"), MAUVAIS),
        "vitesse": ({"t": "vitesse", "ts": 1, "ms": 2.0}, ("ms",), (), MAUVAIS),
        "liaison": ({"t": "liaison", "ts": 1, "connecte": True, "dernier_ms": 5},
                    ("connecte",), (), BOOLS_MAUVAIS),
        "direct": ({"t": "direct", "ts": 1, "allume": True}, ("allume",), (), BOOLS_MAUVAIS),
    }
    for t, (modele, obligatoires, facultatives, mauvaises) in modeles.items():
        for cle in obligatoires + facultatives:
            for mauvais in mauvaises:
                sortis = f.filtrer(dict(modele, **{cle: mauvais}))
                if cle in obligatoires:
                    assert sortis == [], (t, cle, mauvais)
                else:
                    assert all(cle not in p for p in sortis), (t, cle, mauvais)
                for p in sortis:
                    texte = json.dumps(p, allow_nan=False)
                    assert "soc" not in texte and "12000" not in texte
    for mauvais in MAUVAIS + [1.5, -1]:
        [p] = f.filtrer({"t": "liaison", "ts": 1, "connecte": True, "dernier_ms": mauvais})
        assert "dernier_ms" not in p
    # temperatures non numeriques
    assert f.filtrer({"t": "bms", "ts": 1, "id": 1, "temps": [{"soc": 1}, float("nan"), True, "x"]}) == []
    assert f.filtrer({"t": "temp", "ts": 1, "sondes": [{"rom": "28AA", "c": float("nan")},
                                                          {"rom": "28AA", "c": {"mv": 1}}]}) == []


def test_bms_invalide_ignore():
    f = FiltrePublic(frozenset(), "Batterie")
    assert f.filtrer({"t": "bms", "ts": 1, "id": 1, "ok": 0, "temps": [251]}) == []


def test_id_de_batterie_entier_seulement():
    # l'id entre dans le nom public : un texte y ferait sortir n'importe quoi
    f = FiltrePublic(frozenset(), "Batterie")
    for ident in ("soc 80% 52.1V", {"x": 1}, [1], True, 1.0, None, 2**53 + 1):
        assert f.filtrer({"t": "bms", "ts": 1, "id": ident, "temps": [250]}) == [], ident
    assert f.filtrer({"t": "bms", "ts": 1, "temps": [250]}) == []
    [b] = f.filtrer({"t": "bms", "ts": 2, "id": 2, "temps": [250]})
    assert b["liste"] == [{"nom": "Batterie 2 - capteur 1", "c": 25.0}]


def test_entiers_demesures_ne_sortent_pas():
    f = FiltrePublic(frozenset({"28AA"}), "Batterie")
    enorme = 10**400
    assert f.filtrer({"t": "gps", "ts": 1, "fix": 1, "lat": enorme, "lon": 2.0}) == []
    assert f.filtrer({"t": "gps", "ts": 1, "fix": 1, "lat": 1.0, "lon": 2.0, "vit": enorme,
                      "cap": 2**53 + 1}) == [{"t": "gps", "ts": 1, "lat": 1.0, "lon": 2.0}]
    assert f.filtrer({"t": "imu", "ts": 1, "roulis": enorme, "tangage": 2**53, "cap": -2**53}) == [
        {"t": "imu", "ts": 1, "tangage": 2**53, "cap": -2**53}]
    assert f.filtrer({"t": "vitesse", "ts": 1, "ms": enorme}) == []
    assert f.filtrer({"t": "bms", "ts": 1, "id": 1, "temps": [enorme]}) == []
    assert f.filtrer({"t": "temp", "ts": 1, "sondes": [{"rom": "28AA", "c": enorme}]}) == []


def _complet(tmp_path):
    c = ouvrir(tmp_path / "c.db")
    with c:
        inserer(c, [{"t": "gps", "ts": MIN * m, "fix": 1, "lat": 43.73 + m * 1e-4, "lon": 7.42, "vit": 2.0}
                    for m in range(0, 21)], "direct")
    return c


def _minutes(p):
    return [r["ts"] // MIN for r in p.execute("SELECT ts FROM gps ORDER BY ts")]


def test_rafraichir(tmp_path):
    with closing(_complet(tmp_path)) as c, closing(ouvrir_public(tmp_path / "p.db")) as p:
        sid = creer_direct(c, 5 * MIN, 10 * MIN, "Europe/Paris")
        rafraichir(c, p, 0, 20 * MIN, frozenset(), "Batterie", None)
        assert _minutes(p) == [5, 6, 7, 8, 9, 10]
        assert p.execute("SELECT COUNT(*) FROM sorties").fetchone()[0] == 1
        publier(c, sid, False)
        rafraichir(c, p, 0, 20 * MIN, frozenset(), "Batterie", None)
        assert _minutes(p) == []
        assert p.execute("SELECT COUNT(*) FROM sorties").fetchone()[0] == 0


def test_rafraichir_direct(tmp_path):
    with closing(_complet(tmp_path)) as c, closing(ouvrir_public(tmp_path / "p.db")) as p:
        rafraichir(c, p, 0, 20 * MIN, frozenset(), "Batterie", 15 * MIN)
        assert _minutes(p) == [15, 16, 17, 18, 19, 20]
        rafraichir(c, p, 0, 20 * MIN, frozenset(), "Batterie", 25 * MIN)
        assert _minutes(p) == []


def test_rafraichir_zones_qui_se_chevauchent(tmp_path):
    with closing(_complet(tmp_path)) as c, closing(ouvrir_public(tmp_path / "p.db")) as p:
        creer_direct(c, 5 * MIN, 10 * MIN, "Europe/Paris")
        rafraichir(c, p, 0, 20 * MIN, frozenset(), "Batterie", 8 * MIN)
        assert _minutes(p) == [5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20]


def test_inserer_public_ignore_liaison_et_direct(tmp_path):
    with closing(ouvrir_public(tmp_path / "p.db")) as p:
        n = inserer_public(p, [{"t": "liaison", "ts": 1, "connecte": True},
                               {"t": "direct", "ts": 1, "allume": True},
                               {"t": "vitesse", "ts": 1, "ms": 2.0}])
        assert n == 1


def test_aucune_energie_dans_public_db(tmp_path):
    with closing(_complet(tmp_path)) as c, closing(ouvrir_public(tmp_path / "p.db")) as p:
        with c:
            inserer(c, [
                {"t": "bms", "ts": 6 * MIN, "id": 1, "ok": 1, "tension": 5123987, "courant": 4567890121, "soc": 7771234,
                 "restant": 8881357, "cellules": [3311246, 3322468], "temps": [251]},
                {"t": "power", "ts": 6 * MIN, "mv": 1234597, "ma": 6789012, "mw": 9990123}], "direct")
        sid = creer_direct(c, 5 * MIN, 10 * MIN, "Europe/Paris")
        assert [s["publiee"] for s in lister(c) if s["id"] == sid] == [1]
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


def test_rafraichir_entier_demesure_dans_complet(tmp_path):
    # une liste de complet.db garde un entier de n'importe quelle taille
    with closing(_complet(tmp_path)) as c, closing(ouvrir_public(tmp_path / "p.db")) as p:
        with c:
            inserer(c, [{"t": "bms", "ts": 6 * MIN, "id": 1, "ok": 1, "temps": [10**400, 251]}],
                    "direct")
        creer_direct(c, 5 * MIN, 10 * MIN, "Europe/Paris")
        rafraichir(c, p, 0, 20 * MIN, frozenset(), "Batterie", None)
        assert [json.loads(r[0]) for r in p.execute("SELECT liste FROM batteries")] == [
            [{"nom": "Batterie 1 - capteur 2", "c": 25.1}]]
        assert _minutes(p) == [5, 6, 7, 8, 9, 10]
