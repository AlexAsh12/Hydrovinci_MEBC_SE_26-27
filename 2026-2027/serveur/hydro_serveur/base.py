"""Base SQLite complete du serveur sol (complet.db).

Aucune fonction ne valide la transaction : l'appelant entoure les ecritures
d'un `with conn:`. Un seul processus (le collecteur) ecrit ; les autres
lisent avec ouvrir_lecture (WAL).
"""
import json
import math
import sqlite3
from pathlib import Path
from typing import Iterable

COLONNES = {
    "imu": ("roulis", "tangage", "cap", "precision", "incertitude"),
    "mouv": ("acc_avant", "acc_lateral", "acc_vertical", "vit_roulis", "vit_tangage", "giration"),
    "vitesse": ("src", "ms", "sigma"),
    "gps": ("fix", "lat", "lon", "vit", "cap", "alt", "heure"),
    "bms": ("id", "ok", "tension", "courant", "soc", "restant", "cellules", "temps"),
    "temp": ("sondes",),
    "power": ("mv", "ma", "mw"),
}
# Type des colonnes : LISTES (gardees en texte JSON), TEXTES (chaines) ; toutes les autres
# sont numeriques. inserer ecrit NULL a la place d'une valeur d'un autre type (R23).
LISTES = frozenset({"cellules", "temps", "sondes"})
TEXTES = frozenset({"src", "heure"})
ENTIER_MIN, ENTIER_MAX = -2**63, 2**63 - 1   # entiers que sqlite sait garder

_TABLES_DONNEES = (*COLONNES, "evenements")


def _schema() -> str:
    lignes = []
    for sorte, cols in COLONNES.items():
        lignes.append(
            f"CREATE TABLE IF NOT EXISTS {sorte} (ts INTEGER NOT NULL, source TEXT NOT NULL, "
            f"fichier_id INTEGER, {', '.join(cols)});"
            f"CREATE INDEX IF NOT EXISTS {sorte}_ts ON {sorte}(ts);"
            f"CREATE INDEX IF NOT EXISTS {sorte}_fichier ON {sorte}(fichier_id);")
    lignes.append("""
CREATE TABLE IF NOT EXISTS evenements (ts INTEGER NOT NULL, source TEXT NOT NULL,
    fichier_id INTEGER, t TEXT NOT NULL, json TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS evenements_t_ts ON evenements(t, ts);
CREATE INDEX IF NOT EXISTS evenements_ts ON evenements(ts);
CREATE INDEX IF NOT EXISTS evenements_fichier ON evenements(fichier_id);
CREATE TABLE IF NOT EXISTS fichiers (id INTEGER PRIMARY KEY, cle TEXT UNIQUE NOT NULL,
    nom TEXT NOT NULL, archive TEXT NOT NULL, sha256 TEXT NOT NULL, numero INTEGER NOT NULL,
    up_debut INTEGER NOT NULL, up_fin INTEGER NOT NULL, decalage_propre INTEGER,
    decalage_main INTEGER, decalage INTEGER, origine TEXT, ts_debut INTEGER, ts_fin INTEGER,
    importe_ms INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS sorties (id INTEGER PRIMARY KEY, debut_ms INTEGER NOT NULL,
    fin_ms INTEGER NOT NULL, nom TEXT NOT NULL, manuelle INTEGER NOT NULL DEFAULT 0,
    publiee INTEGER NOT NULL DEFAULT 0, distance_m REAL, vmax_ms REAL);
CREATE TABLE IF NOT EXISTS balises (id INTEGER PRIMARY KEY, nom TEXT NOT NULL,
    lat REAL NOT NULL, lon REAL NOT NULL, couleur TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS reglages (cle TEXT PRIMARY KEY, valeur TEXT NOT NULL);
""")
    return "".join(lignes)


def ouvrir(chemin: Path) -> sqlite3.Connection:
    """Ouvre (et cree si besoin) la base en ecriture ; peut etre rappelee."""
    chemin = Path(chemin)
    chemin.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(chemin)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.executescript(_schema())
    return conn


def ouvrir_lecture(chemin: Path) -> sqlite3.Connection:
    """Ouvre la base en lecture seule (Windows et Linux)."""
    conn = sqlite3.connect(Path(chemin).resolve().as_uri() + "?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def _texte(v) -> bool:
    """Vrai pour une chaine que sqlite peut ecrire (UTF-8 valide : pas de demi-paire seule)."""
    if not isinstance(v, str):
        return False
    try:
        v.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _json(v, **options) -> str | None:
    """Texte JSON de v, ou None s'il ne s'ecrit pas (NaN, infini, objet, chaine invalide...)."""
    try:
        texte = json.dumps(v, allow_nan=False, **options)
    except (TypeError, ValueError, RecursionError):
        return None
    return texte if _texte(texte) else None


def _valeur(colonne: str, v):
    """Valeur a ecrire dans une colonne typee, ou None si v n'a pas le type de la colonne."""
    if colonne in LISTES:
        return _json(v) if isinstance(v, list) else None
    if colonne in TEXTES:
        return v if _texte(v) else None
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v if ENTIER_MIN <= v <= ENTIER_MAX else None
    if isinstance(v, float):
        return v if math.isfinite(v) else None
    return None


def inserer(conn, evenements: Iterable[dict], source: str, fichier_id: int | None = None) -> int:
    """Insere les evenements ; rend leur nombre.

    Ne leve pas sur une valeur mal formee (R23) : une colonne numerique ne prend qu'un nombre
    fini (pas un bool, entier dans les limites de sqlite), une colonne de texte une chaine, une
    colonne de liste une liste ; sinon elle reste NULL. Dans la table evenements, une cle dont
    la valeur ne s'ecrit pas en JSON est retiree. Sans "ts" entier ou sans "t" chaine (ce qui
    identifie l'evenement) : ValueError.
    """
    n = 0
    for ev in evenements:
        ts, t = ev.get("ts"), ev.get("t")
        if (not isinstance(ts, int) or isinstance(ts, bool)
                or not ENTIER_MIN <= ts <= ENTIER_MAX):
            raise ValueError(f"evenement sans ts entier : {ev!r}")
        if not _texte(t):
            raise ValueError(f"evenement sans t : {ev!r}")
        if t in COLONNES:
            cols = COLONNES[t]
            conn.execute(
                f"INSERT INTO {t} (ts, source, fichier_id, {', '.join(cols)}) "
                f"VALUES (?, ?, ?, {', '.join('?' * len(cols))})",
                (ts, source, fichier_id, *(_valeur(c, ev.get(c)) for c in cols)))
        else:
            corps = {k: v for k, v in ev.items()
                     if k not in ("ts", "up") and _json({k: v}, ensure_ascii=False) is not None}
            conn.execute(
                "INSERT INTO evenements (ts, source, fichier_id, t, json) VALUES (?, ?, ?, ?, ?)",
                (ts, source, fichier_id, t,
                 json.dumps(corps, ensure_ascii=False, separators=(",", ":"))))
        n += 1
    return n


def effacer(conn, debut_ms: int, fin_ms: int, *, source: str | None = None) -> None:
    """Efface les donnees dont ts est dans [debut_ms, fin_ms] (bornes incluses)."""
    for table in _TABLES_DONNEES:
        requete = f"DELETE FROM {table} WHERE ts BETWEEN ? AND ?"
        params = [debut_ms, fin_ms]
        if source is not None:
            requete += " AND source = ?"
            params.append(source)
        conn.execute(requete, params)


def effacer_fichier(conn, fichier_id: int) -> None:
    """Efface toutes les donnees venant d'un fichier de la boite noire."""
    for table in _TABLES_DONNEES:
        conn.execute(f"DELETE FROM {table} WHERE fichier_id = ?", (fichier_id,))


def lire(conn, debut_ms: int, fin_ms: int, sortes: Iterable[str] | None = None) -> list[dict]:
    """Evenements de [debut_ms, fin_ms] tries par ts ; colonnes NULL omises."""
    voulues = None if sortes is None else set(sortes)
    out = []
    for sorte, cols in COLONNES.items():
        if voulues is not None and sorte not in voulues:
            continue
        for r in conn.execute(
                f"SELECT ts, {', '.join(cols)} FROM {sorte} WHERE ts BETWEEN ? AND ?",
                (debut_ms, fin_ms)):
            ev = {"t": sorte, "ts": r["ts"]}
            for c in cols:
                v = r[c]
                if v is None:
                    continue
                ev[c] = json.loads(v) if c in LISTES else v
            out.append(ev)
    requete = "SELECT ts, t, json FROM evenements WHERE ts BETWEEN ? AND ?"
    params: list = [debut_ms, fin_ms]
    if voulues is not None:
        autres = sorted(voulues - set(COLONNES))
        if autres:
            requete += f" AND t IN ({', '.join('?' * len(autres))})"
            params += autres
        else:
            requete = None
    if requete:
        for r in conn.execute(requete, params):
            ev = json.loads(r["json"])
            ev["t"] = r["t"]
            ev["ts"] = r["ts"]
            out.append(ev)
    out.sort(key=lambda e: e["ts"])
    return out


def reglage(conn, cle: str, defaut: str | None = None) -> str | None:
    r = conn.execute("SELECT valeur FROM reglages WHERE cle = ?", (cle,)).fetchone()
    return defaut if r is None else r["valeur"]


def regler(conn, cle: str, valeur: str) -> None:
    conn.execute("INSERT INTO reglages (cle, valeur) VALUES (?, ?) "
                 "ON CONFLICT(cle) DO UPDATE SET valeur = excluded.valeur", (cle, valeur))
