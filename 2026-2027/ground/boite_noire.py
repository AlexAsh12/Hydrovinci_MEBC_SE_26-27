#!/usr/bin/env python3
"""Station au sol : recupere la boite noire de la Pi sur ce PC.

    py boite_noire.py              telecharge les nouveaux fichiers
    py boite_noire.py --vider      telecharge, verifie, puis efface de la Pi
                                   les fichiers termines bien recus
    py boite_noire.py --liste      montre ce qu'il y a sur la Pi et ici

Passe par SSH (Wi-Fi ou Tailscale) ; rien a installer sur la Pi, seulement
Python 3.8+ et OpenSSH sur le PC (fournis avec Windows 10/11).

Securite des donnees : un fichier n'est efface de la Pi que s'il est termine
(.jsonl.gz) et que sa copie ici a exactement la meme empreinte SHA-256. Le
fichier en cours d'ecriture n'est jamais efface.
"""
import argparse
import hashlib
import os
import re
import shlex
import subprocess
import sys
import tarfile

# ---------------------------------------------------------------------------
# Reglages : a adapter, ou a remplacer par les options en ligne de commande
# ---------------------------------------------------------------------------
PI_HOTE = "hydro@hydro-mebc"            # Tailscale ; sur le meme Wi-Fi : hydro@Hydro-MEBC.local
DOSSIER_PI = "/var/lib/boite-noire"     # dossier de la boite noire sur la Pi
DOSSIER_LOCAL = r"C:\Hydrovinci_donnees\boite-noire"  # ou ranger les fichiers sur ce PC
CLE_SSH = None                          # cle privee SSH (chemin), None = cle par defaut ou mot de passe
GARDER_SUR_PI = 0                       # avec --vider : nombre de fichiers termines laisses sur la Pi

NOM_VALIDE = re.compile(r"^boite_\d{6}_[0-9-]+\.jsonl(\.gz)?$")


class Erreur(Exception):
    pass


def ssh(args, commande, entree=None, flux=False):
    """Lance une commande sur la Pi. flux=True : renvoie le processus (stdout a lire)."""
    cmd = ["ssh", "-o", "ConnectTimeout=15"]
    if args.cle:
        cmd += ["-i", args.cle]
    cmd += [args.hote, commande]
    try:
        if flux:
            return subprocess.Popen(cmd, stdout=subprocess.PIPE)
        r = subprocess.run(cmd, input=entree, stdout=subprocess.PIPE, timeout=600)
    except FileNotFoundError:
        raise Erreur("commande ssh introuvable : installer le client OpenSSH de Windows")
    except subprocess.TimeoutExpired:
        raise Erreur("la Pi ne repond pas (delai depasse)")
    if r.returncode != 0:
        raise Erreur(f"SSH vers {args.hote} a echoue (code {r.returncode}) : Pi allumee ? Tailscale actif ?")
    return r.stdout.decode("utf-8", "replace")


def numero(nom):
    return int(nom[6:12])


def liste_pi(args):
    """{nom: (taille, sha256)} des fichiers de la boite noire sur la Pi."""
    d = shlex.quote(args.dossier_pi)
    commande = (
        f"cd {d} 2>/dev/null || exit 0; "
        "for f in boite_*.jsonl boite_*.jsonl.gz; do "
        '[ -f "$f" ] || continue; '
        'printf "%s\\t%s\\t%s\\n" "$f" "$(stat -c %s -- "$f")" "$(sha256sum < "$f" | cut -d" " -f1)"; '
        "done"
    )
    fichiers = {}
    for ligne in ssh(args, commande).splitlines():
        morceaux = ligne.split("\t")
        if len(morceaux) == 3 and NOM_VALIDE.match(morceaux[0]):
            fichiers[morceaux[0]] = (int(morceaux[1]), morceaux[2])
    return fichiers


def sha256(chemin):
    h = hashlib.sha256()
    with open(chemin, "rb") as f:
        for bloc in iter(lambda: f.read(1 << 20), b""):
            h.update(bloc)
    return h.hexdigest()


def deja_la(local, nom, taille, empreinte):
    chemin = os.path.join(local, nom)
    return os.path.isfile(chemin) and os.path.getsize(chemin) == taille and sha256(chemin) == empreinte


def telecharger(args, noms):
    """Recoit les fichiers en un seul flux tar (une seule connexion SSH)."""
    if not noms:
        return
    d = shlex.quote(args.dossier_pi)
    liste = " ".join(shlex.quote(n) for n in noms)
    # --ignore-failed-read : un .jsonl compresse entre la liste et l'envoi est saute
    p = ssh(args, f"cd {d} && tar --ignore-failed-read -cf - -- {liste} 2>/dev/null", flux=True)
    try:
        with tarfile.open(fileobj=p.stdout, mode="r|") as tar:
            for membre in tar:
                nom = membre.name
                if not membre.isfile() or not NOM_VALIDE.match(nom) or nom not in noms:
                    continue  # jamais de chemin venant de la Pi hors du dossier local
                source = tar.extractfile(membre)
                provisoire = os.path.join(args.local, nom + ".partiel")
                with open(provisoire, "wb") as f:
                    while True:
                        bloc = source.read(1 << 20)
                        if not bloc:
                            break
                        f.write(bloc)
                os.replace(provisoire, os.path.join(args.local, nom))
                print(f"  recu  {nom}  ({membre.size / 1e6:.2f} Mo)")
    except tarfile.ReadError:
        raise Erreur("transfert interrompu (connexion coupee ?) : relancer, rien n'a ete efface")
    finally:
        p.stdout.close()
        p.wait()


def nettoyer_doublons(local):
    """Un .jsonl recu en cours d'ecriture devient inutile quand son .jsonl.gz est la."""
    for nom in os.listdir(local):
        if nom.endswith(".jsonl") and NOM_VALIDE.match(nom) and os.path.isfile(os.path.join(local, nom + ".gz")):
            os.remove(os.path.join(local, nom))


def main():
    a = argparse.ArgumentParser(description="Recupere (et vide) la boite noire de la Pi.")
    a.add_argument("--hote", default=PI_HOTE, help=f"utilisateur@machine (defaut {PI_HOTE})")
    a.add_argument("--dossier-pi", default=DOSSIER_PI, help=f"dossier sur la Pi (defaut {DOSSIER_PI})")
    a.add_argument("--local", default=DOSSIER_LOCAL, help=f"dossier sur ce PC (defaut {DOSSIER_LOCAL})")
    a.add_argument("--cle", default=CLE_SSH, help="cle privee SSH")
    a.add_argument("--vider", action="store_true", help="effacer de la Pi les fichiers termines bien recus")
    a.add_argument("--garder", type=int, default=GARDER_SUR_PI,
                   help=f"avec --vider : fichiers termines laisses sur la Pi (defaut {GARDER_SUR_PI})")
    a.add_argument("--liste", action="store_true", help="afficher seulement ce qu'il y a de chaque cote")
    args = a.parse_args()
    if args.garder < 0:
        a.error("--garder doit etre positif")

    os.makedirs(args.local, exist_ok=True)
    print(f"Pi : {args.hote}:{args.dossier_pi}")
    print(f"PC : {os.path.abspath(args.local)}")

    pi = liste_pi(args)
    if not pi:
        print("Aucun fichier sur la Pi (boite noire vide, ou installateur pas encore relance).")
        return 0

    a_recevoir = [n for n, (t, h) in sorted(pi.items()) if not deja_la(args.local, n, t, h)]
    if args.liste:
        for n, (t, _) in sorted(pi.items()):
            etat = "a recevoir" if n in a_recevoir else "deja ici"
            sorte = "termine" if n.endswith(".gz") else "en cours"
            print(f"  {n}  {t / 1e6:8.2f} Mo  {sorte:8}  {etat}")
        return 0

    print(f"{len(pi)} fichier(s) sur la Pi, {len(a_recevoir)} a recevoir")
    telecharger(args, a_recevoir)
    nettoyer_doublons(args.local)

    # Verification : seuls les fichiers termines ont une empreinte stable
    termines = sorted((n for n in pi if n.endswith(".gz")), key=numero)
    verifies = [n for n in termines if deja_la(args.local, n, *pi[n])]
    rates = [n for n in termines if n not in verifies]
    for n in rates:
        print(f"  ATTENTION : {n} pas recu correctement (sera reessaye, pas efface)")
    print(f"{len(verifies)}/{len(termines)} fichier(s) termine(s) verifie(s) (SHA-256 identique)")

    if args.vider:
        garder = set(termines[-args.garder:]) if args.garder else set()
        a_effacer = [n for n in verifies if n not in garder and NOM_VALIDE.match(n) and n.endswith(".jsonl.gz")]
        if a_effacer:
            d = shlex.quote(args.dossier_pi)
            ssh(args, f"cd {d} && rm -f -- " + " ".join(shlex.quote(n) for n in a_effacer))
            print(f"{len(a_effacer)} fichier(s) efface(s) de la Pi"
                  + (f", {len(garder)} garde(s)" if garder else ""))
        else:
            print("Rien a effacer sur la Pi")
        en_cours = [n for n in pi if not n.endswith(".gz")]
        if en_cours:
            print(f"Garde(s) sur la Pi (en cours ou pas encore compresse) : {', '.join(sorted(en_cours))}")
    return 1 if rates else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Erreur as e:
        print(f"Erreur : {e}", file=sys.stderr)
        sys.exit(2)
    except KeyboardInterrupt:
        print("\nInterrompu : rien n'a ete efface", file=sys.stderr)
        sys.exit(130)
