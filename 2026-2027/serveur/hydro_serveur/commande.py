"""Envoie une commande au collecteur et affiche sa reponse.

    python -m hydro_serveur.commande [--config /etc/hydro-serveur/serveur.conf] '{"cmd":"etat"}'

Code de sortie : 0 si la reponse est "ok", 1 sinon, 2 si le collecteur est injoignable.
"""
import argparse
import asyncio
import json
import sys
from pathlib import Path

from .collecteur import CONFIG_DEFAUT
from .config import ErreurConfig, charger
from .local import connecter

TAILLE_LECTURE = 65536


async def envoyer(adresse: str, requete: dict) -> dict:
    """Envoie une requete sur le socket de commandes et rend la reponse."""
    reader, writer = await connecter(adresse)
    try:
        writer.write((json.dumps(requete, ensure_ascii=False) + "\n").encode("utf-8"))
        await writer.drain()
        # lecture par morceaux : une reponse (liste de fichiers, de sorties) peut depasser
        # la limite d'une ligne du lecteur ; elle finit par l'unique fin de ligne envoyee
        morceaux = []
        while not morceaux or not morceaux[-1].endswith(b"\n"):
            morceau = await reader.read(TAILLE_LECTURE)
            if not morceau:
                raise ConnectionError("le collecteur a ferme la connexion sans repondre")
            morceaux.append(morceau)
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except OSError:
            pass
    return json.loads(b"".join(morceaux))


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Envoie une commande au collecteur")
    p.add_argument("--config", type=Path, default=CONFIG_DEFAUT)
    p.add_argument("requete", help='commande JSON, par exemple \'{"cmd":"etat"}\'')
    args = p.parse_args(argv)
    try:
        requete = json.loads(args.requete)
    except ValueError:
        p.error("la commande n'est pas du JSON valide")
    if not isinstance(requete, dict):
        p.error('la commande doit etre un objet JSON, par exemple {"cmd":"etat"}')
    try:
        config = charger(args.config)
    except ErreurConfig as e:
        print(e, file=sys.stderr)
        return 2
    try:
        reponse = asyncio.run(envoyer(config.adresse_commandes, requete))
    except (OSError, ValueError) as e:
        print(f"collecteur injoignable ({config.adresse_commandes}) : {e}", file=sys.stderr)
        return 2
    print(json.dumps(reponse, ensure_ascii=False, indent=2))
    return 0 if isinstance(reponse, dict) and reponse.get("ok") is True else 1


if __name__ == "__main__":
    sys.exit(main())
