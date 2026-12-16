"""Archives de tuiles PMTiles v3 : lecture (serveur et outils de carte/) et ecriture (outils).

Une archive = un en-tete, des repertoires compresses (numero de tuile -> place), puis les
tuiles. Specification : https://github.com/protomaps/PMTiles/blob/main/spec/v3/spec.md"""
import gzip
import json
import struct
from bisect import bisect_right
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

TAILLE_ENTETE = 127
TAILLE_DEBUT = 16384                # en-tete et racine tiennent dans les 16 premiers Ko
_ENTETE = struct.Struct("<8s11Q6B4iB2i")
_MAGIE = b"PMTiles\x03"
AUCUNE, GZIP = 1, 2                 # compressions
MVT, PNG = 1, 2                     # types de tuile
ENTREES_PAR_FEUILLE = 2000

Zxy = tuple[int, int, int]
Entree = tuple[int, int, int, int]  # numero, suite (0 : repertoire feuille), taille, position


class ErreurArchive(ValueError):
    """Fichier abime, ou d'une sorte non prevue."""


def numero(z: int, x: int, y: int) -> int:
    """Numero de tuile PMTiles : tuiles des zooms precedents, puis courbe de Hilbert."""
    d, n = 0, 1 << z
    s = n >> 1
    tx, ty = x, y
    while s:
        rx, ry = int(bool(tx & s)), int(bool(ty & s))
        d += s * s * ((3 * rx) ^ ry)
        if ry == 0:
            if rx:
                tx, ty = n - 1 - tx, n - 1 - ty
            tx, ty = ty, tx
        s >>= 1
    return (4 ** z - 1) // 3 + d


# --- repertoires -------------------------------------------------------------------------

def lire_repertoire(comprime: bytes) -> list[Entree]:
    valeurs, v, decalage = [], 0, 0
    for octet in gzip.decompress(comprime):
        v |= (octet & 127) << decalage
        if octet & 128:
            decalage += 7
        else:
            valeurs.append(v)
            v = decalage = 0
    n = valeurs[0]
    if len(valeurs) != 1 + 4 * n:
        raise ErreurArchive("repertoire incomplet")
    ecarts, suites, tailles, places = (valeurs[1 + k * n:1 + (k + 1) * n] for k in range(4))
    entrees, num, position = [], 0, 0
    for i in range(n):
        num += ecarts[i]
        # 0 : juste apres la tuile precedente
        position = places[i] - 1 if places[i] else position + tailles[i - 1]
        entrees.append((num, suites[i], tailles[i], position))
    return entrees


def _varint(v: int) -> bytes:
    sortie = bytearray()
    while v > 127:
        sortie.append(v & 127 | 128)
        v >>= 7
    sortie.append(v)
    return bytes(sortie)


def _ecrire_repertoire(entrees: list[Entree]) -> bytes:
    rep = bytearray(_varint(len(entrees)))
    avant = 0
    for num, *_ in entrees:
        rep += _varint(num - avant)
        avant = num
    for champ in (1, 2):
        rep += b"".join(_varint(e[champ]) for e in entrees)
    rep += b"".join(_varint(e[3] + 1) for e in entrees)
    return gzip.compress(bytes(rep), mtime=0)


# --- en-tete -----------------------------------------------------------------------------

@dataclass(frozen=True)
class Entete:
    racine: tuple[int, int]         # position, taille
    feuilles: int                   # position
    donnees: int
    compression: int                # des tuiles
    sorte: int
    zoom_min: int
    zoom_max: int
    bornes: tuple[float, float, float, float]   # lon_ouest, lat_sud, lon_est, lat_nord


def lire_entete(debut: bytes) -> Entete:
    if len(debut) < TAILLE_ENTETE or debut[:8] != _MAGIE:
        raise ErreurArchive("pas une archive PMTiles v3")
    c = _ENTETE.unpack(debut[:TAILLE_ENTETE])
    if c[13] != GZIP:
        raise ErreurArchive("repertoires non compresses en gzip")
    return Entete(racine=(c[1], c[2]), feuilles=c[5], donnees=c[7], compression=c[14],
                  sorte=c[15], zoom_min=c[16], zoom_max=c[17],
                  bornes=tuple(v / 1e7 for v in c[18:22]))


# --- lecture -----------------------------------------------------------------------------

class Archive:
    """Archive locale : repertoires gardes en memoire, tuiles lues a la demande. Utilisable de
    plusieurs fils a la fois."""

    def __init__(self, chemin: Path) -> None:
        self.chemin = chemin
        try:
            with open(chemin, "rb") as f:
                self.entete = lire_entete(f.read(TAILLE_ENTETE))
                self._entrees = self._tout_lire(f, *self.entete.racine)
        except (OSError, EOFError, IndexError, struct.error) as e:
            raise ErreurArchive(f"{chemin} illisible : {e}") from e
        self._numeros = [e[0] for e in self._entrees]

    def _tout_lire(self, f, position: int, taille: int) -> list[Entree]:
        f.seek(position)
        tout = []
        for e in lire_repertoire(f.read(taille)):
            if e[1]:
                tout.append(e)
            else:
                tout += self._tout_lire(f, self.entete.feuilles + e[3], e[2])
        return tout

    def tuile(self, z: int, x: int, y: int) -> bytes | None:
        """Tuile telle qu'elle est rangee (compressee ou non), ou None."""
        if not (self.entete.zoom_min <= z <= self.entete.zoom_max
                and 0 <= x < 1 << z and 0 <= y < 1 << z):
            return None
        num = numero(z, x, y)
        i = bisect_right(self._numeros, num) - 1
        if i < 0 or num >= self._numeros[i] + self._entrees[i][1]:
            return None
        _, _, taille, position = self._entrees[i]
        with open(self.chemin, "rb") as f:
            f.seek(self.entete.donnees + position)
            return f.read(taille)


# --- ecriture ----------------------------------------------------------------------------

def ecrire(tuiles: Mapping[Zxy, bytes], bornes: Iterable[float], metadonnees: dict, *,
           sorte: int, compression: int) -> bytes:
    """Archive complete ; les tuiles identiques (mer) ne sont ecrites qu'une fois. bornes :
    (lon_ouest, lat_sud, lon_est, lat_nord)."""
    donnees, positions, entrees = bytearray(), {}, []
    for num, zxy in sorted((numero(*t), t) for t in tuiles):
        corps = tuiles[zxy]
        if corps not in positions:
            positions[corps] = len(donnees)
            donnees += corps
        entrees.append((num, 1, len(corps), positions[corps]))
    racine, feuilles = _ecrire_repertoire(entrees), b""
    if TAILLE_ENTETE + len(racine) > TAILLE_DEBUT:
        renvois = []
        for i in range(0, len(entrees), ENTREES_PAR_FEUILLE):
            feuille = _ecrire_repertoire(entrees[i:i + ENTREES_PAR_FEUILLE])
            renvois.append((entrees[i][0], 0, len(feuille), len(feuilles)))
            feuilles += feuille
        racine = _ecrire_repertoire(renvois)
    meta = gzip.compress(json.dumps(metadonnees, ensure_ascii=False).encode("utf-8"), mtime=0)
    o_meta = TAILLE_ENTETE + len(racine)
    o_feuilles = o_meta + len(meta)
    o_donnees = o_feuilles + len(feuilles)
    o, s, e, n = (round(v * 1e7) for v in bornes)
    zooms = [z for z, _, _ in tuiles]
    return _ENTETE.pack(
        _MAGIE, TAILLE_ENTETE, len(racine), o_meta, len(meta), o_feuilles, len(feuilles),
        o_donnees, len(donnees), len(entrees), len(entrees), len(positions),
        0, GZIP, compression, sorte, min(zooms), max(zooms), o, s, e, n,
        min(zooms), (o + e) // 2, (s + n) // 2) + racine + meta + feuilles + bytes(donnees)
