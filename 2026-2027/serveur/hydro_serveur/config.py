"""Lecture de serveur.conf."""
import configparser
from dataclasses import dataclass
from pathlib import Path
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


def charger(chemin: Path) -> Config:
    chemin = Path(chemin)
    cp = configparser.ConfigParser(interpolation=None)   # un "%" reste un "%"
    try:
        lus = cp.read(chemin, encoding="utf-8")
    except (OSError, UnicodeDecodeError, configparser.Error) as e:
        raise ErreurConfig(f"configuration illisible ({chemin}) : {e}") from e
    if not lus:
        raise ErreurConfig(f"fichier de configuration absent : {chemin}")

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
    )
