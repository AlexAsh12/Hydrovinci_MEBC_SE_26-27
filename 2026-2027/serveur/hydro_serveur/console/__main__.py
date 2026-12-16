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

    echec = False                       # arrete par une panne : code de sortie 1

    def _finir_flux(self) -> None:
        direct = getattr(self.config.app.state, "direct", None)
        if direct is not None:
            direct.arreter()

    def handle_exit(self, sig, frame) -> None:
        self._finir_flux()
        super().handle_exit(sig, frame)

    def arreter_sur_panne(self) -> None:
        """Arret demande par l'application (tache du direct morte)."""
        self.echec = True
        self._finir_flux()
        self.should_exit = True


def creer_serveur(app: Starlette, cfgc: ConfigConsole) -> Serveur:
    # proxy_headers coupe : l'en-tete Tailscale-User-Login est lu tel quel
    serveur = Serveur(uvicorn.Config(
        app, host=cfgc.adresse, port=cfgc.port, proxy_headers=False,
        timeout_graceful_shutdown=ATTENTE_ARRET_S))
    app.state.arreter_sur_panne = serveur.arreter_sur_panne
    return serveur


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
