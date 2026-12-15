from hydro_serveur.horloge import InfoFichier, allumages, decalage_groupe, decalage_propre


def test_decalage_propre_mediane():
    ev = [{"t": "session", "up": 0, "ts": 5, "horloge_synchro": 1},
          {"t": "imu", "up": 100, "ts": 1100}, {"t": "imu", "up": 200, "ts": 1203},
          {"t": "imu", "up": 300, "ts": 1300}]
    assert decalage_propre(ev) == 1000


def test_decalage_propre_synchro_au_milieu():   # point a surveiller 2
    ev = [{"t": "session", "up": 0, "ts": 50, "horloge_synchro": 0},
          {"t": "imu", "up": 100, "ts": 150},
          {"t": "horloge", "up": 200, "ts": 9_000_200, "synchro": 1},
          {"t": "imu", "up": 300, "ts": 9_000_300}]
    assert decalage_propre(ev) == 9_000_000


def test_jamais_synchro():
    assert decalage_propre([{"t": "session", "up": 0, "ts": 0, "horloge_synchro": 0},
                            {"t": "imu", "up": 1, "ts": 1}]) is None


def test_allumages():
    f = [InfoFichier(1, 10, 0, 3600, None, None), InfoFichier(2, 11, 3600, 7200, 500, None),
         InfoFichier(3, 12, 100, 900, None, None), InfoFichier(4, 14, 0, 10, None, None)]
    assert [[x.id for x in g] for g in allumages(f)] == [[1, 2], [3], [4]]


def test_allumages_vide_et_entree_intacte():
    assert allumages([]) == []
    f = [InfoFichier(2, 11, 3600, 7200, None, None), InfoFichier(1, 10, 0, 3600, None, None)]
    g = allumages(f)
    assert [x.id for x in f] == [2, 1]
    assert [[x.id for x in grp] for grp in g] == [[1, 2]]


def test_decalage_groupe():
    a = InfoFichier(1, 10, 0, 1, None, None)
    b = InfoFichier(2, 11, 1, 2, 700, None)
    m = InfoFichier(1, 10, 0, 1, None, 42)
    assert decalage_groupe([a, b]) == (700, "horloge")
    assert decalage_groupe([m]) == (42, "main")
    assert decalage_groupe([a]) == (None, None)
    assert decalage_groupe([m, b]) == (700, "horloge")
    assert decalage_groupe([]) == (None, None)


def test_decalage_groupe_main_plus_petit_numero():
    a = InfoFichier(1, 12, 0, 1, None, 5)
    b = InfoFichier(2, 10, 0, 1, None, 9)
    assert decalage_groupe([a, b]) == (9, "main")
