import asyncio
import json
import logging
import sys

import pytest

from hydro_serveur.local import (
    TAILLE_MAX_LIGNE,
    Canal,
    Commandes,
    adresse_reelle,
    connecter,
    ouvrir_serveur,
)

LOCAL = "tcp:127.0.0.1:0"


def lancer(coro, delai=3.0):
    """Execute une coroutine bornee dans le temps."""
    async def borne():
        return await asyncio.wait_for(coro, delai)
    return asyncio.run(borne())


async def lire(reader, delai=1.0):
    ligne = await asyncio.wait_for(reader.readline(), delai)
    return json.loads(ligne)


async def fermer(serveur, *writers):
    for w in writers:
        w.close()
        try:
            await w.wait_closed()
        except OSError:
            pass
    serveur.close()
    await serveur.wait_closed()


async def attendre(condition, delai=1.0):
    fin = asyncio.get_running_loop().time() + delai
    while not condition():
        assert asyncio.get_running_loop().time() < fin, "condition jamais vraie"
        await asyncio.sleep(0.01)


async def demarrer(objet):
    serveur = await ouvrir_serveur(LOCAL, objet.servir)
    return serveur, adresse_reelle(serveur, LOCAL)


def test_canal_photo_puis_direct():
    async def scenario():
        canal = Canal()
        canal.publier({"t": "imu", "v": 1})
        canal.publier({"t": "gps", "v": 2})
        serveur, adr = await demarrer(canal)
        r, w = await connecter(adr)
        assert await lire(r) == {"t": "imu", "v": 1}
        assert await lire(r) == {"t": "gps", "v": 2}
        await attendre(lambda: canal.abonnes == 1)
        canal.publier({"t": "imu", "v": 3})
        assert await lire(r) == {"t": "imu", "v": 3}
        await fermer(serveur, w)
        await attendre(lambda: canal.abonnes == 0)
    lancer(scenario())


def test_canal_photo_dernier_par_cle_dans_l_ordre_de_premiere_publication():
    async def scenario():
        canal = Canal()
        canal.publier({"t": "imu", "v": 1})
        canal.publier({"t": "gps", "v": 2})
        canal.publier({"t": "imu", "v": 3})
        canal.publier({"t": "bms", "id": 1, "v": 4})
        serveur, adr = await demarrer(canal)
        r, w = await connecter(adr)
        assert await lire(r) == {"t": "imu", "v": 3}
        assert await lire(r) == {"t": "gps", "v": 2}
        assert await lire(r) == {"t": "bms", "id": 1, "v": 4}
        await fermer(serveur, w)
    lancer(scenario())


def test_canal_bms_une_cle_par_id():
    async def scenario():
        canal = Canal()
        canal.publier({"t": "bms", "id": 1, "v": 1})
        canal.publier({"t": "bms", "id": 2, "v": 2})
        canal.publier({"t": "bms", "id": 1, "v": 3})
        serveur, adr = await demarrer(canal)
        r, w = await connecter(adr)
        assert await lire(r) == {"t": "bms", "id": 1, "v": 3}
        assert await lire(r) == {"t": "bms", "id": 2, "v": 2}
        await fermer(serveur, w)
    lancer(scenario())


def test_canal_utf8_sans_echappement():
    async def scenario():
        canal = Canal()
        serveur, adr = await demarrer(canal)
        r, w = await connecter(adr)
        await attendre(lambda: canal.abonnes == 1)
        canal.publier({"t": "msg", "texte": "\u00e7a va"})
        ligne = await asyncio.wait_for(r.readline(), 1)
        assert ligne == '{"t":"msg","texte":"\u00e7a va"}\n'.encode("utf-8")
        await fermer(serveur, w)
    lancer(scenario())


def test_canal_oublier():
    async def scenario():
        canal = Canal()
        canal.publier({"t": "imu"})
        canal.oublier()
        serveur, adr = await demarrer(canal)
        r, w = await connecter(adr)
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(r.readline(), 0.2)
        # le canal reste utilisable apres oubli
        await attendre(lambda: canal.abonnes == 1)
        canal.publier({"t": "gps"})
        assert await lire(r) == {"t": "gps"}
        await fermer(serveur, w)
    lancer(scenario())


def test_abonne_lent_retire():
    async def scenario():
        canal = Canal(taille_file=10)
        serveur, adr = await demarrer(canal)
        lent_r, lent_w = await connecter(adr)  # ne lit jamais
        await attendre(lambda: canal.abonnes == 1)
        gros = "x" * 10_000
        for n in range(2000):
            canal.publier({"t": "imu", "n": n, "gros": gros})
            await asyncio.sleep(0)
        await attendre(lambda: canal.abonnes == 0, 2.0)
        await fermer(serveur, lent_w)
    lancer(scenario())


def test_abonne_lent_ne_gene_pas_les_autres():
    async def scenario():
        canal = Canal(taille_file=10)
        serveur, adr = await demarrer(canal)
        lent_r, lent_w = await connecter(adr)  # ne lit jamais
        bon_r, bon_w = await connecter(adr)
        await attendre(lambda: canal.abonnes == 2)
        gros = "x" * 50_000
        recus = []

        async def lecteur():
            while len(recus) < 400:
                recus.append(json.loads(await bon_r.readline())["n"])

        tache = asyncio.create_task(lecteur())
        for n in range(400):
            canal.publier({"t": "imu", "n": n, "gros": gros})
            for _ in range(5):  # laisse au bon abonne le temps de suivre
                await asyncio.sleep(0)
        await asyncio.wait_for(tache, 2.0)
        assert recus == list(range(400))
        assert canal.abonnes == 1  # seul le lent est parti
        await fermer(serveur, lent_w, bon_w)
    lancer(scenario())


def test_abonne_deconnecte_retire_sans_gener_les_autres():
    async def scenario():
        canal = Canal()
        serveur, adr = await demarrer(canal)
        r1, w1 = await connecter(adr)
        r2, w2 = await connecter(adr)
        await attendre(lambda: canal.abonnes == 2)
        w1.close()
        await w1.wait_closed()
        await attendre(lambda: canal.abonnes == 1)
        canal.publier({"t": "imu"})
        assert await lire(r2) == {"t": "imu"}
        await fermer(serveur, w2)
    lancer(scenario())


async def ping(d):
    return {"pong": d["x"]}


def test_commandes():
    async def scenario():
        serveur, adr = await demarrer(Commandes({"ping": ping}))
        r, w = await connecter(adr)

        async def demander(ligne: bytes):
            w.write(ligne + b"\n")
            await w.drain()
            return await lire(r)

        assert await demander(b'{"cmd":"ping","x":1}') == {"ok": True, "pong": 1}
        assert await demander(b"pas du json") == {"ok": False, "erreur": "json invalide"}
        assert await demander(b'{"cmd":"zut"}') == {"ok": False, "erreur": "commande inconnue"}
        assert await demander(b'{"x":1}') == {"ok": False, "erreur": "commande inconnue"}
        assert await demander(b'[1,2]') == {"ok": False, "erreur": "commande inconnue"}
        rep = await demander(b'{"cmd":"ping"}')
        assert rep["ok"] is False
        assert await demander(b'{"cmd":"ping","x":2}') == {"ok": True, "pong": 2}
        await fermer(serveur, w)
    lancer(scenario())


def test_commandes_erreur_de_gestionnaire(caplog):
    class Bizarre(Exception):
        pass

    async def leve_valeur(d):
        raise ValueError("valeur refusee")

    async def leve_bizarre(d):
        raise Bizarre("pas prevu")

    async def pas_un_dict(d):
        return [1, 2]

    async def scenario():
        serveur, adr = await demarrer(Commandes({
            "valeur": leve_valeur, "bizarre": leve_bizarre,
            "liste": pas_un_dict, "ping": ping,
        }))
        r, w = await connecter(adr)

        async def demander(ligne: bytes):
            w.write(ligne + b"\n")
            await w.drain()
            return await lire(r)

        assert await demander(b'{"cmd":"valeur"}') == {"ok": False, "erreur": "valeur refusee"}
        assert await demander(b'{"cmd":"bizarre"}') == {"ok": False, "erreur": "pas prevu"}
        assert await demander(b'{"cmd":"liste"}') == {"ok": False, "erreur": "reponse invalide"}
        # la connexion reste ouverte
        assert await demander(b'{"cmd":"ping","x":5}') == {"ok": True, "pong": 5}
        await fermer(serveur, w)

    with caplog.at_level(logging.ERROR, logger="hydro_serveur.local"):
        lancer(scenario())
    messages = [r.getMessage() for r in caplog.records]
    # ValueError : silencieux ; autre exception et reponse invalide : journalises
    assert not any("valeur refusee" in m for m in messages)
    assert any(r.exc_info and r.exc_info[0] is Bizarre for r in caplog.records)
    assert any("reponse invalide" in m or "liste" in m for m in messages)


def test_commandes_ligne_trop_longue_ferme_la_connexion():
    async def scenario():
        serveur, adr = await demarrer(Commandes({"ping": ping}))
        r, w = await connecter(adr)
        w.write(b"x" * (TAILLE_MAX_LIGNE + 1000) + b"\n")
        await w.drain()
        assert await asyncio.wait_for(r.read(), 1) == b""  # fermee par le serveur
        w.close()
        await w.wait_closed()
        # le serveur continue pour les autres connexions
        r2, w2 = await connecter(adr)
        w2.write(b'{"cmd":"ping","x":7}\n')
        await w2.drain()
        assert await lire(r2) == {"ok": True, "pong": 7}
        await fermer(serveur, w2)
    lancer(scenario())


@pytest.mark.parametrize("adresse", [
    "http://x", "tcp:127.0.0.1", "tcp:127.0.0.1:abc", "tcp::80",
    "tcp:127.0.0.1:70000", "tcp:127.0.0.1:-1", "udp:127.0.0.1:80", "", "unix:",
])
def test_adresse_mal_formee(adresse):
    with pytest.raises(ValueError):
        asyncio.run(ouvrir_serveur(adresse, lambda r, w: None))


def test_connecter_adresse_mal_formee():
    with pytest.raises(ValueError):
        asyncio.run(connecter("http://x"))


@pytest.mark.skipif(sys.platform != "win32", reason="windows seulement")
def test_unix_refuse_sous_windows():
    with pytest.raises(ValueError):
        asyncio.run(ouvrir_serveur("unix:/tmp/s.sock", lambda r, w: None))


def test_adresse_reelle_tcp_et_unix():
    async def scenario():
        serveur = await ouvrir_serveur(LOCAL, lambda r, w: None)
        adr = adresse_reelle(serveur, LOCAL)
        assert adr.startswith("tcp:127.0.0.1:")
        assert int(adr.rsplit(":", 1)[1]) > 0
        assert adresse_reelle(serveur, "unix:/run/x.sock") == "unix:/run/x.sock"
        serveur.close()
        await serveur.wait_closed()
    lancer(scenario())


@pytest.mark.skipif(sys.platform == "win32", reason="unix seulement")
def test_unix(tmp_path):
    import os
    import socket
    import stat

    chemin = tmp_path / "s.sock"
    perime = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    perime.bind(str(chemin))   # socket laisse par un collecteur arrete : a remplacer
    perime.close()

    async def scenario():
        canal = Canal()
        serveur = await ouvrir_serveur(f"unix:{chemin}", canal.servir)
        assert stat.S_IMODE(os.stat(chemin).st_mode) == 0o660
        r, w = await connecter(f"unix:{chemin}")
        await attendre(lambda: canal.abonnes == 1)
        canal.publier({"t": "imu"})
        assert await lire(r) == {"t": "imu"}
        await fermer(serveur, w)
    lancer(scenario())


def test_canal_pas_de_trou_pendant_la_photo():
    # Boucle Selector (comportement Linux) : drain() bloque sur une grosse photo
    # tant que le client ne lit pas ; un evenement publie entre-temps ne doit pas
    # se perdre.
    async def scenario():
        canal = Canal()
        gros = "x" * 50_000
        for i in range(800):  # ~40 Mo de photo
            canal.publier({"t": f"k{i}", "gros": gros})
        serveur, adr = await demarrer(canal)
        r, w = await connecter(adr)  # ne lit pas encore
        await asyncio.sleep(0.3)  # le serveur bloque dans drain()
        canal.publier({"t": "direct", "n": 1})
        vus = []
        while True:
            ev = await lire(r, 2.0)
            vus.append(ev["t"])
            if ev["t"] == "direct":
                break
        assert vus[:-1] == [f"k{i}" for i in range(800)]
        await fermer(serveur, w)

    async def borne():
        await asyncio.wait_for(scenario(), 3.0)

    with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
        runner.run(borne())


def test_abonne_retire_est_vraiment_ferme():
    async def scenario():
        canal = Canal(taille_file=10)
        serveur, adr = await demarrer(canal)
        lent_r, lent_w = await connecter(adr)  # ne lit jamais, ne ferme jamais
        await attendre(lambda: canal.abonnes == 1)
        gros = "x" * 10_000
        for n in range(2000):
            canal.publier({"t": "imu", "n": n, "gros": gros})
            await asyncio.sleep(0)
        await attendre(lambda: canal.abonnes == 0, 2.0)
        # la tache serveur doit etre finie sans que le client ferme son cote
        serveur.close()
        await asyncio.wait_for(serveur.wait_closed(), 1.5)
        lent_w.close()

    async def borne():
        await asyncio.wait_for(scenario(), 3.0)

    with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
        runner.run(borne())


@pytest.mark.skipif(sys.platform == "win32", reason="unix seulement")
def test_unix_ne_remplace_qu_un_socket(tmp_path):
    chemin = tmp_path / "s.sock"
    chemin.write_text("donnees")   # un vrai fichier a cet endroit : on n'y touche pas
    with pytest.raises(FileExistsError, match="pas un socket"):
        lancer(ouvrir_serveur(f"unix:{chemin}", lambda r, w: None))
    assert chemin.read_text() == "donnees"


@pytest.mark.skipif(sys.platform == "win32", reason="unix seulement")
def test_unix_groupe_inconnu_ferme_tout(tmp_path):
    import os

    chemin = tmp_path / "s.sock"

    async def scenario():
        with pytest.raises((LookupError, PermissionError)):
            await ouvrir_serveur(f"unix:{chemin}", lambda r, w: None,
                                 groupe="groupe-qui-n-existe-pas")
        assert not os.path.exists(chemin)
    lancer(scenario())
