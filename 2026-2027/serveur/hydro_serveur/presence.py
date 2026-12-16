"""Quand le bateau etait en ligne, quand il ne l'etait plus.

Le collecteur ecrit un evenement "presence" dans complet.db a chaque changement :

    {"t": "presence", "ts": debut de la periode, "en_ligne": true | false | null, "reseau": ...}

false : le bateau ne repond plus (ts est l'heure de son dernier signe de vie) ; null : le
serveur sol etait arrete, on ne sait pas. En 4G le lien est coupe expres entre deux sondages :
le bateau compte comme en ligne tant qu'il repond a chaque sondage."""
import json

from . import base

VIVANT = "collecteur_vivant_ms"   # reglage : derniere fois ou le collecteur tournait
TROU_MS = 120_000                 # serveur arrete moins longtemps (mise a jour) : pas montre


def dernier(conn) -> dict | None:
    """Le dernier changement enregistre, ou None."""
    r = conn.execute("SELECT ts, json FROM evenements WHERE t = 'presence' "
                     "ORDER BY ts DESC, rowid DESC LIMIT 1").fetchone()
    return None if r is None else {**json.loads(r["json"]), "t": "presence", "ts": r["ts"]}


def trou(conn, maintenant: int) -> dict | None:
    """Evenement a ecrire au demarrage du collecteur : etat inconnu depuis son arret."""
    avant = dernier(conn)
    if avant is None or avant.get("en_ligne") is None:
        return None
    vivant = int(base.reglage(conn, VIVANT, "0"))
    return {"t": "presence", "ts": min(maintenant, max(vivant, avant["ts"])), "en_ligne": None}


def periodes(conn, debut_ms: int, fin_ms: int) -> list[dict]:
    """Periodes de [debut_ms, fin_ms], dans l'ordre : {"debut_ms", "fin_ms", "en_ligne",
    "reseau"}. La premiere commence a debut_ms si l'etat d'avant est connu."""
    lignes = conn.execute(
        "SELECT ts, json FROM evenements WHERE t = 'presence' AND ts <= ? AND ts >= "
        "COALESCE((SELECT MAX(ts) FROM evenements WHERE t = 'presence' AND ts <= ?), ?) "
        "ORDER BY ts, rowid", (fin_ms, debut_ms, debut_ms)).fetchall()
    suite: list[dict] = []
    for r in lignes:
        ev = json.loads(r["json"])
        en_ligne = ev.get("en_ligne")
        ts = max(r["ts"], debut_ms)
        if suite:
            suite[-1]["fin_ms"] = ts
            if suite[-1]["en_ligne"] is None and ts - suite[-1]["debut_ms"] < TROU_MS:
                suite.pop()                              # arret bref du serveur : oublie
            elif suite[-1]["fin_ms"] <= suite[-1]["debut_ms"]:
                suite.pop()
        if suite and suite[-1]["en_ligne"] == en_ligne:
            continue
        suite.append({"debut_ms": ts, "fin_ms": fin_ms, "en_ligne": en_ligne,
                      "reseau": ev.get("reseau")})
    for avant, apres in zip(suite, suite[1:]):
        avant["fin_ms"] = apres["debut_ms"]
    if suite:
        suite[-1]["fin_ms"] = fin_ms
    return suite
