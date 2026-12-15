"""python -m hydro_serveur.console --config C : lance la console."""
import argparse
import sys
from pathlib import Path

import uvicorn

from ..config import ErreurConfig, charger_console
from .app import creer_app


def main(argv: list[str] | None = None) -> int:
    parseur = argparse.ArgumentParser(prog="hydro_serveur.console")
    parseur.add_argument("--config", required=True, type=Path)
    args = parseur.parse_args(argv)
    try:
        cfg, cfgc = charger_console(args.config)
    except ErreurConfig as e:
        print(f"erreur : {e}", file=sys.stderr)
        return 2
    # proxy_headers coupe : l'en-tete Tailscale-User-Login est lu tel quel
    uvicorn.run(creer_app(cfg, cfgc), host=cfgc.adresse, port=cfgc.port, proxy_headers=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
