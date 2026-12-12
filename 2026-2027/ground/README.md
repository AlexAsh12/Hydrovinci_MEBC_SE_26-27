# ground/ - Station au sol (PC)

Outils qui tournent sur le PC de l'équipe, jamais sur la Pi. Ils joignent
la Pi par SSH : sur le même Wi-Fi, ou de partout avec Tailscale (voir
`pi0/README.md`, section « Station au sol »).

## Boîte noire : `boite_noire.py`

Récupère les enregistrements de la Pi (`/var/lib/boite-noire/`) sur ce PC.
Python 3.8 ou plus récent et le client OpenSSH (fourni avec Windows 10/11)
suffisent ; rien à installer sur la Pi.

```powershell
cd 2026-2027\ground
py boite_noire.py --liste     # ce qu'il y a sur la Pi et ici, sans rien copier
py boite_noire.py             # copie les nouveaux fichiers
py boite_noire.py --vider     # copie, vérifie, puis efface de la Pi ce qui est bien reçu
```

Réglages en haut du fichier (ou en options, `py boite_noire.py --help`) :

| Variable | Option | Défaut |
|---|---|---|
| `PI_HOTE` | `--hote` | `hydro@hydro-mebc` (Tailscale) ; même Wi-Fi : `hydro@Hydro-MEBC.local` |
| `DOSSIER_PI` | `--dossier-pi` | `/var/lib/boite-noire` |
| `DOSSIER_LOCAL` | `--local` | `C:\Hydrovinci_donnees\boite-noire` |
| `CLE_SSH` | `--cle` | clé SSH par défaut, sinon mot de passe |
| `GARDER_SUR_PI` | `--garder` | `0` : avec `--vider`, nombre de fichiers terminés laissés sur la Pi |

- Seuls les fichiers nouveaux ou modifiés sont copiés, en une seule
  connexion.
- `--vider` n'efface un fichier de la Pi que s'il est terminé (`.jsonl.gz`)
  et que sa copie sur le PC a la même empreinte SHA-256. Le fichier en
  cours d'écriture reste toujours sur la Pi. Une copie abîmée est
  retéléchargée à la fois suivante, jamais effacée de la Pi.
- Sans clé SSH, le mot de passe de `hydro` est demandé à chaque étape
  (2 ou 3 fois). Pour ne plus le taper : `ssh-keygen`, puis copier le
  contenu de `~\.ssh\id_ed25519.pub` dans `~/.ssh/authorized_keys` sur la Pi.

## Analyse : `analyse.py`

Affiche le résumé et les courbes des fichiers récupérés par
`boite_noire.py`, sans créer aucun fichier. Il faut pandas et matplotlib
(une fois) : `py -m pip install pandas matplotlib`.

```powershell
py analyse.py --liste            # sessions disponibles
py analyse.py                    # résumé + courbes de la dernière session
py analyse.py --session 2        # une autre session
py analyse.py --de 10 --a 25     # de la minute 10 à la minute 25
```

- Une **session** = une mise sous tension de la Pi (les fichiers qui se
  suivent sont regroupés).
- Le résumé s'affiche dans le terminal ; les courbes s'ouvrent dans des
  fenêtres (zoom et déplacement à la souris) : vitesse, puissance,
  batteries, cellules, assiette, accélérations, températures (seulement ce
  qui a été mesuré), et le trajet GPS coloré par la vitesse.
- L'axe du temps est l'heure réelle si la Pi a eu Internet pendant la
  session, sinon les minutes depuis le démarrage.
- Pour une analyse à la main dans Python ou Jupyter :

  ```python
  import analyse
  s = analyse.sessions(analyse.DOSSIER_LOCAL)[-1]
  t, _ = analyse.tables(s["evenements"])   # {"vitesse": DataFrame, "batteries": ...}
  ```
