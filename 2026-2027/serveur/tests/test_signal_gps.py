import json

from hydro_serveur import base, presence, signal_gps
from hydro_serveur.public import FiltrePublic

from test_collecteur import executer, lire_jusqua

T0 = 1_797_000_000_000


def _sim(s, fix=0, **champs):
    return {"t": "sim", "ts": T0 + round(s * 1000), "fix": fix, **champs}


def _suivre(*evs):
    suivi = signal_gps.Suivi()
    return [((r["ts"] - T0) / 1000, r["signal"]) for ev in evs if (r := suivi.voir(ev))]


def test_etats():
    assert signal_gps.lire({"fix": 1, "sats": 0}) == "position"
    assert signal_gps.lire({"fix": 0, "sats": 3}) == "satellites"
    assert signal_gps.lire({"fix": 0, "sats": 0}) == "rien"
    for ev in ({"fix": 0}, {"fix": 0, "sats": -1}, {"sats": "3"}, {}):
        assert signal_gps.lire(ev) == "perdu"


def test_changements_qui_durent():
    # enregistre depuis le debut du changement, une seule fois
    assert _suivre(*[_sim(s, 1) for s in range(20)], *[_sim(s, sats=2) for s in range(20, 40)]) == [
        (0, "position"), (20, "satellites")]
    # perte de 5 s : ignoree
    assert _suivre(*[_sim(s, int(not 15 <= s < 20)) for s in range(40)]) == [(0, "position")]
    # satellites qui vont et viennent : la perte de position compte quand meme, une fois
    perdu = _suivre(*[_sim(s, 1) for s in range(12)], *[_sim(s, sats=s % 2) for s in range(12, 40)])
    assert [p[0] for p in perdu] == [0, 12]


def test_bateau_hors_ligne_puis_de_retour():
    suivi = signal_gps.Suivi()
    assert suivi.couper(T0) is None                       # rien de connu : rien a ecrire
    assert [r for s in range(12) if (r := suivi.voir(_sim(s, 1)))]
    assert suivi.couper(T0 + 12_000) == {"t": "signal_gps", "ts": T0 + 12_000, "signal": None}
    assert suivi.couper(T0 + 13_000) is None
    assert [r["ts"] for s in range(60, 80) if (r := suivi.voir(_sim(s, 1)))] == [T0 + 60_000]


def test_periodes_et_trou(tmp_path):
    conn = base.ouvrir(tmp_path / "c.db")
    with conn:
        base.inserer(conn, [{"t": "signal_gps", "ts": T0, "signal": "position"},
                            {"t": "presence", "ts": T0 + 5, "en_ligne": True},
                            {"t": "signal_gps", "ts": T0 + 600_000, "signal": "rien"}], "serveur")
        base.regler(conn, presence.VIVANT, str(T0 + 700_000))
    sorte = (signal_gps.TYPE, signal_gps.CHAMP)
    assert [(p["debut_ms"] - T0, p["fin_ms"] - T0, p["signal"])
            for p in presence.periodes(conn, T0, T0 + 900_000, *sorte)] == [
        (0, 600_000, "position"), (600_000, 900_000, "rien")]
    assert presence.trou(conn, T0 + 900_000, *sorte) == {
        "t": "signal_gps", "ts": T0 + 700_000, "signal": None}
    conn.close()


def test_jamais_public():
    assert FiltrePublic({}, "").filtrer({"t": "signal_gps", "ts": T0, "signal": "rien"}) == []


def test_collecteur_enregistre(tmp_path, monkeypatch):
    monkeypatch.setattr(signal_gps, "DUREE_MIN_MS", 0)

    async def scenario(banc):
        r = await banc.client("complet")
        await banc.brancher()
        banc.col._sur_evenement(_sim(0, sats=4), False)
        await lire_jusqua(r, lambda e: e["t"] == "signal_gps" and e["signal"] == "satellites")
        await banc.sim.arreter()
        await lire_jusqua(r, lambda e: e["t"] == "signal_gps" and e["signal"] is None, 8.0)
        await banc.col.vider()
        suite = [json.loads(j)["signal"] for (j,) in banc.complet(
            "SELECT json FROM evenements WHERE t = 'signal_gps' ORDER BY rowid")]
        assert suite == ["satellites", None]
    executer(tmp_path, scenario)
