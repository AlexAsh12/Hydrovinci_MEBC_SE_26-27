"""Fabrique fond.pmtiles, le fond de carte hors ligne, a partir du build public de Protomaps.

    python carte/preparer_carte.py DOSSIER_SORTIE [--date AAAAMMJJ]

Bibliotheque standard seulement. Le build fait plus de 100 Go : seules les tuiles utiles sont
lues, par morceaux. Zones et zooms : zones.conf (monde entier de loin, alentours des lieux de
navigation, puis detail sur place). Les couches qui pesent lourd sans se voir a un zoom donne
sont retirees (EN_TROP).

Le fichier produit ne va jamais dans git : le copier dans <donnees>/carte/ sur la Pi.
Source des donnees : (c) les contributeurs d'OpenStreetMap, licence ODbL ; build : Protomaps.
"""
import argparse
import gzip
import sys
import time
import urllib.error
import urllib.request
from bisect import bisect_right
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

ICI = Path(__file__).resolve().parent
sys.path.insert(0, str(ICI.parent))

from hydro_serveur import pmtiles  # noqa: E402
from preparer_relief import tuile  # noqa: E402

SOURCE = "https://build.protomaps.com/{date}.pmtiles"
ZONES = ICI / "zones.conf"
# couche -> dernier zoom ou elle est retiree
EN_TROP = {"landuse": 10, "pois": 12, "buildings": 13}
ECART_MAX = 60_000              # trou lu pour rien plutot que de faire une demande de plus
MORCEAU_MAX = 4_000_000
A_LA_FOIS = 4
DELAI_S = 60
ESSAIS = 5


def lire_zones(chemin: Path) -> tuple[dict[str, int], list[tuple[str, float, float, float, float]]]:
    """Reglages "<sorte>_maxzoom", et rectangles (sorte, lat_sud, lat_nord, lon_ouest, lon_est)."""
    zooms, rectangles = {}, []
    for ligne in chemin.read_text(encoding="utf-8").splitlines():
        mots = ligne.split("#")[0].split()
        if len(mots) == 2 and mots[0].endswith("_maxzoom"):
            zooms[mots[0].removesuffix("_maxzoom")] = int(mots[1])
        elif mots and mots[0] in ("zone", "alentours"):
            s, n, o, e = map(float, mots[2:6])
            if not (s < n and o < e):
                raise ValueError(f"zone vide : {ligne}")
            rectangles.append((mots[0], s, n, o, e))
    return zooms, rectangles


def tuiles_voulues(zooms, rectangles) -> set[pmtiles.Zxy]:
    voulues = {(z, x, y) for z in range(zooms["monde"] + 1)
               for x in range(1 << z) for y in range(1 << z)}
    for sorte, s, n, o, e in rectangles:
        for z in range(zooms["monde"] + 1, zooms[sorte] + 1):
            (x0, y0), (x1, y1) = tuile(n, o, z), tuile(s, e, z)
            voulues |= {(z, x, y) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1)}
    return voulues


# --- archive distante --------------------------------------------------------------------

class Distante:
    def __init__(self, url: str) -> None:
        self._url = url
        debut = self.lire(0, pmtiles.TAILLE_DEBUT)
        self.entete = pmtiles.lire_entete(debut)
        position, taille = self.entete.racine
        self._racine = pmtiles.lire_repertoire(debut[position:position + taille])
        self._feuilles: dict[int, list[pmtiles.Entree]] = {}

    def lire(self, position: int, taille: int) -> bytes:
        requete = urllib.request.Request(self._url, headers={
            "User-Agent": "preparer_carte", "Range": f"bytes={position}-{position + taille - 1}"})
        for essai in range(1, ESSAIS + 1):
            try:
                with urllib.request.urlopen(requete, timeout=DELAI_S) as r:
                    if r.status != 206:
                        raise ValueError(f"{self._url} : lecture par morceaux refusee")
                    corps = r.read()
                if len(corps) == taille:
                    return corps
            except urllib.error.HTTPError as e:
                if e.code < 500:
                    raise                        # refus : insister ne sert a rien
            except OSError:
                if essai == ESSAIS:
                    raise
            time.sleep(2 * essai)
        raise OSError(f"{self._url} : morceau {position} illisible")

    def place(self, zxy: pmtiles.Zxy) -> tuple[int, int] | None:
        """(position, taille) dans le fichier distant, ou None."""
        num, entrees = pmtiles.numero(*zxy), self._racine
        while True:
            i = bisect_right(entrees, num, key=lambda e: e[0]) - 1
            if i < 0:
                return None
            debut, suite, taille, position = entrees[i]
            if suite:
                return (self.entete.donnees + position, taille) if num < debut + suite else None
            if position not in self._feuilles:
                self._feuilles[position] = pmtiles.lire_repertoire(
                    self.lire(self.entete.feuilles + position, taille))
            entrees = self._feuilles[position]


def grouper(places: set[tuple[int, int]]) -> list[tuple[int, int, list[tuple[int, int]]]]:
    """Morceaux (position, taille, places contenues) a lire d'un coup."""
    morceaux: list[tuple[int, int, list[tuple[int, int]]]] = []
    for p, t in sorted(places):
        if morceaux:
            debut, taille, contenues = morceaux[-1]
            fin = max(debut + taille, p + t)
            if p - (debut + taille) <= ECART_MAX and fin - debut <= MORCEAU_MAX:
                morceaux[-1] = (debut, fin - debut, [*contenues, (p, t)])
                continue
        morceaux.append((p, t, [(p, t)]))
    return morceaux


# --- allegement --------------------------------------------------------------------------

def _entier(b: bytes, i: int) -> tuple[int, int]:
    v = decalage = 0
    while True:
        octet = b[i]
        i += 1
        v |= (octet & 127) << decalage
        if octet < 128:
            return v, i
        decalage += 7


def _nom_couche(couche: bytes) -> str:
    i = 0
    while i < len(couche):
        cle, i = _entier(couche, i)
        if cle & 7 == 0:
            _, i = _entier(couche, i)
            continue
        if cle & 7 != 2:
            break
        taille, i = _entier(couche, i)
        if cle >> 3 == 1:
            return couche[i:i + taille].decode("utf-8")
        i += taille
    raise ValueError("couche sans nom")


def alleger(zoom: int, comprimee: bytes) -> bytes:
    """Tuile vectorielle sans les couches en trop a ce zoom. Une tuile est une suite de
    couches independantes : les autres sont recopiees telles quelles."""
    tuile_, garde, i = gzip.decompress(comprimee), bytearray(), 0
    while i < len(tuile_):
        debut = i
        cle, i = _entier(tuile_, i)
        if cle != (3 << 3 | 2):
            raise ValueError("tuile vectorielle inattendue")
        taille, i = _entier(tuile_, i)
        if zoom > EN_TROP.get(_nom_couche(tuile_[i:i + taille]), -1):
            garde += tuile_[debut:i + taille]
        i += taille
    return gzip.compress(bytes(garde), 9, mtime=0)


# --- programme ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Fond de carte hors ligne (fond.pmtiles)")
    p.add_argument("sortie", type=Path, help="dossier ou ecrire fond.pmtiles")
    p.add_argument("--date", default=f"{date.today() - timedelta(days=2):%Y%m%d}",
                   help="date du build, AAAAMMJJ (defaut : avant-hier, toujours publie)")
    args = p.parse_args(argv)
    zooms, rectangles = lire_zones(ZONES)
    voulues = tuiles_voulues(zooms, rectangles)
    source = SOURCE.format(date=args.date)
    distante = Distante(source)
    if (distante.entete.sorte, distante.entete.compression) != (pmtiles.MVT, pmtiles.GZIP):
        raise ValueError("tuiles vectorielles en gzip attendues")
    print(f"{source} : {len(voulues)} tuiles voulues")
    places = {zxy: pl for zxy in sorted(voulues, key=lambda t: pmtiles.numero(*t))
              if (pl := distante.place(zxy))}
    morceaux = grouper(set(places.values()))
    print(f"{len(places)} tuiles presentes, {sum(m[1] for m in morceaux) / 1e6:.0f} Mo a lire "
          f"en {len(morceaux)} morceaux")
    lues: dict[tuple[int, int], bytes] = {}
    with ThreadPoolExecutor(A_LA_FOIS) as fils:
        corps = fils.map(lambda m: distante.lire(m[0], m[1]), morceaux)
        for i, ((debut, _, contenues), octets) in enumerate(zip(morceaux, corps), start=1):
            for pos, taille in contenues:
                lues[pos, taille] = octets[pos - debut:pos - debut + taille]
            if i % 25 == 0 or i == len(morceaux):
                print(f"  {i} / {len(morceaux)}", flush=True)
    avant = sum(len(lues[pl]) for pl in places.values())
    tuiles = {zxy: alleger(zxy[0], lues[pl]) for zxy, pl in places.items()}
    archive = pmtiles.ecrire(tuiles, (-180, -85.0511287, 180, 85.0511287), {
        "name": "fond", "attribution": "(c) OpenStreetMap", "source": source},
        sorte=pmtiles.MVT, compression=pmtiles.GZIP)
    args.sortie.mkdir(parents=True, exist_ok=True)
    cible = args.sortie / "fond.pmtiles"
    cible.write_bytes(archive)
    print(f"{cible} : {len(archive) / 1e6:.1f} Mo ({avant / 1e6:.1f} Mo avant allegement)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
