"""Lien avec le bateau : une seule connexion SSE (GET /flux), menageant le forfait 4G.

Wi-Fi ou filaire : on reste connecte. En 4G : seulement si le Direct public est actif ou si
un membre de l'equipe regarde en direct ; sinon une courte connexion toutes les 5 minutes
pour lire la photo. Les evenements n'ont pas d'heure : on les date a leur reception.
"""
import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass

import httpx

from . import evenements

SILENCE_S = 10.0          # sans aucune ligne pendant ce temps, la connexion est jugee morte
SONDAGE_S = 300.0         # en 4G sans spectateur : une connexion courte toutes les 5 minutes
DUREE_PHOTO_MS = 1000     # la photo (dernier evenement de chaque sorte) arrive d'un bloc
PAUSE_S = 1.0             # attente avant de se reconnecter apres une fin de connexion
DELAI_CONNEXION_S = 10.0

journal = logging.getLogger(__name__)


class AnalyseurSSE:
    """Reconstitue les blocs "data" d'un flux SSE, ligne par ligne."""

    def __init__(self) -> None:
        self._donnees: list[str] = []

    def ligne(self, ligne: str) -> str | None:
        """Rend le contenu "data" complet a la ligne vide, sinon None."""
        if ligne == "":
            donnees, self._donnees = self._donnees, []
            return "\n".join(donnees) if donnees else None
        if ligne.startswith("data:"):
            valeur = ligne[5:]
            self._donnees.append(valeur[1:] if valeur.startswith(" ") else valeur)
        return None   # retry:, event:, id:, commentaires (":") : ignores


class Photo:
    """Distingue la photo de l'etat courant (sans date fiable) des evenements en direct."""

    def __init__(self) -> None:
        self._t0: int | None = None
        self._vues: set[str] = set()
        self._finie = False

    def est_photo(self, ev: dict, maintenant_ms: int) -> bool:
        if self._finie:
            return False
        if self._t0 is None:
            self._t0 = maintenant_ms
        cle = f"bms{ev.get('id')}" if ev.get("t") == "bms" else str(ev.get("t"))
        if maintenant_ms - self._t0 > DUREE_PHOTO_MS or cle in self._vues:
            self._finie = True
            return False
        self._vues.add(cle)
        return True


def faut_il_rester(reseau: str | None, direct_public: bool, spectateurs: int) -> bool:
    return reseau in ("wifi", "filaire") or direct_public or spectateurs > 0


def delai_reconnexion(echecs: int) -> float:
    return 0 if echecs <= 0 else min(30, 2 ** (echecs - 1))


@dataclass
class EtatLien:
    connecte: bool = False
    reseau: str | None = None
    dernier_ms: int | None = None
    # le bateau repond ; reste vrai entre deux sondages en 4G (lien coupe expres).
    # None : pas encore essaye
    en_ligne: bool | None = None
    contact_ms: int | None = None      # derniere ligne recue, photo comprise


class Lien:
    def __init__(self, url: str, sur_evenement: Callable[[dict, bool], None],
                 sur_etat: Callable[[EtatLien], None], decision: Callable[[str | None], bool],
                 maintenant: Callable[[], int], silence_s: float = SILENCE_S,
                 sondage_s: float = SONDAGE_S, hote: str | None = None,
                 sur_presence: Callable[[EtatLien], None] | None = None) -> None:
        self._url = url
        self._entetes = {"Host": hote} if hote else None
        self._sur_evenement = sur_evenement
        self._sur_etat = sur_etat
        self._sur_presence = sur_presence
        self._decision = decision
        self._maintenant = maintenant
        self._silence_s = silence_s
        self._sondage_s = sondage_s
        self.etat = EtatLien()
        self.reveil = asyncio.Event()

    async def tourner(self) -> None:
        """Boucle sans fin ; s'arrete proprement quand on l'annule."""
        delais = httpx.Timeout(connect=DELAI_CONNEXION_S, read=self._silence_s,
                               write=10.0, pool=10.0)
        echecs = 0
        async with httpx.AsyncClient(timeout=delais, headers=self._entetes) as client:
            while True:
                sondage = False
                connecte = False
                try:
                    async with client.stream("GET", self._url) as reponse:
                        if reponse.status_code != 200:
                            raise httpx.HTTPStatusError(
                                f"statut {reponse.status_code}", request=reponse.request, response=reponse)
                        connecte = True
                        if echecs:
                            journal.info("lien bateau retabli apres %d echec(s)", echecs)
                        echecs = 0
                        self.etat.contact_ms = self._maintenant()
                        self._fixer_connecte(True)
                        sondage = await self._lire(reponse)
                except (httpx.HTTPError, OSError) as erreur:
                    # une ligne par serie d'echecs, pas une par essai (le bateau peut etre
                    # eteint des semaines)
                    if not connecte and echecs == 0:
                        journal.warning("lien bateau : connexion impossible (%r), nouveaux "
                                        "essais sans autre message", erreur)
                    elif connecte:
                        journal.info("lien bateau coupe : %r", erreur)
                    else:
                        journal.debug("lien bateau : %r", erreur)
                if connecte:
                    pause = self._sondage_s if sondage else PAUSE_S
                else:
                    echecs += 1
                    pause = delai_reconnexion(echecs)
                self._fixer_connecte(False)
                if not connecte:            # coupure breve deja reparee : le bateau reste en ligne
                    self._fixer_presence(False)
                await self._attendre(pause)

    async def _lire(self, reponse: httpx.Response) -> bool:
        """Lit le flux jusqu'a sa fin ; rend True si on le ferme pour passer en sondage."""
        analyseur = AnalyseurSSE()
        photo = Photo()
        photo_finie = False
        async for ligne in reponse.aiter_lines():
            self.etat.contact_ms = self._maintenant()
            donnees = analyseur.ligne(ligne)
            if donnees is None:
                continue
            ev = evenements.lire_ligne(donnees)
            if ev is None:
                continue
            ts = self._maintenant()
            ev["ts"] = ts
            p = photo.est_photo(ev, ts)
            photo_finie = photo_finie or not p
            if ev["t"] == "reseau":
                self.etat.reseau = ev.get("actif")
            if not p:
                self.etat.dernier_ms = ts
            if ev["t"] == "reseau" or not p:     # pas des la connexion : on note par quel reseau
                self._fixer_presence(True)
            try:
                self._sur_evenement(ev, p)
            except Exception:
                journal.exception("lien bateau : echec du traitement d'un evenement %r", ev.get("t"))
            if photo_finie and not self._decision(self.etat.reseau):
                return True
        return False

    def _fixer_connecte(self, connecte: bool) -> None:
        """Change l'etat de connexion et previent, seulement si la valeur change."""
        if self.etat.connecte == connecte:
            return
        self.etat.connecte = connecte
        try:
            self._sur_etat(self.etat)
        except Exception:
            journal.exception("lien bateau : echec de la notification d'etat")

    def _fixer_presence(self, en_ligne: bool) -> None:
        if self.etat.en_ligne == en_ligne:
            return
        self.etat.en_ligne = en_ligne
        if self._sur_presence is None:
            return
        try:
            self._sur_presence(self.etat)
        except Exception:
            journal.exception("lien bateau : echec de la notification de presence")

    async def _attendre(self, delai: float) -> None:
        """Attend delai secondes, ou moins si reveil est mis ; vide reveil ensuite."""
        try:
            await asyncio.wait_for(self.reveil.wait(), delai)
        except TimeoutError:
            pass
        self.reveil.clear()
