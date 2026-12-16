"""Balises du parcours : points fixes places par l'equipe et montres sur les cartes.

Elles sont dans complet.db. Le site public ne les voit que si l'equipe l'a demande (reglage
"balises_publiques", eteint au depart) : elles sont alors recopiees dans public.db.
Chaque fonction qui ecrit est une operation complete et valide sa transaction.
"""
from . import base, public
from .public import nombre

COULEURS = ("jaune", "orange", "rouge", "vert", "blanc", "noir")
NOMBRE_MAX = 200
NOM_MAX = 40
_PUBLIQUES = "balises_publiques"


class ErreurBalise(ValueError):
    """Balise inconnue ou mal decrite."""


def _verifier(b: dict) -> tuple[str, float, float, str]:
    if not isinstance(b, dict):
        raise ErreurBalise("balise : objet attendu")
    nom, lat, lon, couleur = (b.get(c) for c in ("nom", "lat", "lon", "couleur"))
    if not isinstance(nom, str) or not nom.strip() or not nom.isprintable():
        raise ErreurBalise("nom : texte non vide attendu")
    nom = nom.strip()
    if len(nom) > NOM_MAX:
        raise ErreurBalise(f"nom trop long ({NOM_MAX} caracteres au plus)")
    if not nombre(lat) or not -85 <= lat <= 85:
        raise ErreurBalise(f"{nom} : latitude entre -85 et 85 attendue")
    if not nombre(lon) or not -180 <= lon <= 180:
        raise ErreurBalise(f"{nom} : longitude entre -180 et 180 attendue")
    if couleur not in COULEURS:
        raise ErreurBalise(f"{nom} : couleur inconnue ({', '.join(COULEURS)})")
    return nom, float(lat), float(lon), couleur


def lister(conn) -> list[dict]:
    return [dict(l) for l in conn.execute(
        "SELECT id, nom, lat, lon, couleur FROM balises ORDER BY id")]


def sont_publiques(conn) -> bool:
    return base.reglage(conn, _PUBLIQUES, "0") == "1"


def ajouter(conn, nouvelles: list) -> None:
    """Toutes ou aucune : une ligne fausse dans une liste collee n'en laisse pas la moitie."""
    if not isinstance(nouvelles, list) or not nouvelles:
        raise ErreurBalise("liste de balises attendue")
    valeurs = [_verifier(b) for b in nouvelles]
    with conn:
        deja = conn.execute("SELECT COUNT(*) FROM balises").fetchone()[0]
        if deja + len(valeurs) > NOMBRE_MAX:
            raise ErreurBalise(f"{NOMBRE_MAX} balises au plus")
        conn.executemany("INSERT INTO balises (nom, lat, lon, couleur) VALUES (?, ?, ?, ?)", valeurs)


def modifier(conn, ident: int, balise: dict) -> None:
    valeurs = _verifier(balise)
    with conn:
        if not conn.execute("UPDATE balises SET nom = ?, lat = ?, lon = ?, couleur = ? WHERE id = ?",
                            (*valeurs, ident)).rowcount:
            raise ErreurBalise(f"balise inconnue : {ident}")


def supprimer(conn, ident: int | None) -> None:
    """ident None : toutes."""
    with conn:
        if ident is None:
            conn.execute("DELETE FROM balises")
        elif not conn.execute("DELETE FROM balises WHERE id = ?", (ident,)).rowcount:
            raise ErreurBalise(f"balise inconnue : {ident}")


def rendre_publiques(conn, oui: bool) -> None:
    with conn:
        base.regler(conn, _PUBLIQUES, "1" if oui else "0")


def recopier(connc, connp) -> None:
    """Met public.db d'accord avec complet.db et le reglage."""
    public.remplacer_balises(connp, lister(connc) if sont_publiques(connc) else [])
