"""Dit si une adresse est prete pour "ouverture.sh tunnel". Ne modifie rien : lit seulement le
DNS public (bibliotheque standard seule).

    python3 verifier_domaine.py direct.exemple.fr"""
import json
import sys
import urllib.parse
import urllib.request

DNS = "https://cloudflare-dns.com/dns-query"
TYPES = {"A": 1, "NS": 2, "CNAME": 5, "SOA": 6, "AAAA": 28, "DS": 43}
GUIDE = "INSTALLATION.md, partie 5"


def interroger(nom: str, genre: str) -> list[str]:
    """Reponses de ce type pour ce nom ; liste vide s'il n'y en a pas."""
    url = DNS + "?" + urllib.parse.urlencode({"name": nom, "type": genre})
    demande = urllib.request.Request(url, headers={"Accept": "application/dns-json"})
    with urllib.request.urlopen(demande, timeout=10) as r:
        reponse = json.load(r)
    if reponse["Status"] not in (0, 3):                  # 3 : le nom n'existe pas
        raise OSError(f"le DNS repond une erreur ({reponse['Status']}) pour {nom}")
    return [a["data"].rstrip(".").lower() for a in reponse.get("Answer", [])
            if a["type"] == TYPES[genre] and a["name"].rstrip(".").lower() == nom]


def trouver_zone(hote: str, lire=interroger) -> str | None:
    """Domaine qui contient l'adresse : le premier, en remontant, a avoir son propre SOA."""
    morceaux = hote.split(".")
    for i in range(len(morceaux) - 1):
        nom = ".".join(morceaux[i:])
        if lire(nom, "SOA"):
            return nom
    return None


def verifier(hote: str, lire=interroger) -> tuple[bool, list[str]]:
    """(pret, phrases a afficher)."""
    zone = trouver_zone(hote, lire)
    if zone is None:
        return False, [f"Aucun domaine connu pour {hote} : verifier l'orthographe, ou que le domaine est bien achete."]
    if zone == hote:
        return False, [f"{hote} est le domaine lui-meme : il porte peut-etre deja un site.",
                       f"Prendre une adresse a part, par exemple direct.{zone}."]
    serveurs = lire(zone, "NS")
    if not serveurs or not all(s.endswith(".ns.cloudflare.com") for s in serveurs):
        textes = [f"Le DNS de {zone} n'est pas encore gere par Cloudflare ({', '.join(serveurs) or 'aucun serveur'}).",
                  f"Marche a suivre : {GUIDE}."]
        if lire(zone, "DS"):
            textes.insert(1, "DNSSEC est actif : le couper chez OVH, et attendre un jour, AVANT de changer les"
                             " serveurs DNS ; sinon le site et le courriel tombent.")
        return False, textes
    textes = [f"Le DNS de {zone} est deja gere par Cloudflare : rien a changer chez OVH.",
              f"Il faut seulement un acces au compte Cloudflare qui gere {zone}."]
    if any(lire(hote, genre) for genre in ("CNAME", "A", "AAAA")):
        textes.append(f"{hote} existe deja : si ce n'est pas par ce tunnel, choisir une autre adresse.")
    else:
        textes.append(f"{hote} est libre.")
    return True, textes


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage : python3 verifier_domaine.py direct.exemple.fr")
    try:
        pret, phrases = verifier(sys.argv[1].lower())
    except (OSError, ValueError, KeyError) as e:
        sys.exit(f"Verification impossible (Internet ?) : {e}")
    print("\n".join(phrases))
    sys.exit(not pret)
