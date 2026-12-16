"""Fabrique relief.pmtiles, le relief de la vue 3D, a partir des "Terrain Tiles" publiques.

    python carte/preparer_relief.py DOSSIER_SORTIE [--cache DOSSIER]

Bibliotheque standard seulement. Zones : lignes "relief" de zones.conf. Pour chaque tuile
Terrarium (PNG, altitude = R * 256 + G + B / 256 - 32768) :
  - les fonds marins (altitude negative) sont ramenes a 0 : la mer est une surface plate ;
  - l'altitude est arrondie au demi-metre : le fichier pese environ deux fois moins.
Toutes les tuiles vont dans une archive PMTiles v3, servie comme les fonds de carte.

Le fichier produit ne va jamais dans git : le copier dans <donnees>/carte/ sur la Pi.
Source : https://registry.opendata.aws/terrain-tiles/ (Mapzen / AWS ; SRTM, EU-DEM...).
"""
import argparse
import gzip
import json
import math
import struct
import sys
import time
import urllib.error
import urllib.request
import zlib
from pathlib import Path

SOURCE = "https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png"
ZONES = Path(__file__).with_name("zones.conf")
COTE = 256
PAS = 128                 # en 1/256 m : demi-metre
NIVEAU_MER = 32768 * 256  # altitude 0, en 1/256 m
DELAI_S = 30
ESSAIS = 5


# --- tuiles ------------------------------------------------------------------------------

def tuile(lat: float, lon: float, z: int) -> tuple[int, int]:
    n = 2 ** z
    x = int((lon + 180) / 360 * n)
    y = int((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n)
    return min(max(x, 0), n - 1), min(max(y, 0), n - 1)


def lire_zones(chemin: Path) -> list[tuple[str, float, float, float, float, int]]:
    """(nom, lat_sud, lat_nord, lon_ouest, lon_est, zoom_max) des lignes "relief"."""
    zones = []
    for ligne in chemin.read_text(encoding="utf-8").splitlines():
        mots = ligne.split("#")[0].split()
        if mots and mots[0] == "relief":
            s, n, o, e = map(float, mots[2:6])
            if not (s < n and o < e):
                raise ValueError(f"zone vide : {ligne}")
            zones.append((mots[1], s, n, o, e, int(mots[6])))
    return zones


def tuiles_des_zones(zones) -> list[tuple[int, int, int]]:
    """Tuiles (z, x, y) de toutes les zones et de tous les zooms, de 0 a celui de la zone."""
    voulues = set()
    for _, s, n, o, e, zoom in zones:
        for z in range(zoom + 1):
            x0, y0 = tuile(n, o, z)
            x1, y1 = tuile(s, e, z)
            voulues |= {(z, x, y) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1)}
    return sorted(voulues)


# --- PNG (RVB 8 bits, sans entrelacement : le seul format de la source) ---------------------

def lire_png(donnees: bytes) -> tuple[int, int, bytes]:
    """(largeur, hauteur, octets RVB)."""
    if donnees[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("pas un PNG")
    i, idat, entete = 8, b"", None
    while i < len(donnees):
        taille, sorte = struct.unpack(">I4s", donnees[i:i + 8])
        corps = donnees[i + 8:i + 8 + taille]
        if sorte == b"IHDR":
            entete = struct.unpack(">IIBBBBB", corps)
        elif sorte == b"IDAT":
            idat += corps
        i += 12 + taille
    if entete is None or entete[2:] != (8, 2, 0, 0, 0):
        raise ValueError(f"PNG RVB 8 bits attendu : {entete}")
    largeur, hauteur = entete[:2]
    brut, pas = zlib.decompress(idat), largeur * 3
    avant, sortie = bytearray(pas), bytearray()
    for y in range(hauteur):
        debut = y * (pas + 1)
        filtre, ligne = brut[debut], bytearray(brut[debut + 1:debut + 1 + pas])
        if filtre == 1:
            for k in range(3, pas):
                ligne[k] = (ligne[k] + ligne[k - 3]) & 255
        elif filtre == 2:
            for k in range(pas):
                ligne[k] = (ligne[k] + avant[k]) & 255
        elif filtre == 3:
            for k in range(pas):
                gauche = ligne[k - 3] if k >= 3 else 0
                ligne[k] = (ligne[k] + (gauche + avant[k]) // 2) & 255
        elif filtre == 4:
            for k in range(pas):
                a = ligne[k - 3] if k >= 3 else 0
                b, c = avant[k], avant[k - 3] if k >= 3 else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                ligne[k] = (ligne[k] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        elif filtre:
            raise ValueError(f"filtre PNG inconnu : {filtre}")
        sortie += ligne
        avant = ligne
    return largeur, hauteur, bytes(sortie)


def ecrire_png(largeur: int, hauteur: int, rvb: bytes) -> bytes:
    def bloc(sorte: bytes, corps: bytes) -> bytes:
        return (struct.pack(">I", len(corps)) + sorte + corps
                + struct.pack(">I", zlib.crc32(sorte + corps)))
    pas = largeur * 3
    # filtre "haut" : des lignes voisines se ressemblent, la difference se comprime bien
    lignes, avant = bytearray(), bytes(pas)
    for y in range(hauteur):
        ligne = rvb[y * pas:(y + 1) * pas]
        lignes.append(2)
        lignes += bytes((a - b) & 255 for a, b in zip(ligne, avant))
        avant = ligne
    return (b"\x89PNG\r\n\x1a\n" + bloc(b"IHDR", struct.pack(">IIBBBBB", largeur, hauteur, 8, 2, 0, 0, 0))
            + bloc(b"IDAT", zlib.compress(bytes(lignes), 9)) + bloc(b"IEND", b""))


def aplanir(rvb: bytes) -> bytes:
    """Mer a 0 m, altitude arrondie au demi-metre."""
    sortie = bytearray(len(rvb))
    for i in range(0, len(rvb), 3):
        v = rvb[i] << 16 | rvb[i + 1] << 8 | rvb[i + 2]
        v = max(NIVEAU_MER, (v + PAS // 2) // PAS * PAS)
        sortie[i], sortie[i + 1], sortie[i + 2] = v >> 16, v >> 8 & 255, v & 255
    return bytes(sortie)


# --- archive PMTiles v3 ------------------------------------------------------------------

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


def _varint(v: int) -> bytes:
    sortie = bytearray()
    while v > 127:
        sortie.append(v & 127 | 128)
        v >>= 7
    sortie.append(v)
    return bytes(sortie)


def ecrire_pmtiles(tuiles: dict[tuple[int, int, int], bytes], bornes, zoom_min: int,
                   zoom_max: int, metadonnees: dict) -> bytes:
    """Archive a un seul repertoire racine ; les tuiles identiques (mer) ne sont ecrites
    qu'une fois. bornes : (lon_ouest, lat_sud, lon_est, lat_nord)."""
    donnees, positions, entrees = bytearray(), {}, []
    for zxy in sorted(tuiles, key=lambda t: numero(*t)):
        corps = tuiles[zxy]
        if corps not in positions:
            positions[corps] = len(donnees)
            donnees += corps
        entrees.append((numero(*zxy), positions[corps], len(corps)))
    rep = bytearray(_varint(len(entrees)))
    avant = 0
    for ident, _, _ in entrees:
        rep += _varint(ident - avant)
        avant = ident
    rep += b"".join(_varint(1) for _ in entrees)               # longueur de suite
    rep += b"".join(_varint(taille) for _, _, taille in entrees)
    rep += b"".join(_varint(pos + 1) for _, pos, _ in entrees)
    racine = gzip.compress(bytes(rep), mtime=0)
    if 127 + len(racine) > 16384:
        raise ValueError("trop de tuiles pour un seul repertoire racine")
    meta = gzip.compress(json.dumps(metadonnees, ensure_ascii=False).encode("utf-8"), mtime=0)
    o_meta = 127 + len(racine)
    o_donnees = o_meta + len(meta)
    o, s, e, n = (round(v * 1e7) for v in bornes)
    entete = b"PMTiles\x03" + struct.pack(
        "<11Q", 127, len(racine), o_meta, len(meta), o_donnees, 0, o_donnees, len(donnees),
        len(entrees), len(entrees), len(positions))
    # groupe, repertoires en gzip, tuiles sans compression de plus, type PNG
    entete += struct.pack("<6B", 0, 2, 1, 2, zoom_min, zoom_max)
    entete += struct.pack("<4i", o, s, e, n)
    entete += struct.pack("<B2i", zoom_min, (o + e) // 2, (s + n) // 2)
    assert len(entete) == 127
    return entete + racine + meta + bytes(donnees)


# --- programme ---------------------------------------------------------------------------

def telecharger(z: int, x: int, y: int, cache: Path | None) -> bytes:
    if cache is not None and (f := cache / f"{z}-{x}-{y}.png").is_file():
        return f.read_bytes()
    requete = urllib.request.Request(SOURCE.format(z=z, x=x, y=y),
                                     headers={"User-Agent": "preparer_relief"})
    for essai in range(1, ESSAIS + 1):
        try:
            with urllib.request.urlopen(requete, timeout=DELAI_S) as r:
                donnees = r.read()
            break
        except urllib.error.HTTPError:
            raise                                # refus du serveur : insister ne sert a rien
        except OSError:                          # coupure passagere (DNS, Wi-Fi...)
            if essai == ESSAIS:
                raise
            time.sleep(2 * essai)
    if cache is not None:
        cache.mkdir(parents=True, exist_ok=True)
        f.write_bytes(donnees)
    return donnees


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Relief de la vue 3D (relief.pmtiles)")
    p.add_argument("sortie", type=Path, help="dossier ou ecrire relief.pmtiles")
    p.add_argument("--cache", type=Path, help="dossier ou garder les tuiles telechargees")
    args = p.parse_args(argv)
    zones = lire_zones(ZONES)
    if not zones:
        print("aucune ligne relief dans zones.conf", file=sys.stderr)
        return 1
    voulues = tuiles_des_zones(zones)
    print(f"{len(voulues)} tuiles pour {', '.join(z[0] for z in zones)}")
    tuiles = {}
    for i, zxy in enumerate(voulues, start=1):
        largeur, hauteur, rvb = lire_png(telecharger(*zxy, args.cache))
        if (largeur, hauteur) != (COTE, COTE):
            raise ValueError(f"tuile {zxy} : {largeur} x {hauteur}")
        tuiles[zxy] = ecrire_png(largeur, hauteur, aplanir(rvb))
        if i % 25 == 0 or i == len(voulues):
            print(f"  {i} / {len(voulues)}", flush=True)
    bornes = (min(z[3] for z in zones), min(z[1] for z in zones),
              max(z[4] for z in zones), max(z[2] for z in zones))
    archive = ecrire_pmtiles(tuiles, bornes, 0, max(z[5] for z in zones), {
        "name": "relief", "encoding": "terrarium",
        "attribution": "Terrain Tiles (Mapzen, AWS) ; SRTM, EU-DEM"})
    args.sortie.mkdir(parents=True, exist_ok=True)
    cible = args.sortie / "relief.pmtiles"
    cible.write_bytes(archive)
    print(f"{cible} : {len(archive) / 1e6:.1f} Mo")
    return 0


if __name__ == "__main__":
    sys.exit(main())
