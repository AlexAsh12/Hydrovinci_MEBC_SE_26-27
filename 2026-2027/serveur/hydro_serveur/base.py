"""Base SQLite complete du serveur sol (complet.db).

Aucune fonction ne valide la transaction : l'appelant entoure les ecritures
d'un `with conn:`. Un seul processus (le collecteur) ecrit ; les autres
lisent avec ouvrir_lecture (WAL).
"""
import json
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
LISTES = frozenset({"cellules", "temps", "sondes"})  # gardees en texte JSON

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


def inserer(conn, evenements: Iterable[dict], source: str, fichier_id: int | None = None) -> int:
    """Insere les evenements ; rend leur nombre. Sans "ts" : ValueError."""
    n = 0
    for ev in evenements:
        if "ts" not in ev:
            raise ValueError(f"evenement sans ts : {ev!r}")
        t = ev["t"]
        if t in COLONNES:
            cols = COLONNES[t]
            valeurs = []
            for c in cols:
                v = ev.get(c)
                if c in LISTES and v is not None:
                    v = json.dumps(v)
                valeurs.append(v)
            conn.execute(
                f"INSERT INTO {t} (ts, source, fichier_id, {', '.join(cols)}) "
                f"VALUES (?, ?, ?, {', '.join('?' * len(cols))})",
                (ev["ts"], source, fichier_id, *valeurs))
        else:
            corps = {k: v for k, v in ev.items() if k not in ("ts", "up")}
            conn.execute(
                "INSERT INTO evenements (ts, source, fichier_id, t, json) VALUES (?, ?, ?, ?, ?)",
                (ev["ts"], source, fichier_id, t,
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
