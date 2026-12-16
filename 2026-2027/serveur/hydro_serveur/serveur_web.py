"""Serveur uvicorn commun a la console et au site public."""
import uvicorn
from starlette.applications import Starlette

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


def creer_serveur_web(app: Starlette, adresse: str, port: int, **options) -> Serveur:
    # proxy_headers coupe : les en-tetes des relais sont lus tels quels par les applications
    serveur = Serveur(uvicorn.Config(app, host=adresse, port=port, proxy_headers=False,
                                     timeout_graceful_shutdown=ATTENTE_ARRET_S, **options))
    app.state.arreter_sur_panne = serveur.arreter_sur_panne
    return serveur
