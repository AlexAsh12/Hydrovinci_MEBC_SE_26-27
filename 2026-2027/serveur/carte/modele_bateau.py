"""Dessine le bateau de la vue 3D : hydro_serveur/commun/modeles/bateau.glb.

    python carte/modele_bateau.py

Modele simplifie du prototype Energy Class, dessine d'apres les photos publiques de
l'equipe : cotes approximatives, seulement pour l'affichage. Bibliotheque standard.

Contrat du fichier, a respecter par le modele definitif qui le remplacera :
  - glTF binaire (.glb) autonome, sans compression Draco ni Meshopt ;
  - en metres ; +Y vers le haut, l'avant du bateau vers +Z (donc babord vers +X) ;
  - origine au centre du bateau, sur la ligne de flottaison ;
  - leger : moins de 2 Mo et 100 000 triangles si possible (il est charge par le public).
"""
import json
import math
import struct
from pathlib import Path

CIBLE = Path(__file__).parent.parent / "hydro_serveur" / "commun" / "modeles" / "bateau.glb"

LONGUEUR = 6.0        # coque
ECART = 1.9           # entre les axes des deux coques
LARGEUR_COQUE = 0.52

# nom -> (rouge, vert, bleu) sRGB, metal, rugosite
MATIERES = {
    "coque": ((244, 244, 240), 0.0, 0.35),
    "bleu": ((24, 42, 112), 0.0, 0.4),
    "rouge": ((214, 40, 48), 0.0, 0.4),
    "carbone": ((34, 36, 40), 0.3, 0.45),
    "bois": ((201, 152, 88), 0.0, 0.6),
    "cyan": ((0, 168, 232), 0.0, 0.4),
    "siege": ((62, 66, 74), 0.0, 0.8),
    "moteur": ((222, 226, 230), 0.1, 0.4),
    "combinaison": ((38, 58, 104), 0.0, 0.9),
    "casque": ((255, 112, 32), 0.0, 0.35),
    "peau": ((224, 172, 140), 0.0, 0.8),
}


class Maillage:
    """Triangles ranges par matiere ; facettes a normales propres (aspect net, peu de code)."""

    def __init__(self) -> None:
        self.triangles: dict[str, list] = {nom: [] for nom in MATIERES}

    def tri(self, matiere, a, b, c) -> None:
        u = [b[i] - a[i] for i in range(3)]
        v = [c[i] - a[i] for i in range(3)]
        n = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
        norme = math.sqrt(sum(k * k for k in n))
        if norme < 1e-9:
            return
        self.triangles[matiere].append((a, b, c, tuple(k / norme for k in n)))

    def quad(self, matiere, a, b, c, d) -> None:
        self.tri(matiere, a, b, c)
        self.tri(matiere, a, c, d)

    def peau(self, sections, matiere, fermer=True) -> None:
        """Relie des contours de meme nombre de points, donnes dans le sens +Z, chacun dans
        le sens trigonometrique vu de l'avant ; matiere : nom, ou fonction(rang de section)."""
        nom = matiere if callable(matiere) else (lambda _: matiere)
        n = len(sections[0])
        for k in range(len(sections) - 1):
            a, b = sections[k], sections[k + 1]
            for i in range(n):
                j = (i + 1) % n
                self.quad(nom(k), a[i], a[j], b[j], b[i])
        if fermer:
            for contour, rang, sens in ((sections[0], 0, -1), (sections[-1], len(sections) - 2, 1)):
                for i in range(1, n - 1):
                    p = (contour[0], contour[i], contour[i + 1])
                    self.tri(nom(rang), *(p if sens > 0 else p[::-1]))

    def boite(self, matiere, centre, tailles, avant=1.0) -> None:
        """Pave ; avant < 1 : face avant plus etroite."""
        x, y, z = centre
        l, h, p = (t / 2 for t in tailles)
        self.peau([[(x + sx * l * k, y + sy * h, z + sz * p) for sx, sy in
                    ((1, -1), (1, 1), (-1, 1), (-1, -1))] for sz, k in ((-1, 1.0), (1, avant))], matiere)

    def tube(self, matiere, a, b, rayon, rayon_b=None, cotes=14) -> None:
        axe = [b[i] - a[i] for i in range(3)]
        longueur = math.sqrt(sum(k * k for k in axe))
        w = [k / longueur for k in axe]
        ref = (0.0, 1.0, 0.0) if abs(w[1]) < 0.9 else (1.0, 0.0, 0.0)
        u = [ref[1] * w[2] - ref[2] * w[1], ref[2] * w[0] - ref[0] * w[2], ref[0] * w[1] - ref[1] * w[0]]
        norme = math.sqrt(sum(k * k for k in u))
        u = [k / norme for k in u]
        v = [w[1] * u[2] - w[2] * u[1], w[2] * u[0] - w[0] * u[2], w[0] * u[1] - w[1] * u[0]]

        def cercle(c, r):
            return [tuple(c[i] + r * (math.cos(t) * u[i] + math.sin(t) * v[i]) for i in range(3))
                    for t in (2 * math.pi * k / cotes for k in range(cotes))]
        self.peau([cercle(a, rayon), cercle(b, rayon if rayon_b is None else rayon_b)], matiere)

    def ellipsoide(self, matiere, centre, rayons, bas=-math.pi / 2, pas=8, cotes=16) -> None:
        """bas : latitude de depart (0 : demi-sphere, pour le casque)."""
        x, y, z = centre
        a, b, c = rayons
        lignes = []
        for k in range(pas + 1):
            lat = bas + (math.pi / 2 - bas) * k / pas
            lignes.append([(x + a * math.cos(lat) * math.sin(t), y + b * math.sin(lat),
                            z + c * math.cos(lat) * math.cos(t))
                           for t in (2 * math.pi * i / cotes for i in range(cotes))])
        self.peau(lignes, matiere)


# --- parties du bateau -------------------------------------------------------------------

def coque(m: Maillage, x0: float) -> None:
    """Coque effilee : section en U evase, etrave fine et relevee, tableau arriere droit."""
    n = 48
    sections = []
    for k in range(n + 1):
        u = k / n                                   # 0 : arriere, 1 : etrave
        z = -LONGUEUR / 2 + LONGUEUR * u
        demi = LARGEUR_COQUE / 2 * (0.86 + 0.14 * math.sin(math.pi * min(u / 0.8, 1)))
        if u > 0.45:
            demi *= max(0.04, 1 - ((u - 0.45) / 0.55) ** 2.2)
        fond = -0.17 + (0.22 * ((u - 0.72) / 0.28) ** 2 if u > 0.72 else 0)
        pont = 0.36 - 0.06 * (1 - u) - (0.16 * ((u - 0.6) / 0.4) ** 2 if u > 0.6 else 0)
        pont = max(pont, fond + 0.04)
        h = pont - fond
        contour = [(0.45, 0.0), (0.82, 0.22), (1.0, 0.62), (0.92, 0.9), (0.55, 1.0)]
        droite = [(x0 + demi * cx, fond + h * cy, z) for cx, cy in contour]
        gauche = [(x0 - demi * cx, fond + h * cy, z) for cx, cy in reversed(contour)]
        sections.append(droite + gauche)

    def couleur(k):                                 # etrave tricolore
        u = (k + 0.5) / n
        return "rouge" if u > 0.93 else "coque" if u > 0.86 else "bleu" if u > 0.79 else "coque"
    m.peau(sections, couleur)
    cote = 1 if x0 > 0 else -1
    x = x0 + cote * (LARGEUR_COQUE / 2 + 0.012)
    for z, l in ((0.35, 0.09), (0.0, 0.09)):        # les deux barres du H de l'equipe
        m.boite("bleu", (x - cote * 0.01, 0.17, z), (0.02, 0.26, l))
    m.boite("cyan", (x - cote * 0.01, 0.17, 0.175), (0.02, 0.2, 0.09))


def structure(m: Maillage) -> None:
    demi = ECART / 2 + 0.12
    for z in (1.15, -1.75):                          # bras transversaux en carbone
        m.tube("carbone", (-demi, 0.42, z), (demi, 0.42, z), 0.055)
    for x in (-0.36, 0.36):                          # longerons
        m.tube("carbone", (x, 0.52, -2.1), (x, 0.52, 1.5), 0.035)
        for z in (1.15, -1.75):
            m.boite("bois", (x, 0.46, z), (0.12, 0.2, 0.22))
    for z in (0.95, 0.3, 0.05, -0.2):
        m.boite("bois", (0, 0.56, z), (0.84, 0.05, 0.1))


def cockpit(m: Maillage) -> None:
    """Capot en bois a etrave inversee : plus etroit et plus bas vers l'avant."""
    sections = []
    for k in range(9):
        u = k / 8
        z = 0.5 + 0.95 * u
        demi = 0.34 * (1 - 0.82 * u ** 1.8)
        haut = 1.22 - 0.1 * u ** 2
        bas = 0.6 + 0.02 * u
        sections.append([(demi * 0.92, bas, z), (demi, bas + 0.35, z), (demi * 0.96, haut - 0.06, z),
                         (demi * 0.5, haut, z), (-demi * 0.5, haut, z), (-demi * 0.96, haut - 0.06, z),
                         (-demi, bas + 0.35, z), (-demi * 0.92, bas, z)])
    m.peau(sections, lambda k: "bleu" if k == 0 else "coque" if k == 1 else "bois")
    n = 16                                           # volant
    points = [(0.17 * math.cos(2 * math.pi * i / n), 1.14 + 0.16 * math.sin(2 * math.pi * i / n),
               0.4 - 0.05 * math.sin(2 * math.pi * i / n)) for i in range(n)]
    for i in range(n):
        m.tube("carbone", points[i], points[(i + 1) % n], 0.014, cotes=6)
    m.tube("carbone", (0, 1.14, 0.4), (0, 1.06, 0.6), 0.02, cotes=8)


def pilote(m: Maillage) -> None:
    m.boite("siege", (0, 0.66, -0.12), (0.44, 0.12, 0.46))
    m.peau([[(0.22, 0.66, -0.3), (0.22, 0.7, -0.38), (-0.22, 0.7, -0.38), (-0.22, 0.66, -0.3)][::-1],
            [(0.19, 1.2, -0.44), (0.19, 1.22, -0.51), (-0.19, 1.22, -0.51), (-0.19, 1.2, -0.44)][::-1]],
           "siege")
    m.ellipsoide("combinaison", (0, 1.0, -0.22), (0.21, 0.33, 0.15))
    for cote in (-1, 1):
        m.tube("combinaison", (cote * 0.1, 0.78, -0.12), (cote * 0.13, 0.86, 0.3), 0.085, 0.07)
        m.tube("combinaison", (cote * 0.13, 0.86, 0.3), (cote * 0.12, 0.66, 0.52), 0.07, 0.055)
        m.tube("combinaison", (cote * 0.2, 1.17, -0.2), (cote * 0.24, 1.0, 0.1), 0.06, 0.05)
        m.tube("combinaison", (cote * 0.24, 1.0, 0.1), (cote * 0.15, 1.14, 0.36), 0.05, 0.04)
        m.ellipsoide("peau", (cote * 0.15, 1.14, 0.38), (0.04, 0.04, 0.05), pas=4, cotes=8)
    m.ellipsoide("peau", (0, 1.44, -0.18), (0.095, 0.13, 0.11))
    m.ellipsoide("casque", (0, 1.47, -0.18), (0.135, 0.14, 0.165), bas=0.0, pas=5)


def arriere(m: Maillage) -> None:
    m.boite("bois", (0, 0.76, -1.15), (0.62, 0.36, 0.72))          # caisson des batteries
    for x in (-0.12, 0.12):
        m.boite("coque", (x, 0.945, -1.15), (0.05, 0.012, 0.36))
    m.boite("cyan", (0, 0.945, -1.15), (0.06, 0.012, 0.28))
    m.boite("bois", (0, 0.56, -2.1), (0.84, 0.16, 0.1))             # support moteur
    m.boite("moteur", (0, 0.8, -2.3), (0.3, 0.17, 0.44), avant=0.8)
    m.tube("moteur", (0, 0.72, -2.32), (0, -0.4, -2.32), 0.055)
    m.tube("moteur", (0, -0.4, -2.52), (0, -0.4, -2.14), 0.06, 0.03)
    for k in range(3):                                              # helice
        a = 2 * math.pi * k / 3
        m.tube("carbone", (0, -0.4, -2.54),
               (0.14 * math.cos(a), -0.4 + 0.14 * math.sin(a), -2.56), 0.02, 0.035, cotes=6)
    m.tube("bois", (0.3, 0.9, -1.48), (0.3, 2.15, -1.56), 0.012, cotes=6)      # pavillon
    for nom, z0 in (("bleu", -1.57), ("coque", -1.72), ("rouge", -1.87)):
        a, b = (0.3, 2.12, z0), (0.3, 2.12, z0 - 0.15)
        c, d = (0.3, 1.82, z0 - 0.15), (0.3, 1.82, z0)
        m.quad(nom, a, b, c, d)
        m.quad(nom, d, c, b, a)


# --- fichier glTF ------------------------------------------------------------------------

def _lineaire(v: int) -> float:
    v /= 255
    return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4


def glb(m: Maillage) -> bytes:
    donnees = bytearray()
    vues, acces, primitives, matieres = [], [], [], []
    for nom, triangles in m.triangles.items():
        if not triangles:
            continue
        points = [p for t in triangles for p in t[:3]]
        normales = [t[3] for t in triangles for _ in range(3)]
        rangs = []
        for valeurs in (points, normales):
            vues.append({"buffer": 0, "byteOffset": len(donnees), "byteLength": 12 * len(valeurs),
                         "target": 34962})
            # bornes calculees sur les valeurs en simple precision, comme dans le fichier
            simples = [struct.unpack("<3f", struct.pack("<3f", *v)) for v in valeurs]
            donnees += b"".join(struct.pack("<3f", *v) for v in valeurs)
            a = {"bufferView": len(vues) - 1, "componentType": 5126, "count": len(valeurs), "type": "VEC3"}
            if valeurs is points:
                a["min"] = [min(p[i] for p in simples) for i in range(3)]
                a["max"] = [max(p[i] for p in simples) for i in range(3)]
            acces.append(a)
            rangs.append(len(acces) - 1)
        couleur, metal, rugosite = MATIERES[nom]
        matieres.append({"name": nom, "pbrMetallicRoughness": {
            "baseColorFactor": [*(round(_lineaire(v), 5) for v in couleur), 1.0],
            "metallicFactor": metal, "roughnessFactor": rugosite}})
        primitives.append({"attributes": {"POSITION": rangs[0], "NORMAL": rangs[1]},
                           "material": len(matieres) - 1})
    gltf = {"asset": {"version": "2.0", "generator": "modele_bateau.py (Hydrovinci)"},
            "scene": 0, "scenes": [{"nodes": [0]}], "nodes": [{"name": "bateau", "mesh": 0}],
            "meshes": [{"primitives": primitives}], "materials": matieres, "accessors": acces,
            "bufferViews": vues, "buffers": [{"byteLength": len(donnees)}]}
    texte = json.dumps(gltf, separators=(",", ":")).encode()
    texte += b" " * (-len(texte) % 4)
    return (struct.pack("<4sII", b"glTF", 2, 12 + 8 + len(texte) + 8 + len(donnees))
            + struct.pack("<I4s", len(texte), b"JSON") + texte
            + struct.pack("<I4s", len(donnees), b"BIN\0") + bytes(donnees))


def dessiner() -> Maillage:
    m = Maillage()
    for x in (-ECART / 2, ECART / 2):
        coque(m, x)
    for partie in (structure, cockpit, pilote, arriere):
        partie(m)
    return m


def main() -> None:
    m = dessiner()
    contenu = glb(m)
    CIBLE.parent.mkdir(parents=True, exist_ok=True)
    CIBLE.write_bytes(contenu)
    print(f"{CIBLE} : {sum(map(len, m.triangles.values()))} triangles, {len(contenu) / 1000:.0f} Ko")


if __name__ == "__main__":
    main()
