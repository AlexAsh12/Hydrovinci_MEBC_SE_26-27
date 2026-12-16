import asyncio
import collections
import json
from contextlib import asynccontextmanager

import httpx
import pytest

from hydro_serveur.console import imports
from hydro_serveur.local import Commandes, adresse_reelle, ouvrir_serveur
from outils import boite_synthetique, ecrire_boite
from test_console_actions import LOCAL, ORIGINE, TAILSCALE, _journal, attendre, console, lancer

NOM = "boite_000001_0-1.jsonl"
Usage = collections.namedtuple("Usage", "total used free")


@pytest.fixture(autouse=True)
def place_abondante(monkeypatch):
    """La place libre du dossier temporaire de la machine de test ne compte pas (sur la Pi,
    /tmp est un tmpfs plus petit que le seuil de 2000 Mo) ; les tests de place la remplacent."""
    monkeypatch.setattr(imports.shutil, "disk_usage", lambda _: Usage(10**13, 0, 10**13))


class FauxImporteur:
    """De vraies Commandes qui notent chaque requete `importer`."""

    def __init__(self, reponse=None):
        self.recues: list[dict] = []
        self.reponse = {"resultats": [{"fichier": NOM, "statut": "ok"}]} if reponse is None \
            else reponse

    async def _gerer(self, req):
        self.recues.append(req)
        return self.reponse

    async def __aenter__(self):
        self._srv = await ouvrir_serveur(LOCAL, Commandes({"importer": self._gerer}).servir)
        self.adresse = adresse_reelle(self._srv, LOCAL)
        return self

    async def __aexit__(self, *_):
        self._srv.close()
        await self._srv.wait_closed()


def _entetes(c):
    return {"Authorization": f"Bearer {c.jeton}", "Host": "localhost", "Origin": ORIGINE,
            "Tailscale-User-Login": TAILSCALE}


async def _put(c, nom, contenu):
    async with httpx.AsyncClient(timeout=10) as h:
        return await h.put(c.url + f"/api/imports/{nom}", content=contenu, headers=_entetes(c))


def _dossier(c):
    d = c.app.state.cfg.dossier_import
    d.mkdir(parents=True, exist_ok=True)
    return d


def _contenu(tmp_path):
    return ecrire_boite(tmp_path / "src", NOM, boite_synthetique()).read_bytes()


def test_envoi_complet(tmp_path):
    contenu = _contenu(tmp_path)

    async def scenario():
        async with FauxImporteur() as f:
            async with console(tmp_path, adresse_commandes=f.adresse) as c:
                r = await _put(c, NOM, contenu)
                assert r.status_code == 200
                assert r.json() == {"resultats": [{"fichier": NOM, "statut": "ok"}]}
                assert f.recues == [{"cmd": "importer"}]
                assert [p.name for p in _dossier(c).iterdir()] == [NOM]
                assert (_dossier(c) / NOM).read_bytes() == contenu
                [j] = _journal(c)
                assert (j["membre"], j["tailscale"], j["action"]) == ("Lea", TAILSCALE, "import")
                assert j["detail"] == {"nom": NOM, "taille": len(contenu),
                                       "resultat": [{"fichier": NOM, "statut": "ok"}]}
    lancer(scenario())


def test_collecteur_injoignable_le_fichier_reste(tmp_path):
    contenu = _contenu(tmp_path)

    async def scenario():
        async with console(tmp_path) as c:   # adresse des commandes : personne n'ecoute
            r = await _put(c, NOM, contenu)
            assert r.status_code == 202
            assert r.json() == {"statut": "en attente", "erreur": "collecteur injoignable"}
            assert (_dossier(c) / NOM).read_bytes() == contenu
            [j] = _journal(c)
            assert j["detail"]["erreur"] == "collecteur injoignable" and j["detail"]["nom"] == NOM
    lancer(scenario())


def test_mauvais_nom(tmp_path):
    async def scenario():
        async with FauxImporteur() as f:
            async with console(tmp_path, adresse_commandes=f.adresse) as c:
                for nom in ("photo.jpg", "..%2Fx.jsonl", "boite_1_x.jsonl", ".boite_000001_0-1.jsonl"):
                    r = await _put(c, nom, b"x")
                    assert r.status_code == 400, nom
                assert list(_dossier(c).iterdir()) == []
                assert f.recues == []
    lancer(scenario())


def test_trop_gros(tmp_path):
    async def scenario():
        async with FauxImporteur() as f:
            async with console(tmp_path, adresse_commandes=f.adresse) as c:
                host, port = c.url.removeprefix("http://").split(":")
                lecteur, ecrivain = await asyncio.open_connection(host, int(port))
                entetes = {**_entetes(c), "Content-Length": str(600 * 1024 * 1024)}
                tete = f"PUT /api/imports/{NOM} HTTP/1.1\r\n" + "".join(
                    f"{k}: {v}\r\n" for k, v in entetes.items()) + "\r\n"
                ecrivain.write(tete.encode())   # aucun octet de corps n'est envoye
                await ecrivain.drain()
                ligne = await asyncio.wait_for(lecteur.readline(), 5)
                assert b" 413 " in ligne
                ecrivain.close()
                assert list(_dossier(c).iterdir()) == []
                assert f.recues == []
    lancer(scenario())


def test_trop_gros_sans_content_length(tmp_path, monkeypatch):
    monkeypatch.setattr(imports, "LIMITE_OCTETS", 3000)

    async def corps():
        for _ in range(10):
            yield b"x" * 1000

    async def scenario():
        async with FauxImporteur() as f:
            async with console(tmp_path, adresse_commandes=f.adresse) as c:
                r = await _put(c, NOM, corps())   # transfert par morceaux, sans Content-Length
                assert r.status_code == 413
                assert list(_dossier(c).iterdir()) == []
                assert f.recues == []
    lancer(scenario())


def test_coupure(tmp_path):
    async def corps():
        yield b"x" * 1000
        await asyncio.sleep(0.2)
        raise RuntimeError("coupure")

    async def scenario():
        async with FauxImporteur() as f:
            async with console(tmp_path, adresse_commandes=f.adresse) as c:
                with pytest.raises(Exception):
                    await _put(c, NOM, corps())
                await attendre(lambda: any(j["action"] == "import" for j in _journal(c)))
                assert list(_dossier(c).iterdir()) == []   # ni .part ni fichier final
                assert f.recues == []
    lancer(scenario())


def test_doublon(tmp_path):
    contenu = _contenu(tmp_path)

    async def scenario():
        async with FauxImporteur() as f:
            async with console(tmp_path, adresse_commandes=f.adresse) as c:
                assert (await _put(c, NOM, contenu)).status_code == 200
                r = await _put(c, NOM, b"autre contenu")
                assert r.status_code == 409
                assert (_dossier(c) / NOM).read_bytes() == contenu   # intact
                assert [p.name for p in _dossier(c).iterdir()] == [NOM]
                assert len(f.recues) == 1
    lancer(scenario())


def test_envoi_du_meme_nom_deja_en_cours(tmp_path):
    async def scenario():
        async with FauxImporteur() as f:
            async with console(tmp_path, adresse_commandes=f.adresse) as c:
                (_dossier(c) / f".{NOM}.part").write_bytes(b"en cours")
                r = await _put(c, NOM, b"x")
                assert r.status_code == 409
                assert (_dossier(c) / f".{NOM}.part").read_bytes() == b"en cours"   # pas touche
                assert [p.name for p in _dossier(c).iterdir()] == [f".{NOM}.part"]
    lancer(scenario())


def test_place(tmp_path, monkeypatch):
    monkeypatch.setattr(imports.shutil, "disk_usage", lambda _: Usage(10**12, 10**12 - 1, 1000))

    async def scenario():
        async with FauxImporteur() as f:
            async with console(tmp_path, adresse_commandes=f.adresse) as c:
                r = await _put(c, NOM, b"x" * 100)
                assert r.status_code == 507
                assert list(_dossier(c).iterdir()) == []
                assert f.recues == []
    lancer(scenario())


def test_place_declaree(tmp_path, monkeypatch):
    # assez de place pour le seuil, pas pour le fichier declare + le seuil
    seuil = 2000 * 1024 * 1024
    monkeypatch.setattr(imports.shutil, "disk_usage",
                        lambda _: Usage(10**12, 0, seuil + 50))

    async def scenario():
        async with FauxImporteur() as f:
            async with console(tmp_path, adresse_commandes=f.adresse) as c:
                assert (await _put(c, NOM, b"x" * 40)).status_code == 200
        (tmp_path / "b").mkdir()
        async with FauxImporteur() as f:
            async with console(tmp_path / "b", adresse_commandes=f.adresse) as c:
                r = await _put(c, "boite_000002_0-1.jsonl", b"x" * 60)
                assert r.status_code == 507
                assert list(_dossier(c).iterdir()) == []
    lancer(scenario())


def test_place_epuisee_en_cours_d_ecriture(tmp_path, monkeypatch):
    monkeypatch.setattr(imports, "PAS_VERIF_OCTETS", 1000)
    seuil = 2000 * 1024 * 1024
    appels = []

    def usage(_):
        appels.append(1)
        return Usage(10**12, 0, seuil + 10**6 if len(appels) == 1 else seuil - 1)
    monkeypatch.setattr(imports.shutil, "disk_usage", usage)

    async def corps():
        for _ in range(10):
            yield b"x" * 1000

    async def scenario():
        async with FauxImporteur() as f:
            async with console(tmp_path, adresse_commandes=f.adresse) as c:
                r = await _put(c, NOM, corps())
                assert r.status_code == 507
                assert list(_dossier(c).iterdir()) == []
                assert f.recues == []
    lancer(scenario())
