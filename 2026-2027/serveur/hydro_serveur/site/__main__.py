"""python -m hydro_serveur.site --config C : lance le site public."""
import argparse
import sys
from pathlib import Path

from starlette.applications import Starlette

from ..config import ConfigSite, ErreurConfig, charger_site
from ..serveur_web import Serveur, creer_serveur_web
from .app import creer_app

CONNEXIONS_MAX = 500      # au-dela : 503 tout de suite, la Pi reste joignable pour l'equipe


def creer_serveur(app: Starlette, cfgs: ConfigSite) -> Serveur:
    # pas de journal des requetes : ni adresse de visiteur sur disque, ni usure de la carte SD
    return creer_serveur_web(app, cfgs.adresse, cfgs.port, access_log=False,
                             limit_concurrency=CONNEXIONS_MAX, server_header=False)


def main(argv: list[str] | None = None) -> int:
    parseur = argparse.ArgumentParser(prog="hydro_serveur.site")
    parseur.add_argument("--config", required=True, type=Path)
    args = parseur.parse_args(argv)
    try:
        cfg, cfgs = charger_site(args.config)
    except ErreurConfig as e:
        print(f"erreur : {e}", file=sys.stderr)
        return 2
    serveur = creer_serveur(creer_app(cfg, cfgs), cfgs)
    serveur.run()
    return 1 if serveur.echec else 0


if __name__ == "__main__":
    sys.exit(main())
