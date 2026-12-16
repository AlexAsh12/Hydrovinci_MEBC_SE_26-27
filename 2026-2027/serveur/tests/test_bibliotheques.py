"""Les bibliotheques servies sont bien celles de VERSIONS.txt, au bit pres : aucun fichier
d'origine inconnue dans les pages."""
import hashlib
import re

from hydro_serveur.pages import COMMUN

LIB = COMMUN / "lib"


def _empreinte(fichier) -> str:
    contenu = fichier.read_bytes()
    if b"\x00" not in contenu:              # git peut ecrire les textes en CRLF sous Windows
        contenu = contenu.replace(b"\r\n", b"\n")
    return hashlib.sha256(contenu).hexdigest()


def test_bibliotheques_conformes():
    texte = (LIB / "VERSIONS.txt").read_text(encoding="utf-8")
    attendues = {nom: h for h, nom in re.findall(r"^ +([0-9a-f]{64})  (.+)$", texte, re.M)}
    presents = {f.relative_to(LIB).as_posix(): _empreinte(f)
                for f in LIB.rglob("*") if f.is_file() and f.name != "VERSIONS.txt"}
    assert presents == attendues
