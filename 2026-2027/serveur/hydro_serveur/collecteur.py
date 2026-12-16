"""Collecteur du serveur sol : seul programme qui lit le bateau et ecrit dans les bases.

Il lit le direct du bateau, l'ecrit dans complet.db (et dans public.db quand le Direct public
est allume), le rediffuse sur deux sockets locaux (flux complet, flux public filtre), importe
la boite noire deposee dans le dossier d'import et repond aux commandes de la console.

    python -m hydro_serveur.collecteur [--config /etc/hydro-serveur/serveur.conf]
"""
import argparse
import asyncio
import logging
import signal
import sys
import time
from collections.abc import Awaitable, Callable
from pathlib import Path

from . import balises, base, importation, presence, public, signal_gps, sorties
from .config import Config, ErreurConfig, charger
from .flux import SILENCE_S, SONDAGE_S, EtatLien, Lien, faut_il_rester
from .local import Canal, Commandes, adresse_reelle, ouvrir_serveur

SPECTATEUR_MS = 30_000
PERIODE_ECRITURE_S = 2.0
PERIODE_IMPORT_S = 10.0
PERIODE_SORTIES_S = 60.0
FENETRE_SORTIES_MS = 3_600_000   # les sorties de la derniere heure sont recalculees en continu
PAUSE_RELANCE_S = 5.0            # avant de relancer le lien arrete sur une erreur imprevue
CONFIG_DEFAUT = Path("/etc/hydro-serveur/serveur.conf")

journal = logging.getLogger(__name__)


def maintenant_ms() -> int:
    """Heure courante en ms UTC."""
    return time.time_ns() // 1_000_000


def _entier(req: dict, cle: str, *, requis: bool = True) -> int | None:
    valeur = req.get(cle)
    if valeur is None and not requis:
        return None
    if not isinstance(valeur, int) or isinstance(valeur, bool):
        raise TypeError(f"{cle} : entier attendu")
    return valeur


def _booleen(req: dict, cle: str) -> bool:
    valeur = req.get(cle)
    if not isinstance(valeur, bool):
        raise TypeError(f"{cle} : booleen attendu")
    return valeur


def _texte(req: dict, cle: str, *, requis: bool = True) -> str | None:
    valeur = req.get(cle)
    if valeur is None and not requis:
        return None
    if not isinstance(valeur, str) or not valeur.strip():
        raise ValueError(f"{cle} : texte non vide attendu")
    return valeur.strip()


def _ecrire_chacun(conn, elements: list, ecrire: Callable, quoi: str) -> None:
    """Ecrit les elements dans une seule transaction ; un element refuse est journalise et
    abandonne sans faire perdre les autres."""
    refuses = 0
    with conn:
        for element in elements:
            try:
                ecrire(element)
            except Exception:  # noqa: BLE001 - un evenement abime ne doit rien bloquer
                refuses += 1
                if refuses == 1:
                    journal.exception("%s : evenement refuse", quoi)
    if refuses > 1:
        journal.warning("%s : %d evenements refuses", quoi, refuses)


class Collecteur:
    def __init__(self, config: Config, maintenant: Callable[[], int] = maintenant_ms,
                 silence_s: float = SILENCE_S, sondage_s: float = SONDAGE_S) -> None:
        self._config = config
        self._maintenant = maintenant
        self.adresses: dict[str, str] = {}
        self._connc = None
        self._connp = None
        self._direct_public = False
        self._suivi_permanent = False
        self._depuis: int | None = None             # debut du Direct public en cours
        self._filtre = self._nouveau_filtre()
        self._tampon: list[tuple[dict, str]] = []   # (evenement, source) a ecrire dans complet.db
        self._tampon_public: list[dict] = []        # evenements publics a ecrire dans public.db
        self._spectateurs: dict[str, int] = {}      # id -> heure du dernier signe
        self._tailles: dict[str, int] = {}          # fichier du dossier d'import -> taille vue
        self._signal_gps = signal_gps.Suivi()
        self._canal_complet = Canal()
        self._canal_public = Canal()
        self._commandes = Commandes({
            "etat": self._cmd_etat,
            "direct_public": self._cmd_direct_public,
            "suivi_permanent": self._cmd_suivi_permanent,
            "spectateur": self._cmd_spectateur,
            "importer": self._cmd_importer,
            "fichiers": self._cmd_fichiers,
            "dater": self._cmd_dater,
            "sorties": self._cmd_sorties,
            "sortie_publier": self._cmd_sortie_publier,
            "sortie_modifier": self._cmd_sortie_modifier,
            "balises": self._cmd_balises,
            "balises_ajouter": self._cmd_balises_ajouter,
            "balise_modifier": self._cmd_balise_modifier,
            "balise_supprimer": self._cmd_balise_supprimer,
            "balises_vider": self._cmd_balises_vider,
            "balises_publiques": self._cmd_balises_publiques,
        })
        self._lien = Lien(config.url_flux, self._sur_evenement, self._sur_etat, self._decision,
                          maintenant, silence_s, sondage_s, hote=config.hote_bateau,
                          sur_presence=self._sur_presence)
        self._serveurs: list[asyncio.Server] = []
        self._taches: list[asyncio.Task] = []

    # --- demarrage et arret ---

    async def demarrer(self) -> None:
        c = self._config
        self._connc = base.ouvrir(c.base_complete)
        self._connp = public.ouvrir_public(c.base_publique)
        balises.recopier(self._connc, self._connp)
        self._direct_public = base.reglage(self._connc, "direct_public", "0") == "1"
        self._suivi_permanent = base.reglage(self._connc, "suivi_permanent", "0") == "1"
        if self._direct_public:
            self._depuis = int(base.reglage(self._connc, "direct_public_depuis"))
        # l'arret du serveur est note, sinon le bateau paraitrait en ligne pendant ce temps
        for sorte in ((), (signal_gps.TYPE, signal_gps.CHAMP)):
            if trou := presence.trou(self._connc, self._maintenant(), *sorte):
                self._tampon.append((trou, "serveur"))
        c.dossier_import.mkdir(parents=True, exist_ok=True)
        for nom, adresse, groupe, sur_client in (
                ("complet", c.adresse_complet, c.groupe_complet, self._canal_complet.servir),
                ("public", c.adresse_public, c.groupe_public, self._canal_public.servir),
                ("commandes", c.adresse_commandes, c.groupe_commandes, self._commandes.servir)):
            serveur = await ouvrir_serveur(adresse, sur_client, groupe)
            self._serveurs.append(serveur)
            self.adresses[nom] = adresse_reelle(serveur, adresse)
        if self._direct_public:
            # redemarrage pendant un Direct public : les clients le savent des leur connexion
            self._annoncer_direct(self._maintenant(), enregistrer=False)
        self._taches = [
            asyncio.create_task(self._surveiller_lien()),
            asyncio.create_task(self._periodique("ecriture", PERIODE_ECRITURE_S, self.vider)),
            asyncio.create_task(self._periodique(
                "import", PERIODE_IMPORT_S, lambda: self.importer_dossier(attendre_stable=True))),
            asyncio.create_task(self._periodique("sorties", PERIODE_SORTIES_S, self._entretenir)),
        ]
        journal.info("collecteur demarre (Direct public %s) : %s",
                     "allume" if self._direct_public else "eteint", self.adresses)

    async def arreter(self) -> None:
        """Arrete tout et ecrit ce qui reste ; peut etre rappelee."""
        for tache in self._taches:
            tache.cancel()
        for resultat in await asyncio.gather(*self._taches, return_exceptions=True):
            if isinstance(resultat, Exception):   # CancelledError n'en est pas une
                journal.error("tache arretee sur une erreur", exc_info=resultat)
        self._taches = []
        for serveur in self._serveurs:
            serveur.close()
            serveur.abort_clients()
        for serveur in self._serveurs:
            await serveur.wait_closed()
        self._serveurs = []
        try:
            if self._connc is not None and self._connp is not None:
                await self.vider()
                self._noter_vivant()
        finally:
            for conn in (self._connc, self._connp):
                if conn is not None:
                    conn.close()
            self._connc = self._connp = None

    async def _surveiller_lien(self) -> None:
        """Fait tourner le lien ; s'il s'arrete sur une erreur imprevue (une ligne du bateau que
        la lecture ne digere pas, par exemple), le journalise et le relance (R19)."""
        while True:
            try:
                await self._lien.tourner()
            except Exception:  # noqa: BLE001 - survivre a tout ce que dit le bateau
                journal.exception("lien bateau arrete sur une erreur, relance dans %s s",
                                  PAUSE_RELANCE_S)
            if self._lien.etat.connecte:
                self._lien.etat.connecte = False
                self._sur_etat(self._lien.etat)
            await asyncio.sleep(PAUSE_RELANCE_S)

    async def _periodique(self, nom: str, periode_s: float,
                          action: Callable[[], Awaitable]) -> None:
        while True:
            await asyncio.sleep(periode_s)
            try:
                await action()
            except Exception:  # noqa: BLE001 - la tache doit continuer
                journal.exception("tache periodique %s en erreur", nom)

    async def _entretenir(self) -> None:
        maintenant = self._maintenant()
        sorties.mettre_a_jour(self._connc, maintenant - FENETRE_SORTIES_MS, maintenant,
                              self._config.fuseau)
        self._spectateurs = {i: t for i, t in self._spectateurs.items()
                             if maintenant - t <= SPECTATEUR_MS}
        self._noter_vivant()

    def _noter_vivant(self) -> None:
        with self._connc:
            base.regler(self._connc, presence.VIVANT, str(self._maintenant()))

    # --- direct du bateau ---

    def _nouveau_filtre(self) -> public.FiltrePublic:
        return public.FiltrePublic(self._config.sondes_batteries, self._config.prefixe_batteries)

    def _spectateurs_actifs(self) -> int:
        maintenant = self._maintenant()
        return sum(1 for t in self._spectateurs.values() if maintenant - t <= SPECTATEUR_MS)

    def _decision(self, reseau: str | None) -> bool:
        return faut_il_rester(reseau, self._direct_public or self._suivi_permanent,
                              self._spectateurs_actifs())

    def _filtrer(self, ev: dict) -> list[dict]:
        try:
            return self._filtre.filtrer(ev)
        except Exception:  # noqa: BLE001 - un evenement abime ne doit rien bloquer
            journal.exception("filtre public : evenement %r ignore", ev.get("t"))
            return []

    def _diffuser(self, ev: dict, source: str | None) -> None:
        """Rediffuse un evenement ; source None (photo) : montre, jamais enregistre."""
        if source is not None:
            self._tampon.append((ev, source))
        self._canal_complet.publier(ev)
        if self._direct_public:
            for p in self._filtrer(ev):
                self._canal_public.publier(p)
                if source is not None:
                    self._tampon_public.append(p)

    def _sur_evenement(self, ev: dict, photo: bool) -> None:
        self._diffuser(ev, None if photo else "direct")
        if ev.get("t") == "sim" and (signal := self._signal_gps.voir(ev)):
            self._diffuser(signal, "serveur")

    def _sur_etat(self, etat: EtatLien) -> None:
        self._diffuser({"t": "liaison", "ts": self._maintenant(), "connecte": etat.connecte,
                        "reseau": etat.reseau, "dernier_ms": etat.dernier_ms}, "serveur")

    def _sur_presence(self, etat: EtatLien) -> None:
        """Le bateau repond de nouveau, ou ne repond plus : depuis son dernier signe de vie."""
        maintenant = self._maintenant()
        ts = maintenant if etat.en_ligne or etat.contact_ms is None else etat.contact_ms
        self._diffuser({"t": "presence", "ts": ts, "en_ligne": etat.en_ligne,
                        "reseau": etat.reseau}, "serveur")
        if not etat.en_ligne and (signal := self._signal_gps.couper(ts)):
            self._diffuser(signal, "serveur")
        journal.info("bateau %s", "en ligne" if etat.en_ligne else "hors ligne")

    def _annoncer_direct(self, ts: int, enregistrer: bool = True) -> None:
        """Etat du Direct public, sur les deux canaux meme quand il vient de s'eteindre."""
        ev = {"t": "direct", "ts": ts, "allume": self._direct_public}
        if self._direct_public:
            ev["depuis_ms"] = self._depuis
        if enregistrer:
            self._tampon.append((ev, "serveur"))
        self._canal_complet.publier(ev)
        for p in self._filtrer(ev):
            self._canal_public.publier(p)

    async def vider(self) -> None:
        """Ecrit le tampon dans complet.db, et le direct public dans public.db."""
        lot, self._tampon = self._tampon, []
        publics, self._tampon_public = self._tampon_public, []
        if lot:
            _ecrire_chacun(self._connc, lot,
                           lambda e: base.inserer(self._connc, [e[0]], e[1]), "complet.db")
        if publics:
            _ecrire_chacun(self._connp, publics,
                           lambda p: public.inserer_public(self._connp, [p]), "public.db")

    # --- boite noire ---

    def _etendues(self) -> dict[int, tuple[int, int]]:
        """Periode couverte par chaque fichier date de la boite noire."""
        return {f["id"]: (f["ts_debut"], f["ts_fin"]) for f in importation.fichiers(self._connc)
                if f["ts_debut"] is not None}

    def _reprendre(self, plages: list[tuple[int, int]], avant: dict[int, tuple[int, int]]) -> None:
        """Recalcule sorties et public.db sur les plages reecrites et sur celles que les
        fichiers ont quittees (fichier redate)."""
        apres = self._etendues()
        quittees = [p for i, p in avant.items() if apres.get(i) != p]
        for debut, fin in [*plages, *quittees]:
            sorties.mettre_a_jour(self._connc, debut, fin, self._config.fuseau)
            self._rafraichir(debut, fin)

    def _rafraichir(self, debut_ms: int, fin_ms: int) -> None:
        # le Direct public en cours garde ses donnees (R4)
        public.rafraichir(self._connc, self._connp, debut_ms, fin_ms,
                          self._config.sondes_batteries, self._config.prefixe_batteries,
                          self._depuis if self._direct_public else None)

    async def importer_dossier(self, attendre_stable: bool) -> list[dict]:
        """Importe les fichiers du dossier d'import ; avec attendre_stable, seulement ceux dont
        la taille n'a pas bouge depuis le passage precedent."""
        dossier = self._config.dossier_import
        tailles: dict[str, int] = {}
        resultats = []
        for chemin in sorted(dossier.iterdir()):
            # les fichiers caches sont des copies en cours (rsync, envoi de la console)
            if chemin.name.startswith(".") or not chemin.is_file():
                continue
            try:
                taille = chemin.stat().st_size
            except OSError:
                continue
            if attendre_stable and self._tailles.get(chemin.name) != taille:
                tailles[chemin.name] = taille
                continue
            await self.vider()   # le direct deja recu est en base avant que la boite le remplace
            resultats.append(self._importer_fichier(chemin))
        self._tailles = tailles
        return resultats

    def _annuler_transactions(self) -> None:
        for conn in (self._connc, self._connp):
            if conn.in_transaction:
                conn.rollback()

    def _importer_fichier(self, chemin: Path) -> dict:
        """Importe un fichier ; un echec de l'import le range dans refuses/ (R18) : il n'est
        pas repris sans fin et ne bloque pas les fichiers suivants. Une fois l'import valide
        (et le fichier archive), une erreur de la suite est journalisee sans le refuser."""
        try:
            avant = self._etendues()
            r = importation.importer(self._connc, chemin, self._config.dossier_archive,
                                     self._maintenant())
        except importation.ErreurImport as e:
            journal.warning("import de %s refuse : %s", chemin.name, e)
            return self._refuser(chemin, str(e))
        except Exception as e:  # noqa: BLE001 - une boite noire abimee ne doit rien bloquer
            journal.exception("import de %s : erreur imprevue, fichier refuse", chemin.name)
            self._annuler_transactions()
            return self._refuser(chemin, f"{type(e).__name__} : {e}")
        journal.info("import de %s : %s", chemin.name, r.statut)
        try:
            self._reprendre(r.plages, avant)
        except Exception:  # noqa: BLE001 - l'import est fait, il reste valide
            journal.exception("import de %s : sorties et public.db non recalculees", chemin.name)
            self._annuler_transactions()
        try:
            chemin.unlink()
        except OSError:
            journal.exception("import de %s : fichier laisse dans le dossier d'import", chemin.name)
        return {"nom": chemin.name, "statut": r.statut, "fichier_id": r.fichier_id}

    @staticmethod
    def _refuser(chemin: Path, erreur: str) -> dict:
        """Deplace un fichier refuse dans refuses/, sans jamais ecraser un refus precedent."""
        dossier = chemin.parent / "refuses"
        try:
            dossier.mkdir(exist_ok=True)
            cible, n = dossier / chemin.name, 0
            while cible.exists():
                n += 1
                cible = dossier / f"{chemin.name}.{n}"
            chemin.rename(cible)
        except OSError:
            journal.exception("%s : impossible de le deplacer dans %s", chemin.name, dossier)
        return {"nom": chemin.name, "statut": "refuse", "fichier_id": None, "erreur": erreur}

    # --- commandes ---

    async def _cmd_etat(self, req: dict) -> dict:
        e = self._lien.etat
        return {"liaison": {"connecte": e.connecte, "reseau": e.reseau, "dernier_ms": e.dernier_ms},
                "direct_public": self._direct_public, "suivi_permanent": self._suivi_permanent,
                "spectateurs": self._spectateurs_actifs(), "en_ligne": e.en_ligne}

    async def _cmd_direct_public(self, req: dict) -> dict:
        allume = _booleen(req, "allume")
        sortie = None
        if allume and not self._direct_public:
            self._allumer()
        elif not allume and self._direct_public:
            sortie = await self._eteindre()
        return {"direct_public": self._direct_public, "sortie": sortie}

    async def _cmd_suivi_permanent(self, req: dict) -> dict:
        """Garde le lien ouvert meme en 4G ; ne touche ni au Direct public ni a public.db."""
        allume = _booleen(req, "allume")
        if allume != self._suivi_permanent:
            with self._connc:
                base.regler(self._connc, "suivi_permanent", "1" if allume else "0")
            self._suivi_permanent = allume
            self._lien.reveil.set()
            journal.info("Suivi permanent %s", "allume" if allume else "eteint")
        return {"suivi_permanent": self._suivi_permanent}

    def _allumer(self) -> None:
        maintenant = self._maintenant()
        with self._connc:
            base.regler(self._connc, "direct_public", "1")
            base.regler(self._connc, "direct_public_depuis", str(maintenant))
        self._direct_public, self._depuis = True, maintenant
        self._filtre = self._nouveau_filtre()   # aucune temperature d'un Direct precedent
        self._annoncer_direct(maintenant)
        self._lien.reveil.set()
        journal.info("Direct public allume")

    async def _eteindre(self) -> int | None:
        """Eteint le Direct public ; ne peut pas echouer (R24). Ce qui protege la vie privee
        passe d'abord et toujours : reglage a "0", etat en memoire, photo publique oubliee,
        annonce de l'arret. Viennent ensuite, chacun a part, l'ecriture du tampon, la sortie
        "Direct du" et le recalcul de public.db : une erreur y est journalisee, sans plus."""
        maintenant, depuis = self._maintenant(), self._depuis
        try:
            with self._connc:
                base.regler(self._connc, "direct_public", "0")
        except Exception:  # noqa: BLE001 - le Direct s'eteint quand meme
            journal.critical("Direct public : arret non enregistre dans complet.db, il se "
                             "rallumera au redemarrage du collecteur", exc_info=True)
        self._direct_public, self._depuis = False, None
        self._canal_public.oublier()
        self._annoncer_direct(maintenant)
        sortie = None
        try:
            await self.vider()
        except Exception:  # noqa: BLE001
            journal.exception("Direct public eteint : ecriture du tampon en erreur")
        try:
            sortie = sorties.creer_direct(self._connc, depuis, maintenant, self._config.fuseau)
        except Exception:  # noqa: BLE001
            journal.exception("Direct public eteint : sortie \"Direct du\" non creee")
        try:
            public.rafraichir(self._connc, self._connp, depuis, maintenant,
                              self._config.sondes_batteries, self._config.prefixe_batteries, None)
        except Exception:  # noqa: BLE001
            journal.exception("Direct public eteint : public.db non recalculee")
        journal.info("Direct public eteint (sortie %s)", sortie)
        return sortie

    async def _cmd_spectateur(self, req: dict) -> dict:
        ident = _texte(req, "id")
        premier = self._spectateurs_actifs() == 0
        self._spectateurs[ident] = self._maintenant()
        if premier:
            self._lien.reveil.set()
        return {}

    async def _cmd_importer(self, req: dict) -> dict:
        return {"resultats": await self.importer_dossier(attendre_stable=False)}

    async def _cmd_fichiers(self, req: dict) -> dict:
        return {"fichiers": importation.fichiers(self._connc)}

    async def _cmd_dater(self, req: dict) -> dict:
        fichier = _entier(req, "fichier")
        debut_ms = _entier(req, "debut_ms")
        await self.vider()
        avant = self._etendues()
        try:
            plages = importation.dater(self._connc, fichier, debut_ms,
                                       self._config.dossier_archive)
        except importation.ErreurImport as e:
            raise ValueError(str(e)) from e
        self._reprendre(plages, avant)
        return {"plages": plages}

    async def _cmd_sorties(self, req: dict) -> dict:
        return {"sorties": sorties.lister(self._connc)}

    def _sortie(self, sortie_id: int) -> dict:
        for s in sorties.lister(self._connc):
            if s["id"] == sortie_id:
                return s
        raise ValueError(f"sortie inconnue : {sortie_id}")

    async def _cmd_sortie_publier(self, req: dict) -> dict:
        sortie_id = _entier(req, "id")
        publiee = _booleen(req, "publiee")
        s = self._sortie(sortie_id)
        sorties.publier(self._connc, sortie_id, publiee)
        self._rafraichir(s["debut_ms"], s["fin_ms"])
        return {}

    async def _cmd_sortie_modifier(self, req: dict) -> dict:
        sortie_id = _entier(req, "id")
        nom = _texte(req, "nom", requis=False)
        debut_ms = _entier(req, "debut_ms", requis=False)
        fin_ms = _entier(req, "fin_ms", requis=False)
        avant = self._sortie(sortie_id)
        try:
            sorties.modifier(self._connc, sortie_id, nom=nom, debut_ms=debut_ms, fin_ms=fin_ms)
        except sorties.ErreurSortie as e:
            raise ValueError(str(e)) from e
        apres = self._sortie(sortie_id)
        self._rafraichir(avant["debut_ms"], avant["fin_ms"])
        self._rafraichir(apres["debut_ms"], apres["fin_ms"])
        return {}

    # --- balises du parcours ---

    def _balises(self) -> dict:
        """Reponse de toutes les commandes de balises : la liste a jour."""
        return {"balises": balises.lister(self._connc),
                "publiques": balises.sont_publiques(self._connc)}

    def _balises_changees(self) -> dict:
        balises.recopier(self._connc, self._connp)
        return self._balises()

    async def _cmd_balises(self, req: dict) -> dict:
        return self._balises()

    async def _cmd_balises_ajouter(self, req: dict) -> dict:
        balises.ajouter(self._connc, req.get("balises"))
        return self._balises_changees()

    async def _cmd_balise_modifier(self, req: dict) -> dict:
        balises.modifier(self._connc, _entier(req, "id"), req)
        return self._balises_changees()

    async def _cmd_balise_supprimer(self, req: dict) -> dict:
        balises.supprimer(self._connc, _entier(req, "id"))
        return self._balises_changees()

    async def _cmd_balises_vider(self, req: dict) -> dict:
        balises.supprimer(self._connc, None)
        return self._balises_changees()

    async def _cmd_balises_publiques(self, req: dict) -> dict:
        balises.rendre_publiques(self._connc, _booleen(req, "publiques"))
        return self._balises_changees()


async def _tourner(config: Config) -> None:
    collecteur = Collecteur(config)
    arret = asyncio.Event()
    boucle = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            boucle.add_signal_handler(sig, arret.set)
        except NotImplementedError:   # Windows : Ctrl+C arrive en KeyboardInterrupt
            pass
    try:
        await collecteur.demarrer()
        await arret.wait()
    finally:
        await collecteur.arreter()
        journal.info("collecteur arrete")


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description="Collecteur du serveur sol")
    p.add_argument("--config", type=Path, default=CONFIG_DEFAUT)
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, stream=sys.stderr,
                        format="%(levelname)s %(name)s : %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)   # une ligne par connexion sinon
    try:
        config = charger(args.config)
    except ErreurConfig as e:
        sys.exit(str(e))
    try:
        asyncio.run(_tourner(config))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
