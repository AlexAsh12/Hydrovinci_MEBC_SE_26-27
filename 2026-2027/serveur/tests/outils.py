"""Outils de test : fichiers de boite noire synthetiques."""
import gzip
import json
from pathlib import Path


def boite_synthetique(up0=1000, n=10, decalage=1_797_000_000_000, synchro=1, numero=1) -> list[dict]:
    """Une ligne session puis n couples imu + gps, un tous les 200 ms."""
    def ts(up):
        return up + decalage if synchro else up

    lignes = [{"ts": ts(up0), "up": up0, "t": "session", "version": 1,
               "numero": numero, "horloge_synchro": synchro}]
    for i in range(n):
        up = up0 + 200 * (i + 1)
        lignes.append({"ts": ts(up), "up": up, "t": "imu", "roulis": i, "tangage": -i,
                       "cap": 9000, "precision": 3, "incertitude": 100})
        lignes.append({"ts": ts(up), "up": up, "t": "gps", "fix": 1, "lat": 43.73 + i * 1e-5,
                       "lon": 7.42, "vit": 2.0, "cap": 90.0, "alt": 0.0,
                       "heure": "12:00:00", "pt": i})
    return lignes


def ecrire_boite(dossier: Path, nom: str, lignes: list[dict], gz=False, tronquer=0) -> Path:
    """Ecrit une ligne JSON compacte par dict ; tronquer retire les k derniers octets."""
    dossier = Path(dossier)
    dossier.mkdir(parents=True, exist_ok=True)
    chemin = dossier / nom
    donnees = "".join(json.dumps(l, separators=(",", ":")) + "\n" for l in lignes).encode()
    if gz:
        donnees = gzip.compress(donnees)
    if tronquer:
        donnees = donnees[:-tronquer]
    chemin.write_bytes(donnees)
    return chemin
