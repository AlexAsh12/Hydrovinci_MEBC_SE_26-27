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

## 5. Ouvrir le site public sur le domaine

La console n'est jamais ouverte sur Internet : ces étapes ne concernent que le site
public. `sudo ./ouverture.sh etat` dit à tout moment qui peut le voir.

Le domaine reste acheté chez OVH. C'est son **DNS** (l'annuaire qui dit où mène chaque
adresse) qui doit être géré par Cloudflare. Commencer par demander où on en est, avec
l'adresse voulue (toujours une adresse à part, jamais le domaine seul, qui porte déjà un
autre site) ; cette commande ne change rien :

```bash
sudo ./ouverture.sh domaine direct.exemple.fr
```

**« Déjà géré par Cloudflare »** : il n'y a rien à faire chez OVH. Il faut un accès au
compte Cloudflare qui gère le domaine ; la personne qui s'occupe du site actuel peut
inviter quelqu'un dans Manage Account, Members. Passer à l'ouverture.

**« Pas encore géré par Cloudflare »** : il faut l'accès au compte OVH.

1. Sur OVH, noter tous les enregistrements de la zone DNS (site, courriel : MX, TXT…).
2. Si DNSSEC est actif, le couper chez OVH et attendre un jour.
3. Sur cloudflare.com, ajouter le domaine (formule gratuite). Comparer ligne par ligne
   avec la liste d'OVH et ajouter ce qui manque : une ligne MX oubliée coupe le courriel.
4. Sur OVH, remplacer les serveurs DNS par les deux que Cloudflare donne.
5. Attendre (jusqu'à un jour), puis relancer la commande ci-dessus.

**Ouvrir** :

```bash
sudo ./ouverture.sh tunnel direct.exemple.fr
```

Le script affiche un lien : l'ouvrir avec le compte Cloudflare et choisir le domaine. Il
ajoute une seule adresse au DNS et refuse d'en remplacer une qui existe. À la fin il doit
dire « OUVERT, … répond ». Vérifier depuis un téléphone en 4G, Tailscale coupé.

**Fermer** : `sudo ./ouverture.sh fin-tunnel`. Le site redevient visible de l'équipe seule.

## 6. Grafana (facultatif)

Tableaux libres pour l'équipe, sur la base complète. Après `installer.sh` :

```bash
sudo ./grafana.sh
```

Environ 400 Mo à télécharger, 1,3 Go sur la carte. Le paquet vient du dépôt officiel de
Grafana (signature vérifiée) ; l'extension SQLite est vérifiée par l'empreinte écrite en
tête du script. Ensuite `installer.sh` met Grafana à jour tout seul, et la console affiche
un lien.

- Visible depuis le réseau Tailscale seulement. Il n'y a pas de mot de passe : Tailscale
  dit qui est connecté. Toute personne qui a accès à la Pi par Tailscale voit donc ces
  mesures.
- La base est en lecture seule : rien de ce qu'on fait dans Grafana ne change les mesures
  ni le bateau.
- Les tableaux du dossier « Hydrovinci » viennent de `grafana/tableaux.py` et sont remis à
  neuf à chaque mise à jour. Pour en changer un : « Enregistrer une copie ». Ces copies ne
  sont pas dans la sauvegarde quotidienne ; exporter en JSON celles qui comptent.
