"""Base SQLite de la console (console.db) : membres, passkeys, sessions, journal.

Aucune fonction ne valide la transaction : l'appelant entoure les ecritures
d'un `with conn:` (journaliser valide elle-meme, pour ne jamais perdre une trace).
"""
import json
import sqlite3
import time
from pathlib import Path

from ..base import reglage, regler  # noqa: F401 - meme table "reglages" que complet.db

_SCHEMA = """
CREATE TABLE IF NOT EXISTS membres (id INTEGER PRIMARY KEY, nom TEXT UNIQUE NOT NULL,
    cree_ms INTEGER NOT NULL, actif INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS passkeys (id BLOB PRIMARY KEY, membre_id INTEGER NOT NULL,
    cle_publique BLOB NOT NULL, compteur INTEGER NOT NULL DEFAULT 0, cree_ms INTEGER NOT NULL,
    dernier_ms INTEGER);
CREATE INDEX IF NOT EXISTS passkeys_membre ON passkeys(membre_id);
CREATE TABLE IF NOT EXISTS invitations (code_hache TEXT PRIMARY KEY, nom TEXT NOT NULL,
    cree_ms INTEGER NOT NULL, expire_ms INTEGER NOT NULL, utilise_ms INTEGER,
    par_membre_id INTEGER);
CREATE TABLE IF NOT EXISTS sessions (jeton_hache TEXT PRIMARY KEY, membre_id INTEGER NOT NULL,
    cree_ms INTEGER NOT NULL, vu_ms INTEGER NOT NULL, expire_ms INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS journal (id INTEGER PRIMARY KEY, ts INTEGER NOT NULL, membre TEXT,
    tailscale TEXT, action TEXT NOT NULL, detail TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS messages (id INTEGER PRIMARY KEY, ts INTEGER NOT NULL, membre TEXT,
    texte TEXT NOT NULL, statut TEXT NOT NULL, erreur TEXT);
CREATE TABLE IF NOT EXISTS reglages (cle TEXT PRIMARY KEY, valeur TEXT NOT NULL);
"""


def ouvrir(chemin: Path) -> sqlite3.Connection:
    """Ouvre (et cree si besoin) console.db ; peut etre rappelee."""
    chemin = Path(chemin)
    chemin.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(chemin)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.executescript(_SCHEMA)
    return conn


def journaliser(conn: sqlite3.Connection, membre: str | None, tailscale: str | None,
                action: str, detail: dict) -> int:
    """Ajoute une ligne au journal et la valide ; renvoie son id."""
    with conn:
        cur = conn.execute(
            "INSERT INTO journal (ts, membre, tailscale, action, detail) VALUES (?, ?, ?, ?, ?)",
            (time.time_ns() // 1_000_000, membre, tailscale, action,
             json.dumps(detail, ensure_ascii=False)))
    return cur.lastrowid


def journal(conn: sqlite3.Connection, avant_id: int | None = None, n: int = 100) -> list[dict]:
    """Les n actions les plus recentes (id < avant_id si donne), la plus recente d'abord."""
    if avant_id is None:
        lignes = conn.execute("SELECT * FROM journal ORDER BY id DESC LIMIT ?", (n,))
    else:
        lignes = conn.execute(
            "SELECT * FROM journal WHERE id < ? ORDER BY id DESC LIMIT ?", (avant_id, n))
    return [{"id": l["id"], "ts": l["ts"], "membre": l["membre"], "tailscale": l["tailscale"],
             "action": l["action"], "detail": json.loads(l["detail"])} for l in lignes]
