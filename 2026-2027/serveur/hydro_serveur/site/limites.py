"""Limites par visiteur et au total, pour que la Pi et le debit montant du lieu tiennent.

L'adresse d'un visiteur vient de l'en-tete du relais (Tailscale ou Cloudflare) : le site
n'ecoute qu'en local, seul un relais peut l'ecrire. Elle reste en memoire, jamais sur disque.
Les seuils laissent passer un stand ou une ecole entiere derriere une seule adresse."""
import ipaddress
import math
import time
from collections.abc import Callable

from starlette.requests import Request

FLUX_VISITEUR = 40
FLUX_TOTAL = 300
REPONSES_VISITEUR = 100                        # en cours d'envoi en meme temps, flux compris
RAFALE_VISITEUR, DEBIT_VISITEUR = 120, 10.0     # requetes d'un coup, puis par seconde
RAFALE_TOTAL, DEBIT_TOTAL = 600, 100.0
VISITEURS_MAX = 5000


class _Seau:
    """Seau a jetons : `rafale` requetes d'un coup, puis `debit` par seconde."""

    def __init__(self, rafale: int, debit: float, maintenant: float) -> None:
        self.rafale, self.debit = rafale, debit
        self.jetons, self.vu = float(rafale), maintenant

    def remplir(self, maintenant: float) -> None:
        self.jetons = min(self.rafale, self.jetons + (maintenant - self.vu) * self.debit)
        self.vu = maintenant


class Limites:
    def __init__(self, entete: str, *, flux_visiteur: int = FLUX_VISITEUR,
                 flux_total: int = FLUX_TOTAL, reponses: int = REPONSES_VISITEUR,
                 rafale: int = RAFALE_VISITEUR, debit: float = DEBIT_VISITEUR,
                 horloge: Callable[[], float] = time.monotonic) -> None:
        self._entete = entete
        self._flux_visiteur, self._flux_total = flux_visiteur, flux_total
        self._reponses_max = reponses
        self._rafale, self._debit = rafale, debit
        self._horloge = horloge
        self._seaux: dict[str, _Seau] = {}
        self._total = _Seau(RAFALE_TOTAL, DEBIT_TOTAL, horloge())
        self._flux: dict[str, int] = {}
        self._reponses: dict[str, int] = {}

    @property
    def visiteurs(self) -> int:
        return len(self._seaux)

    def visiteur(self, request: Request) -> str:
        """Adresse du visiteur ; IPv6 : son reseau /56, la part d'un abonne. La derniere
        adresse de l'en-tete est celle que le relais a vue ; celles d'avant peuvent
        etre ecrites par le visiteur lui-meme."""
        brut = ",".join(request.headers.getlist(self._entete)).rpartition(",")[2].strip()
        try:
            ip = ipaddress.ip_address(brut)
        except ValueError:
            return "inconnu"
        if ip.version == 6:
            if ip.ipv4_mapped:
                return str(ip.ipv4_mapped)
            return str(ipaddress.ip_network((int(ip), 56), strict=False))
        return str(ip)

    def requete(self, visiteur: str, *, total: bool = True) -> int:
        """0 si la requete passe, sinon le nombre de secondes a attendre. total=False : ne
        compte que pour le visiteur (le direct a deja sa propre limite, FLUX_TOTAL)."""
        t = self._horloge()
        seau = self._seaux.get(visiteur)
        if seau is None:
            if len(self._seaux) >= VISITEURS_MAX:
                self._oublier(t)
            seau = self._seaux[visiteur] = _Seau(self._rafale, self._debit, t)
        seaux = (seau, self._total) if total else (seau,)
        for s in seaux:
            s.remplir(t)
            if s.jetons < 1:
                return max(1, math.ceil((1 - s.jetons) / s.debit))
        for s in seaux:
            s.jetons -= 1
        return 0

    def _oublier(self, t: float) -> None:
        """Oublie les visiteurs au seau plein (plus rien a limiter), et au besoin les plus
        anciens des autres."""
        for s in self._seaux.values():
            s.remplir(t)
        gardes = [(v, s) for v, s in self._seaux.items() if s.jetons < s.rafale]
        self._seaux = dict(gardes[-(VISITEURS_MAX // 2):])

    def ouvrir_flux(self, visiteur: str) -> bool:
        if (sum(self._flux.values()) >= self._flux_total
                or self._flux.get(visiteur, 0) >= self._flux_visiteur):
            return False
        self._flux[visiteur] = self._flux.get(visiteur, 0) + 1
        return True

    def fermer_flux(self, visiteur: str) -> None:
        _retirer(self._flux, visiteur)

    def entrer(self, visiteur: str) -> bool:
        """Compte une reponse en cours ; False si ce visiteur en a deja trop."""
        if self._reponses.get(visiteur, 0) >= self._reponses_max:
            return False
        self._reponses[visiteur] = self._reponses.get(visiteur, 0) + 1
        return True

    def sortir(self, visiteur: str) -> None:
        _retirer(self._reponses, visiteur)


def _retirer(comptes: dict[str, int], visiteur: str) -> None:
    reste = comptes.get(visiteur, 0) - 1
    if reste > 0:
        comptes[visiteur] = reste
    else:
        comptes.pop(visiteur, None)
