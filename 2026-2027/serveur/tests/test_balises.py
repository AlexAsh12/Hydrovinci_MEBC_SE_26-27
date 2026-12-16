"""Balises du parcours : base, commandes du collecteur, copie publique, site."""
from contextlib import closing

import pytest
from starlette.testclient import TestClient

from hydro_serveur import balises, base, public
from hydro_serveur.site.app import creer_app

from test_collecteur import Collecteur, executer
from test_site import _config

BOUEE = {"nom": "Bouée 1", "lat": 43.735, "lon": 7.425, "couleur": "jaune"}


@pytest.fixture
def conn(tmp_path):
    with closing(base.ouvrir(tmp_path / "complet.db")) as c:
        yield c


def test_ajouter_modifier_supprimer(conn):
    balises.ajouter(conn, [BOUEE, {**BOUEE, "nom": "  Porte  ", "lat": 43, "couleur": "rouge"}])
    un, deux = balises.lister(conn)
    assert un == {"id": un["id"], **BOUEE} and deux["nom"] == "Porte"
    balises.modifier(conn, un["id"], {**BOUEE, "lon": 7.5})
    assert balises.lister(conn)[0]["lon"] == 7.5
    balises.supprimer(conn, un["id"])
    assert [b["nom"] for b in balises.lister(conn)] == ["Porte"]
    balises.supprimer(conn, None)
    assert balises.lister(conn) == []
    for action in (lambda: balises.modifier(conn, 99, BOUEE), lambda: balises.supprimer(conn, 99)):
        with pytest.raises(balises.ErreurBalise):
            action()


@pytest.mark.parametrize("faux", [
    {"nom": ""}, {"nom": " "}, {"nom": "x" * 41}, {"nom": 3}, {"nom": "a\nb"}, {"lat": 86}, {"lat": "43"},
    {"lat": True}, {"lat": float("nan")}, {"lon": -181}, {"lon": None}, {"couleur": "rose"},
    {"couleur": ["jaune"]}])
def test_balise_refusee_sans_rien_garder(conn, faux):
    with pytest.raises(balises.ErreurBalise):
        balises.ajouter(conn, [BOUEE, {**BOUEE, **faux}])
    assert balises.lister(conn) == []


def test_liste_bornee(conn):
    for liste in (None, [], "x", [3]):
        with pytest.raises(balises.ErreurBalise):
            balises.ajouter(conn, liste)
    balises.ajouter(conn, [BOUEE] * balises.NOMBRE_MAX)
    with pytest.raises(balises.ErreurBalise):
        balises.ajouter(conn, [BOUEE])


def test_commandes_et_copie_publique(tmp_path):
    """Rien dans public.db sans l'accord de l'equipe, et plus rien des qu'elle le retire."""
    async def scenario(banc):
        def publiques():
            return [tuple(l) for l in banc.public("SELECT nom, lat, lon, couleur FROM balises")]
        assert await banc.cmd("balises") == {"ok": True, "balises": [], "publiques": False}
        r = await banc.cmd("balises_ajouter", balises=[BOUEE])
        ident = r["balises"][0]["id"]
        assert r["ok"] and not r["publiques"] and publiques() == []
        assert (await banc.cmd("balises_publiques", publiques=True))["publiques"] is True
        assert publiques() == [tuple(BOUEE.values())]
        await banc.cmd("balise_modifier", id=ident, **{**BOUEE, "couleur": "vert"})
        assert publiques()[0][3] == "vert"
        for faux in ({"cmd": "balise_modifier", "id": ident, "nom": "x"},
                     {"cmd": "balise_supprimer", "id": "1"}, {"cmd": "balises_ajouter"},
                     {"cmd": "balises_publiques", "publiques": 1}):
            rep = await banc.cmd(**faux)
            assert rep["ok"] is False and rep["erreur"]
        # garde apres un redemarrage
        await banc.col.arreter()
        banc.col = Collecteur(banc.config)
        await banc.col.demarrer()
        assert (await banc.cmd("balises"))["publiques"] is True and len(publiques()) == 1
        await banc.cmd("balises_publiques", publiques=False)
        assert publiques() == [] and len((await banc.cmd("balises"))["balises"]) == 1
        assert (await banc.cmd("balises_vider"))["balises"] == []
    executer(tmp_path, scenario)


def test_site(tmp_path):
    cfg, cfgs = _config(tmp_path)
    with closing(public.ouvrir_public(cfg.base_publique)) as conn:
        public.remplacer_balises(conn, [{"id": 4, **BOUEE}])
    with TestClient(creer_app(cfg, cfgs)) as c:
        assert c.get("/api/balises").json() == [BOUEE]
        assert c.post("/api/balises").status_code == 405
