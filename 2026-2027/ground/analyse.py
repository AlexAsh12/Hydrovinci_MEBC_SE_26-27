#!/usr/bin/env python3
"""Station au sol : analyse de la boite noire recuperee par boite_noire.py.

    py analyse.py --liste            sessions disponibles (une session = une mise sous tension de la Pi)
    py analyse.py                    resume + courbes de la derniere session
    py analyse.py --session 3        une autre session (numero de --liste)
    py analyse.py --de 10 --a 25     seulement de la minute 10 a la minute 25
    py analyse.py --csv              en plus : un CSV par mesure (Excel, separateur ;)

Les courbes (PNG) et les CSV vont dans DOSSIER_ANALYSES/session_NNNNNN/.
Besoin de pandas et matplotlib : py -m pip install pandas matplotlib
"""
import argparse
import glob
import gzip
import json
import math
import os
import re
import sys

import boite_noire

# ---------------------------------------------------------------------------
# Reglages : a adapter, ou a remplacer par les options en ligne de commande
# ---------------------------------------------------------------------------
DOSSIER_LOCAL = boite_noire.DOSSIER_LOCAL   # la meme que pour le telechargement
DOSSIER_ANALYSES = None                     # None : dossier "analyses" a cote de DOSSIER_LOCAL
FUSEAU = "Europe/Paris"

NOEUD = 1.943844  # m/s -> noeuds
NOM_FICHIER = re.compile(r"^boite_(\d{6})_[0-9-]+\.jsonl(\.gz)?$")

try:
    import pandas as pd
except ImportError:
    sys.exit("pandas manque : py -m pip install pandas matplotlib")


# ---------------------------------------------------------------------------
# Lecture
# ---------------------------------------------------------------------------

def fichiers_boite(dossier):
    """[(numero, chemin)] tries ; un .jsonl et son .jsonl.gz : le .gz gagne."""
    trouves = {}
    for chemin in glob.glob(os.path.join(dossier, "boite_*.jsonl*")):
        m = NOM_FICHIER.match(os.path.basename(chemin))
        if not m:
            continue
        n = int(m.group(1))
        if n not in trouves or chemin.endswith(".gz"):
            trouves[n] = chemin
    return sorted(trouves.items())


def lire(chemin):
    """Evenements d'un fichier ; une ligne abimee (coupure de courant) est sautee."""
    ouvrir = gzip.open if chemin.endswith(".gz") else open
    evenements = []
    try:
        with ouvrir(chemin, "rt", encoding="utf-8", errors="replace") as f:
            for ligne in f:
                try:
                    e = json.loads(ligne)
                except ValueError:
                    continue
                if isinstance(e, dict) and "up" in e and "t" in e:
                    evenements.append(e)
    except (OSError, EOFError):
        pass  # .gz tronque : on garde ce qui a pu etre lu
    return evenements


def sessions(dossier):
    """Regroupe les fichiers par mise sous tension de la Pi : "up" (ms depuis
    le demarrage) ne fait que croitre pendant une session."""
    resultat, courante, dernier_up = [], None, None
    for numero, chemin in fichiers_boite(dossier):
        ev = lire(chemin)
        if not ev:
            continue
        premier, fin = ev[0]["up"], ev[-1]["up"]
        if courante is None or premier < dernier_up:
            courante = {"fichiers": [], "evenements": []}
            resultat.append(courante)
        courante["fichiers"].append((numero, chemin))
        courante["evenements"].extend(ev)
        dernier_up = fin
    return resultat


# ---------------------------------------------------------------------------
# Tables (unites physiques)
# ---------------------------------------------------------------------------

def ajouter_temps(df, debut_up, decalage):
    # un evenement peut deja avoir un champ "heure" (SMS : heure d'affichage)
    df = df.rename(columns={"heure": "heure_evenement", "minutes": "minutes_evenement"})
    df.insert(0, "minutes", (df["up"] - debut_up) / 60000.0)
    if decalage is not None:
        heure = pd.to_datetime(df["up"] + decalage, unit="ms", utc=True).dt.tz_convert(FUSEAU)
        df.insert(0, "heure", heure.dt.tz_localize(None))
    return df


def decalage_horloge(evenements):
    """ts - up sur les evenements ou l'horloge etait synchronisee (Internet).
    None si elle ne l'a jamais ete : on n'aura que les minutes ecoulees."""
    synchro, ecarts = 0, []
    for e in sorted(evenements, key=lambda e: e["up"]):
        if e["t"] == "session":
            synchro = e.get("horloge_synchro", 0) == 1
        elif e["t"] == "horloge":
            synchro = e.get("synchro", 0) == 1
        elif synchro and "ts" in e:
            ecarts.append(e["ts"] - e["up"])
    if not ecarts:
        return None
    ecarts.sort()
    return ecarts[len(ecarts) // 2]


def tables(evenements):
    """{nom: DataFrame} : une table par sorte de mesure."""
    par_sorte = {}
    for e in evenements:
        par_sorte.setdefault(e["t"], []).append(e)
    debut_up = min(e["up"] for e in evenements)
    decalage = decalage_horloge(evenements)
    t = {}

    def df(sorte, colonnes):
        lignes = par_sorte.get(sorte)
        if not lignes:
            return None
        d = pd.DataFrame(lignes)
        sortie = pd.DataFrame({"up": d["up"]})
        for nom, calcul in colonnes.items():
            try:
                sortie[nom] = calcul(d)
            except KeyError:
                pass
        return ajouter_temps(sortie, debut_up, decalage)

    t["imu"] = df("imu", {
        "roulis_deg": lambda d: d["roulis"] / 100,
        "tangage_deg": lambda d: d["tangage"] / 100,
        "cap_deg": lambda d: d["cap"] / 100,
        "precision": lambda d: d["precision"],
        "incertitude_cap_deg": lambda d: d["incertitude"].where(d["incertitude"] >= 0) / 100,
    })
    t["mouvement"] = df("mouv", {
        "acc_avant_ms2": lambda d: d["acc_avant"] / 100,
        "acc_lateral_ms2": lambda d: d["acc_lateral"] / 100,
        "acc_vertical_ms2": lambda d: d["acc_vertical"] / 100,
        "vit_roulis_dps": lambda d: d["vit_roulis"] / 10,
        "vit_tangage_dps": lambda d: d["vit_tangage"] / 10,
        "giration_dps": lambda d: d["giration"] / 10,
    })
    t["vitesse"] = df("vitesse", {
        "source": lambda d: d["src"],
        "vitesse_noeuds": lambda d: d["ms"] * NOEUD,
        "vitesse_kmh": lambda d: d["ms"] * 3.6,
        "incertitude_noeuds": lambda d: d["sigma"] * NOEUD,
    })
    t["gps"] = df("gps", {
        "fix": lambda d: d["fix"],
        "lat": lambda d: d["lat"],
        "lon": lambda d: d["lon"],
        "vitesse_noeuds": lambda d: d["vit"] * NOEUD,
        "cap_deg": lambda d: d["cap"].where(d["cap"] >= 0),
        "altitude_m": lambda d: d["alt"],
        "heure_utc_gps": lambda d: d["heure"],
    })
    t["energie"] = df("power", {
        "tension_v": lambda d: d["mv"] / 1000,
        "courant_a": lambda d: d["ma"] / 1000,
        "puissance_w": lambda d: d["mw"] / 1000,
    })
    if par_sorte.get("bms"):
        lignes = []
        for e in par_sorte["bms"]:
            l = {"up": e["up"], "batterie": e.get("id"), "ok": e.get("ok"),
                 "tension_v": e.get("tension", 0) / 100, "courant_a": e.get("courant", 0) / 100,
                 "soc_pct": e.get("soc", 0) / 10, "restant_ah": e.get("restant", 0) / 100}
            cellules = e.get("cellules") or []
            if cellules:
                l["cellule_min_v"] = min(cellules) / 1000
                l["cellule_max_v"] = max(cellules) / 1000
            for i, mv in enumerate(cellules, 1):
                l[f"cellule_{i}_v"] = mv / 1000
            for i, dx in enumerate(e.get("temps") or [], 1):
                l[f"temperature_{i}_c"] = dx / 10
            lignes.append(l)
        t["batteries"] = ajouter_temps(pd.DataFrame(lignes), debut_up, decalage)
    if par_sorte.get("temp"):
        lignes = [{"up": e["up"], "sonde": s.get("nom") or s.get("rom"), "temperature_c": s.get("c", 0) / 100}
                  for e in par_sorte["temp"] for s in e.get("sondes") or []]
        if lignes:
            t["temperatures"] = ajouter_temps(pd.DataFrame(lignes), debut_up, decalage)
    for sorte, nom in (("etat", "liaison_esp"), ("sim", "module_4g"), ("alerte", "alertes"),
                       ("pilot", "boitier_pilote"), ("log", "journal_esp"), ("sms", "messages"),
                       ("journal", "journal_pi")):
        if par_sorte.get(sorte):
            d = pd.DataFrame(par_sorte[sorte]).drop(columns=["t", "ts"], errors="ignore")
            t[nom] = ajouter_temps(d, debut_up, decalage)
    return {k: v for k, v in t.items() if v is not None and len(v)}, decalage is not None


def couper(t, de, a):
    if de is None and a is None:
        return t
    sortie = {}
    for nom, d in t.items():
        garde = pd.Series(True, index=d.index)
        if de is not None:
            garde &= d["minutes"] >= de
        if a is not None:
            garde &= d["minutes"] <= a
        if garde.any():
            sortie[nom] = d[garde].reset_index(drop=True)
    return sortie


# ---------------------------------------------------------------------------
# Resume, CSV, courbes
# ---------------------------------------------------------------------------

def resume(t):
    lignes = []
    toutes = [d["minutes"] for d in t.values()]
    duree = max(s.max() for s in toutes) - min(s.min() for s in toutes)
    lignes.append(f"Duree : {duree:.1f} min")
    v = t.get("vitesse")
    if v is not None and "vitesse_noeuds" in v and v["vitesse_noeuds"].notna().any():
        lignes.append(f"Vitesse : max {v['vitesse_noeuds'].max():.1f} kn, moyenne {v['vitesse_noeuds'].mean():.1f} kn")
    e = t.get("energie")
    if e is not None and len(e) > 1:
        heures = (e["minutes"].diff().fillna(0) / 60).clip(upper=1 / 60)  # trou > 1 min : non compte
        lignes.append(f"Puissance : max {e['puissance_w'].max():.0f} W, moyenne {e['puissance_w'].mean():.0f} W, "
                      f"energie {(e['puissance_w'] * heures).sum():.1f} Wh")
    b = t.get("batteries")
    if b is not None:
        for nb, g in b.groupby("batterie"):
            lignes.append(f"Batterie {nb} : SOC {g['soc_pct'].iloc[0]:.1f} % -> {g['soc_pct'].iloc[-1]:.1f} %, "
                          f"tension min {g['tension_v'].min():.2f} V")
    i = t.get("imu")
    if i is not None:
        lignes.append(f"Assiette : roulis max {i['roulis_deg'].abs().max():.1f} deg, "
                      f"tangage max {i['tangage_deg'].abs().max():.1f} deg")
    te = t.get("temperatures")
    if te is not None:
        for sonde, g in te.groupby("sonde"):
            lignes.append(f"Temperature {sonde} : max {g['temperature_c'].max():.1f} degC")
    l = t.get("liaison_esp")
    if l is not None and "crc" in l:
        lignes.append(f"Liaison ESP : {int(l['trames'].max())} trames, {int(l['crc'].max())} erreurs CRC")
    return lignes


def ecrire_csv(t, dossier):
    for nom, d in t.items():
        # Excel en francais : ";" entre colonnes, "," decimale, BOM pour les accents
        d.to_csv(os.path.join(dossier, nom + ".csv"), sep=";", decimal=",", index=False, encoding="utf-8-sig")


def tracer(t, dossier, titre, avec_heure, fenetre):
    import matplotlib
    if not fenetre:
        matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    x = "heure" if avec_heure else "minutes"
    panneaux = []

    def ajouter(titre_p, unite, courbes):
        courbes = [(d, col, nom) for d, col, nom in courbes if d is not None and col in d and d[col].notna().any()]
        if courbes:
            panneaux.append((titre_p, unite, courbes))

    v, g = t.get("vitesse"), t.get("gps")
    ajouter("Vitesse", "noeuds", [(g, "vitesse_noeuds", "GPS"),
                                  (v, "vitesse_noeuds", "estimee (Kalman)")])
    e = t.get("energie")
    ajouter("Puissance", "W", [(e, "puissance_w", "puissance")])
    b = t.get("batteries")
    if b is not None:
        ajouter("Batteries", "SOC %", [(gr, "soc_pct", f"batterie {n}") for n, gr in b.groupby("batterie")])
        ajouter("Cellules", "V", [(gr, c, f"bat. {n} {c[8:11]}") for n, gr in b.groupby("batterie")
                                  for c in ("cellule_min_v", "cellule_max_v")])
    i = t.get("imu")
    ajouter("Assiette", "deg", [(i, "roulis_deg", "roulis"), (i, "tangage_deg", "tangage")])
    m = t.get("mouvement")
    ajouter("Accelerations", "m/s2", [(m, "acc_avant_ms2", "avant"), (m, "acc_lateral_ms2", "laterale"),
                                      (m, "acc_vertical_ms2", "verticale")])
    te = t.get("temperatures")
    courbes_t = [(gr, "temperature_c", str(s)) for s, gr in te.groupby("sonde")] if te is not None else []
    if b is not None:
        courbes_t += [(gr, c, f"bat. {n} {c[:-2]}") for n, gr in b.groupby("batterie")
                      for c in gr.columns if c.startswith("temperature_")]
    ajouter("Temperatures", "degC", courbes_t)

    fichiers = []
    if panneaux:
        fig, axes = plt.subplots(len(panneaux), 1, sharex=True, figsize=(13, 2.4 * len(panneaux) + 1),
                                 squeeze=False)
        for ax, (titre_p, unite, courbes) in zip(axes[:, 0], panneaux):
            for d, col, nom in courbes:
                ax.plot(d[x], d[col], label=nom, linewidth=1)
            ax.set_ylabel(unite)
            ax.set_title(titre_p, loc="left", fontsize=10)
            ax.grid(alpha=0.3)
            if len(courbes) > 1:
                ax.legend(loc="upper right", fontsize=8)
        axes[-1, 0].set_xlabel("heure" if avec_heure else "minutes depuis le demarrage")
        if avec_heure:
            import matplotlib.dates as mdates
            axes[-1, 0].xaxis.set_major_formatter(mdates.DateFormatter("%H:%M"))
        fig.suptitle(titre)
        fig.tight_layout()
        chemin = os.path.join(dossier, "courbes.png")
        fig.savefig(chemin, dpi=110)
        fichiers.append(chemin)

    if g is not None and "lat" in g and g["lat"].notna().any():
        p = g[g["fix"] == 1]
        if len(p):
            fig2, ax = plt.subplots(figsize=(8, 8))
            nuage = ax.scatter(p["lon"], p["lat"], c=p["vitesse_noeuds"], s=4, cmap="viridis")
            fig2.colorbar(nuage, ax=ax, label="vitesse (noeuds)")
            ax.set_aspect(1 / max(0.1, abs(math.cos(math.radians(p["lat"].mean())))))  # metres egaux en x et y
            ax.ticklabel_format(useOffset=False, style="plain")
            ax.set_xlabel("longitude")
            ax.set_ylabel("latitude")
            ax.set_title(titre + " - trajet")
            ax.grid(alpha=0.3)
            chemin = os.path.join(dossier, "trajet.png")
            fig2.savefig(chemin, dpi=110)
            fichiers.append(chemin)
    if fenetre and fichiers:
        plt.show()
    plt.close("all")
    return fichiers


# ---------------------------------------------------------------------------

def main():
    a = argparse.ArgumentParser(description="Resume, courbes et CSV de la boite noire.")
    a.add_argument("--local", default=DOSSIER_LOCAL, help=f"fichiers de la boite noire (defaut {DOSSIER_LOCAL})")
    a.add_argument("--sortie", default=DOSSIER_ANALYSES, help="dossier des resultats (defaut : analyses/ a cote)")
    a.add_argument("--liste", action="store_true", help="lister les sessions")
    a.add_argument("--session", type=int, help="numero de session (defaut : la derniere)")
    a.add_argument("--de", type=float, help="debut, en minutes depuis le demarrage")
    a.add_argument("--a", type=float, help="fin, en minutes depuis le demarrage")
    a.add_argument("--csv", action="store_true", help="ecrire un CSV par mesure")
    a.add_argument("--sans-fenetre", action="store_true", help="ne pas ouvrir les courbes (PNG seulement)")
    args = a.parse_args()
    sortie_base = args.sortie or os.path.join(os.path.dirname(os.path.abspath(args.local)), "analyses")

    liste = sessions(args.local)
    if not liste:
        print(f"Aucun fichier de boite noire dans {args.local} : lancer d'abord boite_noire.py")
        return 1
    if args.liste or args.session is not None and not 1 <= args.session <= len(liste):
        for k, s in enumerate(liste, 1):
            ev = s["evenements"]
            duree = (ev[-1]["up"] - ev[0]["up"]) / 60000
            nums = [n for n, _ in s["fichiers"]]
            print(f"  session {k} : fichiers {nums[0]:06d} a {nums[-1]:06d}, {duree:.0f} min, {len(ev)} evenements")
        return 0 if args.liste else 2

    k = args.session or len(liste)
    s = liste[k - 1]
    premier = s["fichiers"][0][0]
    t, avec_heure = tables(s["evenements"])
    t = couper(t, args.de, args.a)
    if not t:
        print("Aucune mesure dans cet intervalle")
        return 1
    titre = f"Session {k} (fichier {premier:06d})"
    if args.de is not None or args.a is not None:
        titre += f", minutes {args.de if args.de is not None else 0:g} a {args.a if args.a is not None else 'fin'}"
    dossier = os.path.join(sortie_base, f"session_{premier:06d}")
    os.makedirs(dossier, exist_ok=True)

    print(titre)
    if not avec_heure:
        print("  (horloge de la Pi jamais synchronisee : temps en minutes depuis le demarrage)")
    for ligne in resume(t):
        print("  " + ligne)
    if args.csv:
        ecrire_csv(t, dossier)
        print(f"CSV : {dossier} ({', '.join(sorted(t))})")
    for chemin in tracer(t, dossier, titre, avec_heure, not args.sans_fenetre):
        print(f"Courbes : {chemin}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
