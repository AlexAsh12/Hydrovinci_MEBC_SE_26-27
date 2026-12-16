# Installer et vérifier soi-même le serveur sol

**Pour regarder la 3D, il n'y a rien à installer** : la page vient de la Pi et tourne
dans le navigateur. Ce guide sert à la personne qui s'occupe du serveur et qui veut
refaire chaque téléchargement elle-même, depuis la source officielle.

Aucun programme tout fait n'est distribué par l'équipe : seulement du code lisible, et
des fichiers dont on peut vérifier l'empreinte (SHA-256 : deux fichiers différents n'ont
pas la même).

## 1. Bibliothèques des pages

Elles sont déjà dans le dépôt (`hydro_serveur/commun/lib/`). `VERSIONS.txt` donne pour
chacune son adresse officielle et l'empreinte de chaque fichier.

Tout vérifier d'un coup, dans `2026-2027\serveur` :

```powershell
.venv\Scripts\python.exe -m pytest tests/test_bibliotheques.py
```

Refaire la vérification depuis la source, par exemple pour three.js :

```powershell
curl.exe -LO https://registry.npmjs.org/three/-/three-0.187.0.tgz
tar -xzf three-0.187.0.tgz
Get-FileHash package\build\three.module.js, package\build\three.core.js
```

Les deux empreintes doivent être celles de `VERSIONS.txt` (majuscules ou minuscules, peu
importe). Trois petits fichiers de three.js ont une ligne d'import modifiée, décrite dans
`VERSIONS.txt` : leur empreinte n'est donc pas celle d'origine.

## 2. Fonds de carte et relief

Deux fichiers, trop gros pour git. Ce sont des données, pas des programmes.

| Fichier | Contenu | Fabriqué par |
|---|---|---|
| `fond.pmtiles` (75 Mo) | le monde de loin ; Monaco, Côme, Paris et Nanterre de près | `carte/preparer_carte.py` |
| `relief.pmtiles` (10 Mo) | les montagnes de la vue 3D | `carte/preparer_relief.py` |

Python suffit, rien d'autre à télécharger. Les lieux se choisissent dans `carte/zones.conf`.

```powershell
.venv\Scripts\python.exe carte\preparer_carte.py C:\cartes
.venv\Scripts\python.exe carte\preparer_relief.py C:\cartes
```

Copier les fichiers sur la Pi :

```powershell
scp C:\cartes\fond.pmtiles C:\cartes\relief.pmtiles hydrovinci@<pi>:/tmp/
```

puis, sur la Pi (pas besoin de redémarrer les services) :

```bash
sudo install -m 0644 -o root -g root /tmp/{fond,relief}.pmtiles /var/lib/hydro-serveur/carte/
```

Sans ces fichiers tout marche quand même : fond uni, et 3D sans montagnes.

## 3. Serveur

Sur la Pi, dans `~/Hydrovinci_MEBC_SE_26-27/2026-2027/serveur` :

```bash
sudo ./installer.sh
```

Le script peut être relu avant et relancé sans risque. Il prend ses paquets chez Debian,
Tailscale et PyPI, aux versions écrites dans `requirements.txt`. Il n'ouvre rien sur
Internet : à la fin, la console et le site public ne se voient que depuis le réseau
Tailscale de l'équipe.

## 4. Modèle du bateau

`hydro_serveur/commun/modeles/bateau.glb` est un dessin provisoire. Pour mettre le vrai,
remplacer ce fichier par un GLB en mètres, +Y vers le haut, avant vers +Z, origine au
centre du bateau à la flottaison.

## 5. Ouvrir le site public (plus tard)

`sudo ./ouverture.sh etat` dit à tout moment qui peut voir le site. Les autres commandes
sont en tête du script. La console n'est jamais ouverte sur Internet.
