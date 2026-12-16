"""python -m hydro_serveur.console --config C : lance la console."""
import argparse
import sys
from pathlib import Path

from starlette.applications import Starlette

from ..config import ConfigConsole, ErreurConfig, charger_console
from ..serveur_web import Serveur, creer_serveur_web
from .app import creer_app


def creer_serveur(app: Starlette, cfgc: ConfigConsole) -> Serveur:
    return creer_serveur_web(app, cfgc.adresse, cfgc.port)


def main(argv: list[str] | None = None) -> int:
    parseur = argparse.ArgumentParser(prog="hydro_serveur.console")
    parseur.add_argument("--config", required=True, type=Path)
    args = parseur.parse_args(argv)
    try:
        cfg, cfgc = charger_console(args.config)
    except ErreurConfig as e:
        print(f"erreur : {e}", file=sys.stderr)
        return 2
    serveur = creer_serveur(creer_app(cfg, cfgc), cfgc)
    serveur.run()
    return 1 if serveur.echec else 0


if __name__ == "__main__":
    sys.exit(main())
