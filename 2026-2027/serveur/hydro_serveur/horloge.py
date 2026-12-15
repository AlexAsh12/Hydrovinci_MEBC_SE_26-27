"""Heure des fichiers de la boite noire : fonctions pures, sans entree-sortie.

Chaque ligne d'un fichier a un "up" (ms depuis l'allumage). L'heure reelle
est ts = up + decalage, le decalage etant commun a tous les fichiers d'un
meme allumage."""

from dataclasses import dataclass


def decalage_propre(evenements):
    """ts - up sur les evenements ou l'horloge etait synchronisee (Internet).
    None si elle ne l'a jamais ete. Meme logique que decalage_horloge de
    ground/analyse.py."""
    synchro, ecarts = False, []
    for e in sorted(evenements, key=lambda e: e["up"]):
        if e["t"] == "session":
            synchro = e.get("horloge_synchro", 0) == 1
        elif e["t"] == "horloge":
            synchro = e.get("synchro", 0) == 1
        elif synchro and "ts" in e:
            ecarts.append(e["ts"] - e["up"])
    if not ecarts:
        return None
    ecarts.sort()
    return ecarts[len(ecarts) // 2]


@dataclass(frozen=True)
class InfoFichier:
    id: int
    numero: int
    up_debut: int
    up_fin: int
    decalage_propre: int | None
    decalage_main: int | None


def allumages(fichiers):
    """Regroupe les fichiers par allumage de la Pi, tries par numero.
    Nouveau groupe si le numero saute ou si up recule (redemarrage)."""
    groupes = []
    precedent = None
    for f in sorted(fichiers, key=lambda f: f.numero):
        if (precedent is None or f.numero != precedent.numero + 1
                or f.up_debut < precedent.up_fin):
            groupes.append([])
        groupes[-1].append(f)
        precedent = f
    return groupes


def decalage_groupe(groupe):
    """(decalage, origine) d'un allumage : mediane des decalages propres
    ("horloge"), sinon decalage a la main du plus petit numero ("main"),
    sinon (None, None)."""
    propres = sorted(f.decalage_propre for f in groupe if f.decalage_propre is not None)
    if propres:
        return propres[len(propres) // 2], "horloge"
    for f in sorted(groupe, key=lambda f: f.numero):
        if f.decalage_main is not None:
            return f.decalage_main, "main"
    return None, None
