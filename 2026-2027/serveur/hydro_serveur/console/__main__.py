"""python -m hydro_serveur.console --config C : lance la console."""
import argparse
import sys
from pathlib import Path

import uvicorn

from starlette.applications import Starlette

from ..config import ConfigConsole, ErreurConfig, charger_console
from .app import creer_app

ATTENTE_ARRET_S = 3  # connexions encore ouvertes a l'arret : coupees apres ce delai


class Serveur(uvicorn.Server):
    """Serveur uvicorn qui termine les flux du direct des qu'on lui demande de s'arreter
    (sinon uvicorn attend la fin de ces flux, qui n'en ont pas)."""

    def handle_exit(self, sig, frame) -> None:
        direct = getattr(self.config.app.state, "direct", None)
        if direct is not None:
            direct.arreter()
        super().handle_exit(sig, frame)


def creer_serveur(app: Starlette, cfgc: ConfigConsole) -> Serveur:
    # proxy_headers coupe : l'en-tete Tailscale-User-Login est lu tel quel
    return Serveur(uvicorn.Config(
        app, host=cfgc.adresse, port=cfgc.port, proxy_headers=False,
        timeout_graceful_shutdown=ATTENTE_ARRET_S))


def main(argv: list[str] | None = None) -> int:
    parseur = argparse.ArgumentParser(prog="hydro_serveur.console")
    parseur.add_argument("--config", required=True, type=Path)
    args = parseur.parse_args(argv)
    try:
        cfg, cfgc = charger_console(args.config)
    except ErreurConfig as e:
        print(f"erreur : {e}", file=sys.stderr)
        return 2
    creer_serveur(creer_app(cfg, cfgc), cfgc).run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
