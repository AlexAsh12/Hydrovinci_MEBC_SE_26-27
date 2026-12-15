from contextlib import closing

import pytest
from outils import boite_synthetique, ecrire_boite

from hydro_serveur.base import inserer, lire, ouvrir
from hydro_serveur.importation import ErreurImport, dater, fichiers, importer

D = 1_797_000_000_000
NOM = "boite_000001_20261212-195919.jsonl"
NOM2 = "boite_000002_20261212-205919.jsonl"


def test_import_simple(tmp_path):
    lignes = boite_synthetique(up0=1000, n=10)
    p = ecrire_boite(tmp_path / "src", NOM, lignes)
    with closing(ouvrir(tmp_path / "c.db")) as c:
        r = importer(c, p, tmp_path / "arch", 0)
        assert r.statut == "importe"
        assert (tmp_path / "arch" / NOM).read_bytes() == p.read_bytes()
        imu = lire(c, 0, 2**62, ["imu"])
        assert len(imu) == 10 and all(e["ts"] == 1000 + 200 * (i + 1) + D for i, e in enumerate(imu))
        assert r.plages == [(1000 + D, 1000 + 2000 + D)]
        f = fichiers(c)[0]
        assert f["numero"] == 1 and f["origine"] == "horloge" and f["a_dater"] is False
        assert (f["ts_debut"], f["ts_fin"]) == (1000 + D, 3000 + D)


def test_deja_la(tmp_path):
    p = ecrire_boite(tmp_path / "src", NOM, boite_synthetique(n=10))
    with closing(ouvrir(tmp_path / "c.db")) as c:
        r1 = importer(c, p, tmp_path / "arch", 0)
        r2 = importer(c, p, tmp_path / "arch", 5)
        assert r2.statut == "deja_la" and r2.fichier_id == r1.fichier_id and r2.plages == []
        assert len(lire(c, 0, 2**62, ["imu"])) == 10
        assert len(fichiers(c)) == 1


def test_jsonl_puis_gz(tmp_path):   # point a surveiller 3
    lignes = boite_synthetique(n=20)
    p1 = ecrire_boite(tmp_path / "a", NOM, lignes[:11])
    p2 = ecrire_boite(tmp_path / "b", NOM + ".gz", lignes, gz=True)
    with closing(ouvrir(tmp_path / "c.db")) as c:
        importer(c, p1, tmp_path / "arch", 0)
        assert importer(c, p2, tmp_path / "arch", 0).statut == "remplace"
        assert len(lire(c, 0, 2**62, ["imu"])) == 20
        assert sorted(x.name for x in (tmp_path / "arch").iterdir()) == [NOM, NOM + ".gz"]
        assert len(fichiers(c)) == 1 and fichiers(c)[0]["ts_fin"] == 1000 + 4000 + D


def test_partiel_apres_complet(tmp_path):   # ruling R10
    lignes = boite_synthetique(n=20)
    p1 = ecrire_boite(tmp_path / "a", NOM + ".gz", lignes, gz=True)
    p2 = ecrire_boite(tmp_path / "b", NOM, lignes[:11])
    with closing(ouvrir(tmp_path / "c.db")) as c:
        importer(c, p1, tmp_path / "arch", 0)
        r = importer(c, p2, tmp_path / "arch", 0)
        assert r.statut == "deja_la" and r.plages == []
        assert len(lire(c, 0, 2**62, ["imu"])) == 20
        assert fichiers(c)[0]["ts_fin"] == 1000 + 4000 + D
        assert (tmp_path / "arch" / NOM).read_bytes() == p2.read_bytes()


def test_remplace_le_direct(tmp_path):
    p = ecrire_boite(tmp_path / "src", NOM, boite_synthetique(up0=1000, n=10))
    with closing(ouvrir(tmp_path / "c.db")) as c:
        with c:
            inserer(c, [{"t": "imu", "ts": D + 1500, "roulis": 99},
                        {"t": "imu", "ts": D + 999_999, "roulis": 98}], "direct")
        importer(c, p, tmp_path / "arch", 0)
        imu = lire(c, 0, 2**62, ["imu"])
        assert len(imu) == 11
        assert [e["roulis"] for e in imu if e["ts"] == D + 999_999] == [98]
        assert not [e for e in imu if e["ts"] == D + 1500]
        assert c.execute("SELECT COUNT(*) FROM imu WHERE source='boite'").fetchone()[0] == 10


def test_a_dater_puis_dater(tmp_path):
    lignes = boite_synthetique(up0=1000, n=10, synchro=0)
    with closing(ouvrir(tmp_path / "c.db")) as c:
        r = importer(c, ecrire_boite(tmp_path / "s", NOM, lignes), tmp_path / "arch", 0)
        assert r.statut == "a_dater" and lire(c, 0, 2**62) == []
        assert fichiers(c)[0]["a_dater"] is True
        plages = dater(c, r.fichier_id, 1_797_100_000_000, tmp_path / "arch")
        imu = lire(c, 0, 2**62, ["imu"])
        assert imu[0]["ts"] == 1_797_100_000_000 + 200
        assert plages == [(1_797_100_000_000, 1_797_100_000_000 + 2000)]
        f = fichiers(c)[0]
        assert f["origine"] == "main" and f["a_dater"] is False


def test_heure_venue_du_fichier_voisin(tmp_path):
    with closing(ouvrir(tmp_path / "c.db")) as c:
        r2 = importer(c, ecrire_boite(tmp_path / "s", NOM2,
                                      boite_synthetique(up0=3000, n=10, synchro=0, numero=2)),
                      tmp_path / "arch", 0)
        assert r2.statut == "a_dater"
        r1 = importer(c, ecrire_boite(tmp_path / "s", NOM, boite_synthetique(up0=1000, n=10)),
                      tmp_path / "arch", 0)
        assert r1.statut == "importe"
        imu = lire(c, 0, 2**62, ["imu"])
        assert len(imu) == 20
        assert any(e["ts"] == 3000 + 200 + D for e in imu)
        assert (3000 + D, 3000 + 2000 + D) in r1.plages
        assert r1.plages == [(1000 + D, 3000 + D), (3000 + D, 5000 + D)]
        assert [f["a_dater"] for f in fichiers(c)] == [False, False]


def test_dater_refuse_si_horloge(tmp_path):
    with closing(ouvrir(tmp_path / "c.db")) as c:
        r = importer(c, ecrire_boite(tmp_path / "s", NOM, boite_synthetique()), tmp_path / "arch", 0)
        with pytest.raises(ErreurImport):
            dater(c, r.fichier_id, 5, tmp_path / "arch")


def test_dater_fichier_inconnu(tmp_path):
    with closing(ouvrir(tmp_path / "c.db")) as c:
        with pytest.raises(ErreurImport, match="inconnu"):
            dater(c, 42, 5, tmp_path / "arch")


def test_nom_refuse(tmp_path):
    p = tmp_path / "photo.jpg"
    p.write_text("x")
    with closing(ouvrir(tmp_path / "c.db")) as c:
        with pytest.raises(ErreurImport):
            importer(c, p, tmp_path / "arch", 0)


def test_fichier_vide_ou_absent(tmp_path):
    vide = ecrire_boite(tmp_path / "s", NOM, [])
    with closing(ouvrir(tmp_path / "c.db")) as c:
        with pytest.raises(ErreurImport, match="vide"):
            importer(c, vide, tmp_path / "arch", 0)
        with pytest.raises(ErreurImport, match="vide"):
            importer(c, tmp_path / "s" / NOM2, tmp_path / "arch", 0)


def test_gz_tronque(tmp_path):   # point a surveiller 1
    p = ecrire_boite(tmp_path / "s", NOM + ".gz", boite_synthetique(n=300), gz=True, tronquer=10)
    with closing(ouvrir(tmp_path / "c.db")) as c:
        r = importer(c, p, tmp_path / "arch", 0)
        assert r.statut == "importe"
        assert 0 < len(lire(c, 0, 2**62, ["imu"])) <= 300
        assert (tmp_path / "arch" / (NOM + ".gz")).read_bytes() == p.read_bytes()


def test_synchro_au_milieu_du_fichier(tmp_path):   # point a surveiller 2
    lignes = [
        {"ts": 50, "up": 0, "t": "session", "version": 1, "numero": 1, "horloge_synchro": 0},
        {"ts": 100, "up": 100, "t": "imu", "roulis": 1},
        {"ts": 200, "up": 200, "t": "imu", "roulis": 2},
        {"ts": D + 300, "up": 300, "t": "horloge", "synchro": 1},
        {"ts": D + 400, "up": 400, "t": "imu", "roulis": 3},
        {"ts": D + 500, "up": 500, "t": "imu", "roulis": 4},
    ]
    with closing(ouvrir(tmp_path / "c.db")) as c:
        importer(c, ecrire_boite(tmp_path / "s", NOM, lignes), tmp_path / "arch", 0)
        assert [e["ts"] for e in lire(c, 0, 2**62, ["imu"])] == [D + 100, D + 200, D + 400, D + 500]


def test_collision_archive(tmp_path):
    arch = tmp_path / "arch"
    arch.mkdir()
    (arch / NOM).write_bytes(b"autre contenu")
    p = ecrire_boite(tmp_path / "s", NOM, boite_synthetique())
    with closing(ouvrir(tmp_path / "c.db")) as c:
        importer(c, p, arch, 0)
        noms = sorted(x.name for x in arch.iterdir())
        assert len(noms) == 2 and (arch / NOM).read_bytes() == b"autre contenu"
        autre = [n for n in noms if n != NOM][0]
        assert autre.startswith("boite_000001_20261212-195919_") and autre.endswith(".jsonl")
        assert (arch / autre).read_bytes() == p.read_bytes()
        # reimport : rien de plus dans l'archive
        importer(c, p, arch, 0)
        assert len(list(arch.iterdir())) == 2


def test_reconstruction_depuis_archive_sha8(tmp_path):
    arch = tmp_path / "arch"
    arch.mkdir()
    (arch / NOM).write_bytes(b"autre contenu")
    p = ecrire_boite(tmp_path / "s", NOM, boite_synthetique())
    with closing(ouvrir(tmp_path / "c.db")) as c:
        importer(c, p, arch, 0)
    sha8 = [x for x in arch.iterdir() if x.name != NOM][0]
    with closing(ouvrir(tmp_path / "neuve.db")) as neuve:
        r = importer(neuve, sha8, arch, 0)
        assert r.statut == "importe" and len(lire(neuve, 0, 2**62, ["imu"])) == 10
        assert fichiers(neuve)[0]["nom"] == sha8.name and len(list(arch.iterdir())) == 2


def boite_abimee(**options) -> list[dict]:
    """Boite synthetique avec des lignes abimees de toutes les facons connues."""
    lignes = boite_synthetique(**options)
    lignes[1]["roulis"] = [1, 2]           # liste dans une colonne numerique (imu a up0 + 200)
    lignes[3]["roulis"] = 10**30           # entier trop grand pour sqlite (imu a up0 + 400)
    lignes[4]["ts"] = "x"                  # ts mal forme : retire, la ligne reste
    lignes.append({"up": 10**30, "t": "imu", "roulis": 7})   # up hors limites : ligne ignoree
    lignes.append({"up": lignes[0]["up"] + 100, "t": "x\ud800"})   # t que sqlite ne sait pas ecrire
    return lignes


def test_ligne_abimee_ne_bloque_pas_le_voisin(tmp_path, caplog):   # R23
    with closing(ouvrir(tmp_path / "c.db")) as c:
        r1 = importer(c, ecrire_boite(tmp_path / "s", NOM,
                                      boite_abimee(up0=1000, n=10, synchro=0, numero=1)),
                      tmp_path / "arch", 0)
        assert r1.statut == "a_dater"
        # le voisin du meme allumage est synchronise : il date le premier, qui est reinsere
        voisin = boite_synthetique(up0=3000, n=10, numero=2)
        voisin[2]["ts"] = "x"
        r2 = importer(c, ecrire_boite(tmp_path / "s", NOM2, voisin), tmp_path / "arch", 0)
        assert r2.statut == "importe"
        assert [f["a_dater"] for f in fichiers(c)] == [False, False]
        imu = {e["ts"]: e for e in lire(c, 0, 2**62, ["imu"])}
        assert len(imu) == 20
        assert "roulis" not in imu[D + 1200] and "roulis" not in imu[D + 1400]
        assert imu[D + 1600]["roulis"] == 2 and imu[D + 3200]["roulis"] == 0
        for fid in (r1.fichier_id, r2.fichier_id):
            assert c.execute("SELECT COUNT(*) FROM imu WHERE fichier_id = ?", (fid,)).fetchone()[0] == 10
            assert c.execute("SELECT COUNT(*) FROM gps WHERE fichier_id = ?", (fid,)).fetchone()[0] == 10
        assert fichiers(c)[0]["ts_fin"] == D + 3000
        assert c.execute("SELECT COUNT(*) FROM evenements WHERE t != 'session'").fetchone()[0] == 0
    # la ligne que sqlite refuse est sautee, un seul message pour le fichier
    assert caplog.text.count("non enregistree") == 1
    assert f"{NOM} : 1 ligne(s) non enregistree(s), la premiere : ValueError" in caplog.text


def test_dater_un_fichier_abime(tmp_path):   # R23
    with closing(ouvrir(tmp_path / "c.db")) as c:
        r = importer(c, ecrire_boite(tmp_path / "s", NOM, boite_abimee(up0=1000, n=10, synchro=0)),
                     tmp_path / "arch", 0)
        assert r.statut == "a_dater"
        assert dater(c, r.fichier_id, 1_797_100_000_000, tmp_path / "arch") == [
            (1_797_100_000_000, 1_797_100_000_000 + 2000)]
        imu = lire(c, 0, 2**62, ["imu"])
        assert len(imu) == 10 and [e.get("roulis") for e in imu[:3]] == [None, None, 2]
        assert len(lire(c, 0, 2**62, ["gps"])) == 10


def test_a_dater_n_efface_jamais_le_direct(tmp_path):
    with closing(ouvrir(tmp_path / "c.db")) as c:
        with c:
            inserer(c, [{"t": "imu", "ts": 1200, "roulis": 99},
                        {"t": "imu", "ts": D + 1200, "roulis": 98}], "direct")
        r = importer(c, ecrire_boite(tmp_path / "s", NOM, boite_synthetique(up0=1000, synchro=0)),
                     tmp_path / "arch", 0)
        assert r.statut == "a_dater"
        assert sorted(e["roulis"] for e in lire(c, 0, 2**62, ["imu"])) == [98, 99]
        # reimport du meme fichier complete (remplace) : toujours a dater, le direct reste
        r = importer(c, ecrire_boite(tmp_path / "t", NOM + ".gz",
                                     boite_synthetique(up0=1000, n=20, synchro=0), gz=True),
                     tmp_path / "arch", 0)
        assert r.statut == "a_dater"
        assert sorted(e["roulis"] for e in lire(c, 0, 2**62, ["imu"])) == [98, 99]
