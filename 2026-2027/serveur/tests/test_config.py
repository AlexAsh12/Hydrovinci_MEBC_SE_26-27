import configparser
import re

import pytest
from pathlib import Path

from hydro_serveur.config import ErreurConfig, charger, charger_console

EXEMPLE = Path(__file__).parent.parent / "serveur.conf.exemple"


def test_charger_exemple():
    c = charger(EXEMPLE)
    assert c.url_flux == "http://100.117.22.0/flux"
    assert c.base_complete == Path("/var/lib/hydro-serveur/complet/complet.db")
    assert c.base_publique == Path("/var/lib/hydro-serveur/public/public.db")
    assert c.dossier_import == Path("/var/lib/hydro-serveur/import")
    assert c.adresse_commandes == "unix:/run/hydro-serveur/commandes.sock"
    assert c.groupe_public == "hydro-public"
    assert c.sondes_batteries == frozenset()
    assert c.prefixe_batteries == "Batterie"
    assert c.fuseau == "Europe/Paris"


def test_sondes_en_majuscules(tmp_path):
    p = tmp_path / "s.conf"
    p.write_text(EXEMPLE.read_text().replace("sondes =", "sondes = 28dc9c9f110000ab, 28AA00000000001F"))
    assert charger(p).sondes_batteries == {"28DC9C9F110000AB", "28AA00000000001F"}


def test_groupe_vide_devient_none(tmp_path):
    p = tmp_path / "s.conf"
    p.write_text(EXEMPLE.read_text().replace("groupe_complet = hydro-complet", "groupe_complet ="))
    assert charger(p).groupe_complet is None


def test_cle_manquante(tmp_path):
    p = tmp_path / "s.conf"
    p.write_text("[stockage]\ndonnees = /tmp\n")
    with pytest.raises(ErreurConfig):
        charger(p)


def test_fichier_absent(tmp_path):
    with pytest.raises(ErreurConfig):
        charger(tmp_path / "absent.conf")


@pytest.mark.parametrize("fuseau", ["Europe/Pari", "Europe", "../etc", "a" * 300])
def test_fuseau_inconnu(tmp_path, fuseau):
    p = tmp_path / "s.conf"
    p.write_text(EXEMPLE.read_text().replace("fuseau = Europe/Paris", f"fuseau = {fuseau}"))
    with pytest.raises(ErreurConfig, match="fuseau"):
        charger(p)


def test_pourcent_garde_tel_quel(tmp_path):   # pas d'interpolation
    p = tmp_path / "s.conf"
    p.write_text(EXEMPLE.read_text().replace("prefixe = Batterie", "prefixe = Batterie 100%"))
    assert charger(p).prefixe_batteries == "Batterie 100%"


def test_fichier_pas_en_utf8(tmp_path):
    p = tmp_path / "s.conf"
    p.write_bytes(EXEMPLE.read_bytes().replace(b"prefixe = Batterie", b"prefixe = Batterie \xe9"))
    with pytest.raises(ErreurConfig, match="illisible"):
        charger(p)


def test_exemple_sans_origine_est_une_erreur():
    # R1 : la console refuse de demarrer sans [console] origine (l'installateur l'ajoute)
    with pytest.raises(ErreurConfig, match="origine"):
        charger_console(EXEMPLE)


CLES_CONSOLE = r"# (origine|rp_id|adresse|port|messages_prets|seuil_place_mo|grafana) = "


def test_exemple_console_decommente(tmp_path):
    # La section [console] de l'exemple reste valide une fois ses lignes decommentees
    lignes = []
    dans_console = False
    for ligne in EXEMPLE.read_text(encoding="utf-8").splitlines():
        if ligne.startswith("["):
            dans_console = ligne == "[console]"
        elif dans_console and re.match(CLES_CONSOLE, ligne):
            ligne = ligne[2:]
        lignes.append(ligne)
    p = tmp_path / "s.conf"
    p.write_text("\n".join(lignes) + "\n", encoding="utf-8")
    _, cfgc = charger_console(p)
    assert cfgc.origine == "https://rpi-serveur.exemple.ts.net"
    assert cfgc.grafana == "https://rpi-serveur.exemple.ts.net:8444/"
    assert cfgc.rp_id == "rpi-serveur.exemple.ts.net"
    assert cfgc.adresse == "127.0.0.1" and cfgc.port == 8081
    assert cfgc.messages_prets == ("Rentre au ponton", "Ralentis", "Tout va bien ?")
    assert cfgc.seuil_place_mo == 2000
    # aucune cle parasite (ex. une phrase de commentaire lue comme cle)
    cp = configparser.ConfigParser()
    cp.read(p, encoding="utf-8")
    assert set(cp["console"]) == {"origine", "rp_id", "adresse", "port", "messages_prets", "seuil_place_mo",
                                  "grafana"}


def test_hote_du_bateau(tmp_path):
    assert charger(EXEMPLE).hote_bateau is None
    texte = EXEMPLE.read_text(encoding="utf-8").replace(
        "flux = http://100.117.22.0/flux",
        "flux = http://100.117.22.0/flux\nhote = hydro-mebc.exemple.ts.net")
    (tmp_path / "s.conf").write_text(texte, encoding="utf-8")
    assert charger(tmp_path / "s.conf").hote_bateau == "hydro-mebc.exemple.ts.net"


@pytest.mark.parametrize("adresse", ["http://pi.ts.net:8444/", "javascript:alert(1)", "https://", "pi.ts.net"])
def test_grafana_https_seulement(tmp_path, adresse):
    p = tmp_path / "s.conf"
    p.write_text(EXEMPLE.read_text(encoding="utf-8").split("\n[console]")[0]
                 + f"\n[console]\norigine = http://localhost:8081\ngrafana = {adresse}\n", encoding="utf-8")
    with pytest.raises(ErreurConfig, match="grafana"):
        charger_console(p)
