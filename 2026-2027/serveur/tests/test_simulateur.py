"""Tests du bateau simule : vrai client httpx contre le serveur sur 127.0.0.1."""
import _thread
import asyncio
import json
import signal
import sys
import threading
import time
import warnings

import httpx

from hydro_serveur.simulateur import Simulateur, main

DELAI = 5.0
ENTETE_FLUX = (b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nCache-Control: no-store\r\n"
               b"Connection: keep-alive\r\n\r\nretry: 1000\n\n")


def executer(scenario):
    """Lance un scenario avec une limite de temps, meme en cas d'echec."""
    async def borne():
        await asyncio.wait_for(scenario(), DELAI)
    asyncio.run(borne())


async def prendre(lignes, n):
    """Rend les n prochaines lignes qui commencent par 'data: '."""
    pris = 0
    async for ligne in lignes:
        if ligne.startswith("data: "):
            yield ligne
            pris += 1
            if pris == n:
                return


async def brut(port, requete: bytes, lire=True) -> bytes:
    """Envoie une requete brute et rend la reponse jusqu'a la fermeture."""
    lecteur, ecrivain = await asyncio.open_connection("127.0.0.1", port)
    ecrivain.write(requete)
    await ecrivain.drain()
    donnees = await lecteur.read() if lire else b""
    ecrivain.close()
    return donnees


def test_photo_puis_direct():
    async def scenario():
        sim = Simulateur([], reseau="4g")
        port = await sim.demarrer(lecture=False)
        await sim.emettre({"t": "imu", "roulis": 1})
        async with httpx.AsyncClient() as c, c.stream("GET", f"http://127.0.0.1:{port}/flux") as r:
            lignes = r.aiter_lines()
            recus = [json.loads(l[6:]) async for l in prendre(lignes, 2)]
            assert {"t": "imu", "roulis": 1} in recus
            assert any(e["t"] == "reseau" and e["actif"] == "4g" for e in recus)
            await sim.emettre({"t": "imu", "roulis": 2})
            assert [json.loads(l[6:]) async for l in prendre(lignes, 1)] == [{"t": "imu", "roulis": 2}]
        assert sim.connexions == 1
        await sim.arreter()
    executer(scenario)


def test_octets_exacts_et_reseau_wifi():
    async def scenario():
        sim = Simulateur([], reseau="wifi")
        port = await sim.demarrer(lecture=False)
        lecteur, ecrivain = await asyncio.open_connection("127.0.0.1", port)
        ecrivain.write(b"GET /flux HTTP/1.1\r\nHost: x\r\n\r\n")
        await ecrivain.drain()
        assert await lecteur.readexactly(len(ENTETE_FLUX)) == ENTETE_FLUX
        ligne = await lecteur.readuntil(b"\n\n")
        assert ligne == (b'data: {"t":"reseau","actif":"wifi","iface":"wlan0","priorite":"wifi",'
                         b'"wifi":1,"4g":1,"bascule":1}\n\n')
        ecrivain.close()
        await sim.arreter()
    executer(scenario)


def test_photo_derniere_par_sorte_et_bms():
    async def scenario():
        sim = Simulateur([])
        port = await sim.demarrer(lecture=False)
        for ev in ({"t": "imu", "roulis": 1}, {"t": "imu", "roulis": 2},
                   {"t": "bms", "id": 1, "soc": 10}, {"t": "bms", "id": 2, "soc": 20},
                   {"t": "bms", "id": 1, "soc": 11}):
            await sim.emettre(ev)
        async with httpx.AsyncClient() as c, c.stream("GET", f"http://127.0.0.1:{port}/flux") as r:
            recus = [json.loads(l[6:]) async for l in prendre(r.aiter_lines(), 3)]
        assert {"t": "imu", "roulis": 2} in recus
        assert {"t": "bms", "id": 1, "soc": 11} in recus
        assert {"t": "bms", "id": 2, "soc": 20} in recus
        await sim.arreter()
    executer(scenario)


def test_post():
    async def scenario():
        sim = Simulateur([])
        port = await sim.demarrer(lecture=False)
        url = f"http://127.0.0.1:{port}"
        async with httpx.AsyncClient() as c:
            r = await c.post(url + "/message", content="bonjour".encode())
            assert r.status_code == 403
            assert sim.messages == []
            r = await c.post(url + "/message", content="bonjour".encode(), headers={"X-Hydrovinci": "1"})
            assert r.status_code == 200
            assert sim.messages == ["bonjour"]
            r = await c.post(url + "/reseau", content=b"4g", headers={"X-Hydrovinci": "1"})
            assert r.status_code == 200
            assert sim.priorites == ["4g"]
            r = await c.post(url + "/reseau", content=b"4g")
            assert r.status_code == 403
            r = await c.post(url + "/reseau", content=b"satellite", headers={"X-Hydrovinci": "1"})
            assert r.status_code == 400
            r = await c.post(url + "/message", content=b"x" * 301, headers={"X-Hydrovinci": "1"})
            assert r.status_code == 413
            r = await c.post(url + "/message", content=b"\xff\xfe", headers={"X-Hydrovinci": "1"})
            assert r.status_code == 400
            assert sim.messages == ["bonjour"] and sim.priorites == ["4g"]
            r = await c.get(url + "/autre")
            assert r.status_code == 404
        await sim.arreter()
    executer(scenario)


def test_post_sans_content_length():
    async def scenario():
        sim = Simulateur([])
        port = await sim.demarrer(lecture=False)
        rep = await brut(port, b"POST /message HTTP/1.1\r\nX-Hydrovinci: 1\r\n\r\n")
        assert rep.startswith(b"HTTP/1.1 400 Bad Request\r\n")
        assert b"Connection: close" in rep
        rep = await brut(port, b"POST /message HTTP/1.1\r\nx-hydrovinci: 1\r\ncontent-length: abc\r\n\r\n")
        assert rep.startswith(b"HTTP/1.1 400")
        rep = await brut(port, b"POST /message HTTP/1.1\r\nx-hydrovinci: 1\r\ncontent-length: 2\r\n\r\nok")
        assert rep.startswith(b"HTTP/1.1 200 OK\r\n")
        assert sim.messages == ["ok"]
        await sim.arreter()
    executer(scenario)


def test_en_tetes_trop_gros_fermes():
    async def scenario():
        sim = Simulateur([])
        port = await sim.demarrer(lecture=False)
        rep = await brut(port, b"GET /flux HTTP/1.1\r\nX: " + b"a" * 20000)
        assert b"200 OK" not in rep
        await sim.arreter()
    executer(scenario)


def test_rythme():
    async def scenario():
        evs = [{"up": 0, "t": "imu", "roulis": 1}, {"up": 1000, "t": "imu", "roulis": 2}]
        sim = Simulateur(evs, vitesse=10)
        heures = []
        emettre = sim.emettre

        async def espion(ev):
            heures.append(time.monotonic())
            await emettre(ev)
        sim.emettre = espion
        await sim.demarrer()
        while len(heures) < 2:
            await asyncio.sleep(0.01)
        assert 0.05 <= heures[1] - heures[0] <= 0.5
        await sim.arreter()
    executer(scenario)


def test_lecture_vers_client():
    async def scenario():
        evs = [{"up": 0, "t": "imu", "roulis": 1}, {"up": 300, "t": "imu", "roulis": 2}]
        sim = Simulateur(evs, vitesse=1)
        port = await sim.demarrer()
        async with httpx.AsyncClient() as c, c.stream("GET", f"http://127.0.0.1:{port}/flux") as r:
            recus = [json.loads(l[6:])["roulis"] async for l in prendre(r.aiter_lines(), 2)]
        assert recus == [1, 2]
        await sim.arreter()
    executer(scenario)


def test_lecture_filtre_sortes_et_sans_ts_up():
    async def scenario():
        evs = [{"ts": 5, "up": 0, "t": "session", "numero": 1}, {"ts": 5, "up": 0, "t": "horloge"},
               {"ts": 5, "up": 0, "t": "journal", "texte": "a"},
               {"ts": 5, "up": 0, "t": "imu", "roulis": 1}]
        sim = Simulateur(evs, vitesse=100)
        port = await sim.demarrer()
        async with httpx.AsyncClient() as c, c.stream("GET", f"http://127.0.0.1:{port}/flux") as r:
            recus = [json.loads(l[6:]) async for l in prendre(r.aiter_lines(), 1)]
        assert recus == [{"t": "imu", "roulis": 1}]
        await sim.arreter()
    executer(scenario)


def test_boucle():
    async def scenario():
        evs = [{"up": 0, "t": "imu", "roulis": 1}, {"up": 100, "t": "imu", "roulis": 2}]
        sim = Simulateur(evs, vitesse=100, boucle=True)
        port = await sim.demarrer()
        async with httpx.AsyncClient() as c, c.stream("GET", f"http://127.0.0.1:{port}/flux") as r:
            recus = [json.loads(l[6:])["roulis"] async for l in prendre(r.aiter_lines(), 4)]
        assert recus[:4] in ([1, 2, 1, 2], [2, 1, 2, 1])
        await sim.arreter()
    executer(scenario)


def test_client_bloque_ne_bloque_pas_emettre():
    async def scenario():
        sim = Simulateur([])
        port = await sim.demarrer(lecture=False)
        lecteur, ecrivain = await asyncio.open_connection("127.0.0.1", port)
        ecrivain.write(b"GET /flux HTTP/1.1\r\n\r\n")
        await ecrivain.drain()
        while sim.connexions < 1:
            await asyncio.sleep(0.01)
        gros = {"t": "imu", "x": "y" * 20000}
        for _ in range(3000):  # le client ne lit jamais
            await sim.emettre(gros)
        ecrivain.close()
        await sim.arreter()
    executer(scenario)


def test_arreter_propre():
    async def scenario():
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            sim = Simulateur([{"up": 0, "t": "imu"}, {"up": 10_000_000, "t": "imu"}])
            port = await sim.demarrer()
            async with httpx.AsyncClient() as c, c.stream("GET", f"http://127.0.0.1:{port}/flux") as r:
                async for _ in prendre(r.aiter_lines(), 1):
                    break
                await sim.arreter()
            await asyncio.sleep(0)
            autres = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
            assert autres == []
            try:
                await asyncio.open_connection("127.0.0.1", port)
                assert False, "le socket d'ecoute doit etre ferme"
            except OSError:
                pass
    executer(scenario)


def _ctrl_c() -> None:
    """Ctrl+C depuis un autre thread. Sous Linux il faut un vrai signal, adresse au thread
    principal : interrupt_main n'interrompt pas l'attente de la boucle asyncio (epoll), qui
    sans descripteur de reveil ne se reveillerait jamais."""
    if sys.platform == "win32":
        _thread.interrupt_main()
    else:
        signal.pthread_kill(threading.main_thread().ident, signal.SIGINT)


def test_main_fichier(tmp_path, capsys):
    from outils import boite_synthetique, ecrire_boite
    chemin = ecrire_boite(tmp_path, "b.jsonl", boite_synthetique(n=2))
    # main tourne jusqu'a Ctrl+C : on l'interrompt par un timer dans son propre thread
    timer = threading.Timer(0.5, _ctrl_c)
    timer.start()
    main(["--fichier", str(chemin), "--port", "0"])
    timer.cancel()
    sortie = capsys.readouterr().out
    assert sortie.count("\n") == 1 and "/flux" in sortie


def test_boucle_pause_entre_passes():
    async def scenario():
        evs = [{"up": 0, "t": "imu", "roulis": 1}, {"up": 100, "t": "imu", "roulis": 2}]
        sim = Simulateur(evs, vitesse=100, boucle=True)
        heures = []
        emettre = sim.emettre

        async def espion(ev):
            heures.append(time.monotonic())
            await emettre(ev)
        sim.emettre = espion
        await sim.demarrer()
        while len(heures) < 4:
            await asyncio.sleep(0.01)
        await sim.arreter()
        assert heures[1] - heures[0] < 0.04           # meme passe : au rythme du fichier
        assert heures[2] - heures[1] >= 0.04          # entre deux passes : vraie pause
    executer(scenario)


def test_boucle_fichier_degenere_ne_tourne_pas_a_vide():
    async def scenario():
        sim = Simulateur([{"up": 0, "t": "imu", "roulis": 1}], vitesse=100, boucle=True)
        compte = 0
        emettre = sim.emettre

        async def espion(ev):
            nonlocal compte
            compte += 1
            await emettre(ev)
        sim.emettre = espion
        await sim.demarrer()
        await asyncio.sleep(0.5)
        await sim.arreter()
        assert 3 <= compte <= 15
    executer(scenario)
