"""python -m hydro_serveur.console.invitation --config C --nom N : cree une invitation.

Premiere passkey et secours (telephone perdu), lance en SSH sur la Pi. Une
invitation pour un nom deja connu ajoute une passkey a ce membre et le reactive.
A lancer en tant que hydro-console, jamais en root (cf. _forme).
"""
import argparse
import os
import shlex
import sys
from pathlib import Path

from ..collecteur import maintenant_ms
from ..config import ErreurConfig, charger_console
from . import base_console
from .acces import DUREE_INVITATION_MS, creer_invitation, nom_valide


def _forme(config: Path, nom: str) -> str:
    """La commande a lancer, comme l'affiche installer.sh."""
    return ("sudo -u hydro-console env PYTHONPATH=/opt/hydro-serveur "
            "/opt/hydro-serveur/venv/bin/python -m hydro_serveur.console.invitation "
            f"--config {shlex.quote(str(config))} --nom {shlex.quote(nom)}")


def _root() -> bool:
    """Vrai en root ; geteuid n'existe pas sous Windows (jamais root la)."""
    geteuid = getattr(os, "geteuid", None)
    return geteuid is not None and geteuid() == 0


def main(argv: list[str] | None = None) -> int:
    parseur = argparse.ArgumentParser(prog="hydro_serveur.console.invitation")
    parseur.add_argument("--config", required=True, type=Path)
    parseur.add_argument("--nom", required=True)
    args = parseur.parse_args(argv)
    if _root():
        # console.db-wal et -shm crees par root : la console ne pourrait plus y ecrire
        print("erreur : a ne pas lancer en root (console.db deviendrait inutilisable par la "
              "console). Lancer plutot :\n    " + _forme(args.config, args.nom), file=sys.stderr)
        return 2
    try:
        _, cfgc = charger_console(args.config)
        nom = nom_valide(args.nom)
    except (ErreurConfig, ValueError) as e:
        print(f"erreur : {e}", file=sys.stderr)
        return 2
    conn = base_console.ouvrir(cfgc.dossier_console / "console.db")
    try:
        code = creer_invitation(conn, nom, maintenant_ms())
        base_console.journaliser(conn, None, None, "invitation", {"nom": nom, "par": "ssh"})
    finally:
        conn.close()
    heures = DUREE_INVITATION_MS // 3600_000
    print(f"Invitation pour {nom} (usage unique, valable {heures} h) :\n\n"
          f"    {code}\n\n"
          f"A saisir sur la console : {cfgc.origine}\n"
          "Il ne sera plus affiche.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
