import asyncio
import json

from hydro_serveur import base, presence
from hydro_serveur.collecteur import Collecteur

from test_collecteur import Banc, attendre, executer, lire_jusqua

MIN = 60_000
T0 = 1_797_000_000_000


def _base(tmp_path, *changements):
    conn = base.ouvrir(tmp_path / "c.db")
    with conn:
        base.inserer(conn, [{"t": "presence", "ts": T0 + m * MIN, "en_ligne": e, "reseau": "wifi"}
                            for m, e in changements], "serveur")
    return conn


def _resume(periodes):
    return [((p["debut_ms"] - T0) // MIN, (p["fin_ms"] - T0) // MIN, p["en_ligne"])
            for p in periodes]


def test_periodes(tmp_path):
    conn = _base(tmp_path, (0, True), (10, False), (30, True), (40, None), (50, False))
    tout = presence.periodes(conn, T0 - 5 * MIN, T0 + 60 * MIN)
    assert _resume(tout) == [(0, 10, True), (10, 30, False), (30, 40, True), (40, 50, None),
                             (50, 60, False)]
    assert tout[0]["reseau"] == "wifi"
    # l'etat d'avant le debut demande compte ; rien apres la fin
    assert _resume(presence.periodes(conn, T0 + 15 * MIN, T0 + 35 * MIN)) == [
        (15, 30, False), (30, 35, True)]
    assert presence.periodes(conn, T0 - 9 * MIN, T0 - 5 * MIN) == []
    conn.close()


def test_arret_bref_du_serveur_oublie(tmp_path):
    conn = _base(tmp_path, (0, True), (10, None), (11, True), (20, None), (21, False))
    assert _resume(presence.periodes(conn, T0, T0 + 30 * MIN)) == [(0, 21, True), (21, 30, False)]
    conn.close()


def test_trou_au_demarrage(tmp_path):
    conn = _base(tmp_path, (0, True))
    with conn:
        base.regler(conn, presence.VIVANT, str(T0 + 7 * MIN))
    assert presence.trou(conn, T0 + 90 * MIN)["ts"] == T0 + 7 * MIN
    assert presence.trou(conn, T0 + 3 * MIN)["ts"] == T0 + 3 * MIN     # horloge en retard
    conn.close()
    conn = _base(tmp_path / "vide")
    assert presence.trou(conn, T0) is None
    conn.close()


def test_collecteur_note_en_ligne_et_hors_ligne(tmp_path):
    async def scenario(banc: Banc):
        r = await banc.client("complet")
        await banc.brancher()
        assert (await banc.cmd("etat"))["en_ligne"] is True
        await banc.sim.arreter()
        lus = await lire_jusqua(r, lambda e: e["t"] == "presence" and e["en_ligne"] is False, 8.0)
        coupe = next(e for e in lus if e["t"] == "liaison" and not e["connecte"])
        assert lus[-1]["ts"] <= coupe["ts"]          # depuis le dernier signe de vie
        assert (await banc.cmd("etat"))["en_ligne"] is False
        await banc.col.arreter()
        # le serveur repart : etat inconnu depuis l'arret, puis hors ligne de nouveau
        col2 = Collecteur(banc.config)
        await col2.demarrer()
        try:
            async def hors_ligne():
                return (await banc.cmd("etat", col2))["en_ligne"] is False
            await attendre(hors_ligne, 8.0)
        finally:
            await col2.arreter()
        suite = [json.loads(j)["en_ligne"] for (j,) in banc.complet(
            "SELECT json FROM evenements WHERE t = 'presence' ORDER BY rowid")]
        assert suite == [True, False, None, False]
    executer(tmp_path, scenario)


def test_sondage_4g_reste_en_ligne(tmp_path):
    """En 4G sans spectateur le lien est coupe expres : le bateau reste en ligne."""
    async def scenario(banc: Banc):
        r = await banc.client("complet")
        await banc.brancher()
        await lire_jusqua(r, lambda e: e["t"] == "liaison" and not e["connecte"])
        await asyncio.sleep(0.5)
        assert (await banc.cmd("etat"))["en_ligne"] is True
        assert banc.sim.connexions >= 2
    executer(tmp_path, scenario, reseau="4g", sondage_s=0.1)
