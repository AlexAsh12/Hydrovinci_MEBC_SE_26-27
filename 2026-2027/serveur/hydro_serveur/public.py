"""Filtre public et base publique (public.db).

Barriere de securite : seul ce qui est explicitement liste ici peut sortir vers le site
public. Le filtre CONSTRUIT chaque evenement public a partir de cles autorisees ; il ne copie
jamais un evenement pour en retirer des cles. Aucun champ d'energie (soc, tension, courant,
restant, cellules, mv, ma, mw) ni sorte bms/power n'est jamais emis ; les temperatures des
batteries sortent seulement transformees en evenement "batteries".
"""
import json
import math
import sqlite3
from pathlib import Path
from typing import Iterable

from .base import lire
from .sorties import lister

DUREE_VIE_BATTERIE_MS = 30_000

_SCHEMA = """
CREATE TABLE IF NOT EXISTS gps (ts INTEGER NOT NULL, lat, lon, vit, cap);
CREATE TABLE IF NOT EXISTS vitesse (ts INTEGER NOT NULL, ms);
CREATE TABLE IF NOT EXISTS imu (ts INTEGER NOT NULL, roulis, tangage, cap);
CREATE TABLE IF NOT EXISTS batteries (ts INTEGER NOT NULL, liste TEXT NOT NULL, max REAL);
CREATE INDEX IF NOT EXISTS gps_ts ON gps(ts);
CREATE INDEX IF NOT EXISTS vitesse_ts ON vitesse(ts);
CREATE INDEX IF NOT EXISTS imu_ts ON imu(ts);
CREATE INDEX IF NOT EXISTS batteries_ts ON batteries(ts);
CREATE TABLE IF NOT EXISTS sorties (id INTEGER PRIMARY KEY, debut_ms, fin_ms, nom, distance_m, vmax_ms);
CREATE TABLE IF NOT EXISTS balises (nom TEXT NOT NULL, lat REAL NOT NULL, lon REAL NOT NULL, couleur TEXT NOT NULL);
"""
_TABLES_TEMPS = ("gps", "vitesse", "imu", "batteries")


def nombre(v) -> bool:
    """Vrai pour un nombre fini et exact : flottant fini ou entier de valeur absolue au plus
    2**53 (ni bool, ni NaN, ni infini, ni entier demesure)."""
    if isinstance(v, bool):
        return False
    if isinstance(v, int):
        return abs(v) <= 2**53
    return isinstance(v, float) and math.isfinite(v)


class FiltrePublic:
    """Filtre a etat : garde la derniere temperature connue de chaque capteur de batterie."""

    def __init__(self, sondes: frozenset[str], prefixe: str) -> None:
        self._sondes = frozenset(s.upper() for s in sondes)
        self._prefixe = prefixe
        self._valeurs: dict[tuple, tuple[str, float, int]] = {}  # cle -> (nom, c, ts)

    def filtrer(self, ev: dict) -> list[dict]:
        """0 ou 1 evenement public pour un evenement du bateau."""
        ts = ev.get("ts")
        if not isinstance(ts, int) or isinstance(ts, bool):
            return []
        t = ev.get("t")
        if t == "gps":
            return self._gps(ev, ts)
        if t == "vitesse":
            return [{"t": "vitesse", "ts": ts, "ms": ev["ms"]}] if nombre(ev.get("ms")) else []
        if t == "imu":
            sortie = {"t": "imu", "ts": ts}
            for cle in ("roulis", "tangage", "cap"):
                if nombre(ev.get(cle)):
                    sortie[cle] = ev[cle]
            return [sortie]
        if t == "bms":
            self._maj_bms(ev, ts)
            return self._batteries(ts)
        if t == "temp":
            self._maj_sondes(ev, ts)
            return self._batteries(ts)
        if t == "liaison":
            if not isinstance(ev.get("connecte"), bool):
                return []
            sortie = {"t": "liaison", "ts": ts, "connecte": ev["connecte"]}
            dernier = ev.get("dernier_ms")
            if isinstance(dernier, int) and not isinstance(dernier, bool) and dernier >= 0:
                sortie["dernier_ms"] = dernier
            return [sortie]
        if t == "direct":
            if not isinstance(ev.get("allume"), bool):
                return []
            sortie = {"t": "direct", "ts": ts, "allume": ev["allume"]}
            depuis = ev.get("depuis_ms")         # debut de la trace montree par le site
            if ev["allume"] and isinstance(depuis, int) and not isinstance(depuis, bool) and depuis >= 0:
                sortie["depuis_ms"] = depuis
            return [sortie]
        return []

    @staticmethod
    def _gps(ev: dict, ts: int) -> list[dict]:
        if ev.get("fix") != 1 or not nombre(ev.get("lat")) or not nombre(ev.get("lon")):
            return []
        sortie = {"t": "gps", "ts": ts, "lat": ev["lat"], "lon": ev["lon"]}
        if nombre(ev.get("vit")):
            sortie["vit"] = ev["vit"]
        if nombre(ev.get("cap")) and ev["cap"] >= 0:
            sortie["cap"] = ev["cap"]
        return [sortie]

    def _maj_bms(self, ev: dict, ts: int) -> None:
        ident = ev.get("id")
        if not isinstance(ident, int) or not nombre(ident):
            return   # l'id entre dans le nom public : un entier, rien d'autre
        if "ok" in ev and not ev["ok"]:
            return
        temps = ev.get("temps")
        if not isinstance(temps, list):
            return
        for i, dixiemes in enumerate(temps, start=1):
            if nombre(dixiemes):
                self._valeurs[("bms", ident, i)] = (
                    f"Batterie {ident} - capteur {i}", round(dixiemes / 10, 1), ts)

    def _maj_sondes(self, ev: dict, ts: int) -> None:
        sondes = ev.get("sondes")
        if not isinstance(sondes, list):
            return
        for s in sondes:
            if not isinstance(s, dict) or not isinstance(s.get("rom"), str) or not nombre(s.get("c")):
                continue
            rom = s["rom"]
            nom = s.get("nom") if isinstance(s.get("nom"), str) else None
            if rom.upper() in self._sondes or (nom and nom.startswith(self._prefixe)):
                self._valeurs[("sonde", rom.upper())] = (nom or rom, round(s["c"] / 100, 2), ts)

    def _batteries(self, ts: int) -> list[dict]:
        for cle in [k for k, (_, _, t) in self._valeurs.items() if ts - t > DUREE_VIE_BATTERIE_MS]:
            del self._valeurs[cle]
        if not self._valeurs:
            return []
        liste = sorted(({"nom": nom, "c": c} for nom, c, _ in self._valeurs.values()),
                       key=lambda x: x["nom"])
        return [{"t": "batteries", "ts": ts, "liste": liste, "max": max(x["c"] for x in liste)}]


def ouvrir_public(chemin: Path) -> sqlite3.Connection:
    """Ouvre (et cree si besoin) public.db en ecriture ; peut etre rappelee."""
    chemin = Path(chemin)
    chemin.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(chemin)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.executescript(_SCHEMA)
    return conn


def inserer_public(connp, evenements: Iterable[dict]) -> int:
    """Enregistre les evenements publics (gps, vitesse, imu, batteries) ; rend leur nombre.
    Ignore liaison et direct. Ne valide pas la transaction."""
    n = 0
    for ev in evenements:
        t = ev.get("t")
        if t == "gps":
            connp.execute("INSERT INTO gps (ts, lat, lon, vit, cap) VALUES (?, ?, ?, ?, ?)",
                          (ev["ts"], ev["lat"], ev["lon"], ev.get("vit"), ev.get("cap")))
        elif t == "vitesse":
            connp.execute("INSERT INTO vitesse (ts, ms) VALUES (?, ?)", (ev["ts"], ev["ms"]))
        elif t == "imu":
            connp.execute("INSERT INTO imu (ts, roulis, tangage, cap) VALUES (?, ?, ?, ?)",
                          (ev["ts"], ev.get("roulis"), ev.get("tangage"), ev.get("cap")))
        elif t == "batteries":
            connp.execute("INSERT INTO batteries (ts, liste, max) VALUES (?, ?, ?)",
                          (ev["ts"], json.dumps(ev["liste"]), ev.get("max")))
        else:
            continue
        n += 1
    return n


def remplacer_balises(connp, liste: Iterable[dict]) -> None:
    """Balises du parcours que l'equipe montre au public ; liste vide : aucune."""
    with connp:
        connp.execute("DELETE FROM balises")
        connp.executemany("INSERT INTO balises (nom, lat, lon, couleur) VALUES (?, ?, ?, ?)",
                          [(b["nom"], b["lat"], b["lon"], b["couleur"]) for b in liste])


def _zones(connc, debut_ms: int, fin_ms: int, direct_depuis_ms: int | None) -> list[tuple[int, int]]:
    """Zones a recopier, coupees a la periode et fusionnees si elles se touchent."""
    zones = []
    for s in lister(connc):
        if s["publiee"] and s["debut_ms"] <= fin_ms and s["fin_ms"] >= debut_ms:
            zones.append((max(s["debut_ms"], debut_ms), min(s["fin_ms"], fin_ms)))
    if direct_depuis_ms is not None and direct_depuis_ms <= fin_ms:
        zones.append((max(direct_depuis_ms, debut_ms), fin_ms))
    zones.sort()
    fusion: list[list[int]] = []
    for a, b in zones:
        if fusion and a <= fusion[-1][1]:
            fusion[-1][1] = max(fusion[-1][1], b)
        else:
            fusion.append([a, b])
    return [(a, b) for a, b in fusion]


def rafraichir(connc, connp, debut_ms: int, fin_ms: int, sondes: frozenset[str], prefixe: str,
               direct_depuis_ms: int | None) -> None:
    """Recalcule public.db sur [debut_ms, fin_ms] a partir de complet.db."""
    zones = _zones(connc, debut_ms, fin_ms, direct_depuis_ms)
    publiees = [s for s in lister(connc) if s["publiee"]]
    with connp:
        for table in _TABLES_TEMPS:
            connp.execute(f"DELETE FROM {table} WHERE ts BETWEEN ? AND ?", (debut_ms, fin_ms))
        for a, b in zones:
            filtre = FiltrePublic(sondes, prefixe)
            publics = [p for ev in lire(connc, a, b, ["gps", "vitesse", "imu", "bms", "temp"])
                       for p in filtre.filtrer(ev)]
            inserer_public(connp, publics)
        connp.execute("DELETE FROM sorties")
        connp.executemany(
            "INSERT INTO sorties (id, debut_ms, fin_ms, nom, distance_m, vmax_ms) VALUES (?, ?, ?, ?, ?, ?)",
            [(s["id"], s["debut_ms"], s["fin_ms"], s["nom"], s["distance_m"], s["vmax_ms"])
             for s in publiees])
