"""Quand le bateau etait en ligne, quand il ne l'etait plus.

Le collecteur ecrit un evenement "presence" dans complet.db a chaque changement :

    {"t": "presence", "ts": debut de la periode, "en_ligne": true | false | null, "reseau": ...}

false : le bateau ne repond plus (ts est l'heure de son dernier signe de vie) ; null : le
serveur sol etait arrete, on ne sait pas. En 4G le lien est coupe expres entre deux sondages :
le bateau compte comme en ligne tant qu'il repond a chaque sondage.

Les memes fonctions servent pour signal_gps.py : type d'evenement t, etat dans champ."""
import json

from . import base

VIVANT = "collecteur_vivant_ms"   # reglage : derniere fois ou le collecteur tournait
TROU_MS = 120_000                 # serveur arrete moins longtemps (mise a jour) : pas montre


def dernier(conn, t: str = "presence") -> dict | None:
    """Le dernier changement enregistre, ou None."""
    r = conn.execute("SELECT ts, json FROM evenements WHERE t = ? "
                     "ORDER BY ts DESC, rowid DESC LIMIT 1", (t,)).fetchone()
    return None if r is None else {**json.loads(r["json"]), "t": t, "ts": r["ts"]}


def trou(conn, maintenant: int, t: str = "presence", champ: str = "en_ligne") -> dict | None:
    """Evenement a ecrire au demarrage du collecteur : etat inconnu depuis son arret."""
    avant = dernier(conn, t)
    if avant is None or avant.get(champ) is None:
        return None
    vivant = int(base.reglage(conn, VIVANT, "0"))
    return {"t": t, "ts": min(maintenant, max(vivant, avant["ts"])), champ: None}


def periodes(conn, debut_ms: int, fin_ms: int, t: str = "presence",
             champ: str = "en_ligne") -> list[dict]:
    """Periodes de [debut_ms, fin_ms], dans l'ordre : {"debut_ms", "fin_ms", champ, "reseau"}. La premiere commence a debut_ms si l'etat d'avant est connu."""
    lignes = conn.execute(
        "SELECT ts, json FROM evenements WHERE t = ? AND ts <= ? AND ts >= "
        "COALESCE((SELECT MAX(ts) FROM evenements WHERE t = ? AND ts <= ?), ?) "
        "ORDER BY ts, rowid", (t, fin_ms, t, debut_ms, debut_ms)).fetchall()
    suite: list[dict] = []
    for r in lignes:
        ev = json.loads(r["json"])
        etat = ev.get(champ)
        ts = max(r["ts"], debut_ms)
        if suite:
            suite[-1]["fin_ms"] = ts
            if suite[-1][champ] is None and ts - suite[-1]["debut_ms"] < TROU_MS:
                suite.pop()                              # arret bref du serveur : oublie
            elif suite[-1]["fin_ms"] <= suite[-1]["debut_ms"]:
                suite.pop()
        if suite and suite[-1][champ] == etat:
            continue
        suite.append({"debut_ms": ts, "fin_ms": fin_ms, champ: etat,
                      "reseau": ev.get("reseau")})
    for avant, apres in zip(suite, suite[1:]):
        avant["fin_ms"] = apres["debut_ms"]
    if suite:
        suite[-1]["fin_ms"] = fin_ms
    return suite
