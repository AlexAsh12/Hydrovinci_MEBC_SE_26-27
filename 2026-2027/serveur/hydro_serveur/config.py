"""Lecture de serveur.conf."""
import configparser
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


class ErreurConfig(Exception):
    """Fichier de configuration absent ou incomplet."""


@dataclass(frozen=True)
class Config:
    url_flux: str
    dossier_donnees: Path
    adresse_complet: str
    groupe_complet: str | None
    adresse_public: str
    groupe_public: str | None
    adresse_commandes: str
    groupe_commandes: str | None
    sondes_batteries: frozenset[str]  # adresses en majuscules
    prefixe_batteries: str
    fuseau: str
    # nom Tailscale du bateau, envoye en en-tete Host (tailscale serve ne repond qu'a lui)
    hote_bateau: str | None = None

    @property
    def base_complete(self) -> Path:
        return self.dossier_donnees / "complet" / "complet.db"

    @property
    def base_publique(self) -> Path:
        return self.dossier_donnees / "public" / "public.db"

    @property
    def dossier_archive(self) -> Path:
        return self.dossier_donnees / "boite-noire"

    @property
    def dossier_import(self) -> Path:
        return self.dossier_donnees / "import"


@dataclass(frozen=True)
class ConfigSite:
    adresse: str
    port: int
    entete_visiteur: str     # en-tete du relais qui porte l'adresse du visiteur


@dataclass(frozen=True)
class ConfigConsole:
    adresse: str
    port: int
    origine: str
    rp_id: str
    hotes: frozenset[str]
    url_bateau: str
    messages_prets: tuple[str, ...]
    seuil_place_mo: int
    dossier_console: Path
    grafana: str | None = None       # adresse pour l'equipe, ecrite par grafana.sh


def _lire(chemin: Path) -> configparser.ConfigParser:
    cp = configparser.ConfigParser(interpolation=None)   # un "%" reste un "%"
    try:
        lus = cp.read(chemin, encoding="utf-8")
    except (OSError, UnicodeDecodeError, configparser.Error) as e:
        raise ErreurConfig(f"configuration illisible ({chemin}) : {e}") from e
    if not lus:
        raise ErreurConfig(f"fichier de configuration absent : {chemin}")
    return cp


def _adresse_https(valeur: str, chemin: Path) -> str | None:
    """La console en fait un lien : rien d'autre qu'une adresse https."""
    if not valeur:
        return None
    url = urlparse(valeur)
    if url.scheme != "https" or not url.hostname:
        raise ErreurConfig(f"configuration : [console] grafana doit commencer par https:// dans {chemin}")
    return valeur


def charger(chemin: Path) -> Config:
    chemin = Path(chemin)
    cp = _lire(chemin)

    def requis(section: str, cle: str) -> str:
        try:
            valeur = cp[section][cle].strip()
        except KeyError:
            raise ErreurConfig(
                f"configuration : cle [{section}] {cle} manquante dans {chemin}"
            ) from None
        if not valeur:
            raise ErreurConfig(f"configuration : cle [{section}] {cle} vide dans {chemin}")
        return valeur

    def facultatif(section: str, cle: str, defaut: str | None) -> str | None:
        valeur = cp.get(section, cle, fallback="").strip()
        return valeur or defaut

    fuseau = facultatif("general", "fuseau", "Europe/Paris")
    try:
        ZoneInfo(fuseau)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise ErreurConfig(f"configuration : fuseau inconnu ({fuseau}) dans {chemin}") from None

    sondes = frozenset(
        s.strip().upper()
        for s in (facultatif("batteries", "sondes", "") or "").split(",")
        if s.strip()
    )
    return Config(
        url_flux=requis("bateau", "flux"),
        dossier_donnees=Path(requis("stockage", "donnees")),
        adresse_complet=requis("local", "complet"),
        groupe_complet=facultatif("local", "groupe_complet", None),
        adresse_public=requis("local", "public"),
        groupe_public=facultatif("local", "groupe_public", None),
        adresse_commandes=requis("local", "commandes"),
        groupe_commandes=facultatif("local", "groupe_commandes", None),
        sondes_batteries=sondes,
        prefixe_batteries=facultatif("batteries", "prefixe", "Batterie"),
        fuseau=fuseau,
        hote_bateau=facultatif("bateau", "hote", None),
    )


def charger_site(chemin: Path) -> tuple[Config, ConfigSite]:
    """Lit la configuration commune et la section [site], facultative."""
    cfg = charger(chemin)
    cp = _lire(Path(chemin))

    def lire(cle: str, defaut: str) -> str:
        return cp.get("site", cle, fallback="").strip() or defaut
    try:
        port = int(lire("port", "8082"))
    except ValueError:
        raise ErreurConfig(f"configuration : [site] port doit etre un entier dans {chemin}") from None
    return cfg, ConfigSite(adresse=lire("adresse", "127.0.0.1"), port=port,
                           entete_visiteur=lire("entete_visiteur", "X-Forwarded-For"))


def charger_console(chemin: Path) -> tuple[Config, ConfigConsole]:
    """Lit la configuration commune et la section [console]."""
    chemin = Path(chemin)
    cfg = charger(chemin)
    cp = _lire(chemin)

    def lire(cle: str, defaut: str = "") -> str:
        return cp.get("console", cle, fallback="").strip() or defaut

    def entier(cle: str, defaut: int) -> int:
        try:
            return int(lire(cle, str(defaut)))
        except ValueError:
            raise ErreurConfig(
                f"configuration : [console] {cle} doit etre un entier dans {chemin}") from None

    origine = lire("origine")
    if not origine:
        raise ErreurConfig(f"configuration : cle [console] origine manquante dans {chemin}")
    rp_id = lire("rp_id") or urlparse(origine).hostname or ""
    if not rp_id:
        raise ErreurConfig(f"configuration : [console] origine illisible dans {chemin}")
    url_bateau = cfg.url_flux.rstrip("/")
    if url_bateau.endswith("/flux"):
        url_bateau = url_bateau[: -len("/flux")]
    messages = tuple(m.strip() for m in lire("messages_prets").split("|") if m.strip())
    return cfg, ConfigConsole(
        adresse=lire("adresse", "127.0.0.1"),
        port=entier("port", 8081),
        origine=origine.rstrip("/"),
        rp_id=rp_id,
        hotes=frozenset({rp_id, "localhost", "127.0.0.1"}),
        url_bateau=url_bateau,
        messages_prets=messages,
        seuil_place_mo=entier("seuil_place_mo", 2000),
        dossier_console=cfg.dossier_donnees / "console",
        grafana=_adresse_https(lire("grafana"), chemin),
    )
