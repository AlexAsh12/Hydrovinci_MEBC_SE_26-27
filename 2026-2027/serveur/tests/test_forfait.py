from datetime import datetime
from zoneinfo import ZoneInfo

from hydro_serveur import base, forfait
from hydro_serveur.forfait import GO, Forfait

PARIS = "Europe/Paris"


def ms(*a) -> int:
    return round(datetime(*a, tzinfo=ZoneInfo(PARIS)).timestamp() * 1000)


def _base(tmp_path, *compteurs):
    conn = base.ouvrir(tmp_path / "c.db")
    with conn:
        base.inserer(conn, [{"t": "reseau", "ts": ms(2026, 12, 1), "actif": "wifi"}], "direct")
        base.inserer(conn, [{"t": "reseau", "ts": t, "actif": "4g", "octets_4g": n}
                            for t, n in compteurs], "direct")
    return conn


def test_renouvellement():
    assert forfait.renouvellement(5, ms(2026, 12, 16), PARIS) == (ms(2026, 12, 5), ms(2027, 1, 5))
    assert forfait.renouvellement(20, ms(2027, 1, 3), PARIS) == (ms(2026, 12, 20), ms(2027, 1, 20))
    assert forfait.renouvellement(28, ms(2027, 3, 1), PARIS) == (ms(2027, 2, 28), ms(2027, 3, 28))


def test_reste_depuis_le_renouvellement(tmp_path):
    conn = _base(tmp_path, (ms(2026, 12, 4), 3 * GO), (ms(2026, 12, 10), 4 * GO),
                 (ms(2026, 12, 15), 5 * GO))
    b = forfait.bilan(conn, Forfait(20, 5), ms(2026, 12, 16), PARIS)
    assert b["reste_octets"] == 18 * GO and b["total_octets"] == 20 * GO
    assert b["mesure_ms"] == ms(2026, 12, 15) and b["renouvellement_ms"] == ms(2027, 1, 5)
    # consomme au-dela du forfait : zero, jamais negatif
    assert forfait.bilan(conn, Forfait(1, 5), ms(2026, 12, 16), PARIS)["reste_octets"] == 0
    conn.close()


def test_reste_recale_sur_le_compte(tmp_path):
    conn = _base(tmp_path, (ms(2026, 12, 10), 4 * GO), (ms(2026, 12, 15), 5 * GO))
    f = Forfait(20, 5, ms(2026, 12, 11), 12 * GO, 4 * GO)
    assert forfait.bilan(conn, f, ms(2026, 12, 16), PARIS)["reste_octets"] == 11 * GO
    # apres le renouvellement, le releve ne compte plus
    assert forfait.bilan(conn, f, ms(2027, 1, 6), PARIS)["reste_octets"] == 20 * GO
    assert forfait.lire(forfait.ecrire(f)) == f
    conn.close()


def test_compteur_absent_ou_reparti_de_zero(tmp_path):
    conn = _base(tmp_path)
    assert forfait.bilan(conn, Forfait(20, 5), ms(2026, 12, 16), PARIS)["reste_octets"] is None
    conn.close()
    conn = _base(tmp_path / "b", (ms(2026, 12, 4), 9 * GO), (ms(2026, 12, 15), 1 * GO))
    assert forfait.bilan(conn, Forfait(20, 5), ms(2026, 12, 16), PARIS)["reste_octets"] == 19 * GO
    conn.close()
