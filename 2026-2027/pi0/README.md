# pi0/ - Raspberry Pi Zero 2W

La Pi reçoit les données de l'ESP32 par l'UART et celles du module 4G/GPS
SIM7600 par l'USB, et les affiche en plein écran sur le HDMI. Au
démarrage, tout se lance seul :

```
alimentation
  -> service tableau-bord : lit l'UART et le SIM7600, sert la page sur 127.0.0.1:8080
  -> connexion automatique sur l'écran -> kiosque/lancer_kiosque.sh
       -> Chromium plein écran (cage) sur la page
```

## Se connecter à la Pi

| | |
|---|---|
| Nom de la Pi | `Hydro-MEBC` |
| Utilisateur | `hydro` |
| Dépôt | `~/Hydrovinci_MEBC_SE_26-27` (branche `saison-2026-2027`) |

Depuis un PC sur le même réseau Wi-Fi :

```bash
ssh hydro@Hydro-MEBC.local
```

Si `Hydro-MEBC.local` n'est pas trouvé, utiliser l'adresse IP de la Pi
(page de la box ou du partage de connexion, ou `hostname -I` sur la Pi).

De n'importe où (4G du bateau, autre réseau) : `ssh hydro@hydro-mebc`
avec Tailscale, voir [Station au sol](#station-au-sol-tailscale).

Câblage de la liaison :

| ESP32-S3 (sérigraphie DevKitC-1) | Pi Zero 2W |
|---|---|
| `17` / TX | broche **10** (GPIO15 / RXD) |
| `18` / RX | broche **8** (GPIO14 / TXD) |
| GND | broche **6** (GND) |

## Mettre à jour

```bash
cd ~/Hydrovinci_MEBC_SE_26-27 && git pull
cd 2026-2027/pi0 && make && make test
sudo systemctl restart tableau-bord
sudo systemctl restart getty@tty1    # recharge l'affichage
```

## Lancer les programmes à la main

Le service occupe l'UART : l'arrêter d'abord, le relancer après.

```bash
cd ~/Hydrovinci_MEBC_SE_26-27/2026-2027/pi0
sudo systemctl stop tableau-bord
```

| Commande | Rôle |
|---|---|
| `./tableau_bord` | Serveur du tableau de bord (Ctrl+C pour arrêter) |
| `./tableau_bord --ecoute 0.0.0.0` | Idem, page visible depuis un PC : `http://Hydro-MEBC.local:8080` |
| `./tableau_bord --sans-sim` | Sans le module 4G/GPS |
| `./tableau_bord --sim-port /dev/ttyUSB2` | Impose le port AT du SIM7600 (sinon trouvé tout seul) |
| `./liaison_esp32` | Moniteur brut : tout ce que l'ESP envoie, en texte |
| `./liaison_esp32 --banc` | Mesure du débit à chaque vitesse UART |
| `./liaison_esp32 --brut` | Octets bruts reçus (diagnostic du câblage) |
| `./tableau_bord --aide`, `./liaison_esp32 --aide` | Toutes les options |

```bash
sudo systemctl start tableau-bord    # retour au fonctionnement normal
```

`--ecoute 0.0.0.0` ouvre la page à tout le réseau : à n'utiliser que pour
un test, le service, lui, reste limité à la Pi.

## Écran

| Commande | Rôle |
|---|---|
| `sudo systemctl restart getty@tty1` | Relance l'affichage (recharge la page) |
| `sudo systemctl stop getty@tty1` | Coupe l'affichage |
| `pgrep -a cage` | Vérifie que l'affichage tourne |

## Service

| Commande | Rôle |
|---|---|
| `systemctl status tableau-bord` | État du serveur |
| `journalctl -u tableau-bord -f` | Journal en direct (ESP présent / perdu, écrans) |
| `journalctl -u tableau-bord -b` | Journal depuis le dernier démarrage |
| `sudo systemctl restart tableau-bord` | Redémarre le serveur |

## Boîte noire

Tout ce que le tableau de bord reçoit et affiche est enregistré sur la
carte SD, avec ou sans réseau : trames de l'ESP32 décodées (IMU, BMS,
énergie, températures...), GPS, vitesse, état 4G, SMS, messages du sol,
journal du serveur.

| | |
|---|---|
| Dossier | `/var/lib/boite-noire/` |
| Fichiers | `boite_NNNNNN_AAAAMMJJ-HHMMSS.jsonl` : un par démarrage, puis un par heure ; compressés (`.jsonl.gz`) une fois terminés |
| Format | une ligne JSON par événement : `{"ts":...,"up":...,"t":"imu",...}` |
| Volume | environ 5 Mo par heure, 0,5 à 1 Mo une fois compressé |
| Place | 1 Go au plus, et 500 Mo toujours libres sur la carte : les plus vieux fichiers sont effacés |

- `ts` : heure de la Pi en ms. Elle est fausse tant que la Pi n'a pas eu
  Internet depuis son démarrage (pas d'horloge sur la carte) : la ligne
  `session` (début du fichier) et les lignes `horloge` disent si elle
  est synchronisée. `up` (ms depuis le démarrage) est toujours juste et
  sert à recaler, par exemple sur l'heure du GPS.
- `NNNNNN` augmente toujours : c'est lui qui donne l'ordre des fichiers.
- Écriture toutes les 2 s, mise en sécurité sur la carte toutes les 10 s :
  une coupure de courant perd au plus les 10 dernières secondes.

Récupérer les fichiers sur un PC (Wi-Fi ou Tailscale), et vider la Pi
une fois les copies vérifiées : `ground/boite_noire.py` (voir
`ground/README.md`).

## Noms des sondes de température

Sans configuration, une sonde apparaît sous son adresse (ex.
`28DC9C9F110000AB`).

```bash
cd ~/Hydrovinci_MEBC_SE_26-27/2026-2027/pi0
cp sondes.conf.exemple sondes.conf   # la premiere fois
nano sondes.conf                     # une ligne : adresse puis nom
sudo systemctl restart tableau-bord
```

`sondes.conf` n'est pas versionné : un `git pull` ne l'écrase pas.

## Module 4G / GPS (SIM7600G-H 4G HAT (B))

Branchement : section 4 de
[CABLAGE.md](../hardware/schema_electrique/CABLAGE.md) (HAT vissé sous la
Pi, liaison USB par les pogo pins, aucun fil).

Le tableau de bord trouve le module tout seul, à chaque branchement.
L'ESP32 et le module sont indépendants : si l'un est absent ou débranché,
l'autre continue de s'afficher.

| Fonction | Fonctionnement |
|---|---|
| Vitesse | Filtre de Kalman : vitesse GPS (1 Hz) + accélération avant de l'IMU (5 Hz). Le filtre apprend le biais de l'accéléromètre. GPS perdu : accéléromètre seul quelques secondes, puis « vitesse inconnue ». Pas d'IMU : vitesse GPS lissée |
| Carte | Plan IGN stocké sur la Pi pour les zones de navigation (Monaco, Seine à Nanterre) et d'essai (Paris 12e), sans Internet. Suit le bateau : flèche et ligne de cap, trace (un point tous les 3 m), nord en haut. Hors des zones : grille |
| SMS reçus | Seuls les numéros de `SIM_NUMEROS` (`.env`) sont écoutés. Une commande reçoit une réponse, tout autre texte s'affiche 30 s en bandeau |
| SMS envoyés | File d'attente : partent quand carte SIM et réseau sont là, abandonnés après 15 min |

Commandes SMS (majuscules ou minuscules) :

| SMS | Réponse |
|---|---|
| `POSITION` ou `POS` | Heure, coordonnées, vitesse, cap, lien Google Maps |
| `VITESSE` | Vitesse et cap |
| `ETAT` | Batteries, puissance, ESP, GPS, réseau |
| `AIDE` | Liste des commandes |

Réglages, dans le `.env` à la racine du dépôt (modèle : `.env.example`) :

```bash
nano ~/Hydrovinci_MEBC_SE_26-27/.env
#   SIM_NUMEROS='+33612345678,+33698765432'
#   SIM_PIN=         (vide si la carte SIM n'a pas de code)
sudo systemctl restart tableau-bord
```

Ajouter une zone de carte (avec Internet, par le Wi-Fi) : une ligne dans
`carte/zones.conf` (le fichier explique le format), puis :

```bash
cd ~/Hydrovinci_MEBC_SE_26-27/2026-2027/pi0
sudo apt install -y pngquant         # facultatif : tuiles 3 fois plus legeres
make telecharger_carte
./telecharger_carte --compter        # nombre de tuiles, sans telecharger
./telecharger_carte                  # telecharge seulement ce qui manque
sudo systemctl restart tableau-bord
```

Garder le zoom 16 pour l'eau et les quais : chaque zoom de plus multiplie
le nombre de tuiles par 4.

Vérifier : `journalctl -u tableau-bord -f` doit afficher
`SIM7600 : port de commandes ...`, `SIM7600 pret`, `carte SIM : prete`,
puis `GPS : position trouvee` (dehors, environ 1 minute).

## Station au sol (Tailscale)

La Pi est joignable par Internet sans partage de connexion : Wi-Fi s'il
est là, sinon la 4G du SIM7600 (mode carte réseau USB, interface `usb0`).
[Tailscale](https://tailscale.com) relie la Pi et les PC de l'équipe dans
un réseau privé chiffré (WireGuard), même derrière la 4G.

Installation, une fois (ouvrir le lien affiché avec le compte de l'équipe) :

```bash
cd ~/Hydrovinci_MEBC_SE_26-27/2026-2027/pi0
sudo ./tailscale/installer.sh
```

Au sol : installer Tailscale sur le PC, se connecter au même compte, puis

| | |
|---|---|
| Copie de l'écran du bateau | `http://hydro-mebc/` |
| SSH | `ssh hydro@hydro-mebc` |

- La page est la copie de l'écran du bateau, sans aucune commande. Message
  au pilote, priorité Wi-Fi / 4G et cadence du GPS se règlent dans la
  console du serveur sol. Un message s'affiche 30 s en bandeau, comme un SMS.
- Données : environ 6 Mo par heure avec la page ouverte au sol (les
  tuiles de carte restent en cache un jour), presque rien sinon.
- Revenir au mode USB d'origine du module (sans `usb0`) : envoyer
  `AT+CUSBPIDSWITCH=9001,1,1` sur un port AT libre du SIM7600.

### Wi-Fi ou 4G

En haut de la page : **Internet : Wi-Fi** ou **Internet : 4G**, le lien
qui porte Internet en ce moment (à ne pas confondre avec **SIM 4G ▂▄▆█**,
l'état du module sur le réseau mobile). Au survol : l'état de chaque lien.

Dans la console du serveur sol : **priorité Wi-Fi ou 4G**. Les deux liens restent connectés, seul l'ordre
change, donc tout (Tailscale, station au sol, SMS) marche par l'un comme
par l'autre :

- la Pi teste Internet sur chaque lien toutes les 20 s (~500 octets) ;
- si le lien prioritaire n'a plus Internet (deux tests ratés, ~40 s),
  l'autre prend le relais : **Internet : Wi-Fi (secours)** en orange ;
- il reprend la main dès qu'il remarche (deux tests réussis ; un Wi-Fi
  coupé est retesté toutes les 5 s) ;
- si aucun des deux n'a Internet, le Wi-Fi reste devant ;
- le choix est gardé après un redémarrage.

Priorité 4G : tout le trafic passe par la SIM (forfait), ~6 Mo par heure
avec la page ouverte au sol. Le changement de priorité est autorisé par
une règle posée par `sudo ./kiosque/installer.sh` ; sans elle, la page
affiche « bascule impossible ».

## Tests de robustesse et de performance

| Commande | Ce qu'elle vérifie | Durée |
|---|---|---|
| `make test` | Tests de chaque module (protocole, Kalman, SMS, faux SIM7600, carte) | quelques s |
| `make robustesse` | Des millions d'entrées aléatoires ou piégées (ESP32, SIM7600, SMS, `.env`, URL) : aucun plantage, aucun débordement mémoire (AddressSanitizer, UBSan) | ~1 min |
| `make perf` | Capacité de chaque traitement face au besoin réel, en % d'un cœur | ~5 s |
| `make stress_tableau && ./stress_tableau --pid $(pidof tableau_bord)` | Service lancé : attaque le serveur web pendant 20 s, vérifie que l'écran reçoit toujours ses données et que le serveur répond après | 20 s |

`./test_robustesse 10` fait 10 fois plus d'essais.

Isolement des pannes :
- ESP32 et SIM7600 sont indépendants : l'un absent, débranché ou qui
  envoie n'importe quoi ne gêne pas l'autre.
- Un navigateur lent ou malveillant est déconnecté sans bloquer les
  autres ; au-delà de 16 connexions, les nouvelles sont refusées.
- Si la boucle du serveur se figeait plus de 10 s, systemd le relance
  (chien de garde, `WatchdogSec`) : relancer `sudo ./kiosque/installer.sh`
  une fois pour l'activer.
- À l'écran, chaque panneau est isolé : une erreur dans l'un n'empêche
  pas les autres de se mettre à jour.

## Dépannage

| Symptôme | Que faire |
|---|---|
| Écran noir | Attendre 10 s (nouvel essai automatique), puis `pgrep -a cage` et `sudo systemctl restart getty@tty1` |
| Écran noir alors qu'il est branché | `ls ~/sans-ecran` : si le fichier existe (mode économie), le supprimer avec `rm ~/sans-ecran`. Puis `sudo systemctl restart getty@tty1` |
| Essais sans écran : la Pi chauffe ou rame | `touch ~/sans-ecran` puis `sudo systemctl restart getty@tty1` : sans écran détecté, l'affichage n'est plus lancé (économise un cœur et 150 Mo). **Le retirer avant de remonter l'écran** : `rm ~/sans-ecran` |
| « Serveur injoignable » | `systemctl status tableau-bord`, puis `journalctl -u tableau-bord -b` |
| « ESP32 perdu » | ESP non alimenté, TX/RX inversés, GND non commun. Vérifier avec `./liaison_esp32 --brut` (service arrêté) |
| « UART indisponible » | `ls -l /dev/serial0` doit pointer vers `ttyAMA0`, sinon relancer l'installation |
| Erreurs UART qui montent | `grep disable-bt /boot/firmware/config.txt` doit trouver `dtoverlay=disable-bt` |
| `liaison_esp32` ne reçoit rien | Le service occupe l'UART : `sudo systemctl stop tableau-bord` |
| Vitesse toujours « GPS seul » | L'ESP n'envoie pas l'IMU (panneau Mouvement grisé) : la vitesse reste juste, mais lissée |
| `Permission denied` sur `/dev/serial0` | Se déconnecter puis se reconnecter (groupe `dialout`) |
| Une page modifiée ne s'affiche pas | `sudo systemctl restart tableau-bord`, puis `sudo systemctl restart getty@tty1` |
| « 4G absent » | `ls /dev/serial/by-id/` doit montrer des `usb-SimTech...`. Sinon : voyant PWR du HAT, pogo pins sur leurs pastilles, `dmesg \| tail` |
| « Pas de carte SIM » / « SIM : code PIN » | Carte insérée hors tension ? Code dans `SIM_PIN` du `.env` |
| « Pas de réseau » | Antenne LTE sur `Main`, forfait actif. Le voyant NET doit clignoter 1 fois par seconde |
| Carte en grille, sans plan | Bateau hors des zones de `carte/zones.conf` : ajouter la zone (voir plus haut). `journalctl -u tableau-bord -b \| grep carte` liste les zones lues |
| « Recherche GPS… » qui dure | Antenne GPS sur `GNSS`, à l'extérieur, ciel dégagé (1 min environ) |
| SMS reçus sans effet | Numéro absent de `SIM_NUMEROS` : `journalctl -u tableau-bord \| grep SMS` |
| Tout réparer / réinstaller | `sudo ./kiosque/installer.sh` puis `sudo reboot` (sans risque, peut être relancé) |

## Protéger la carte SD (bateau)

Une coupure d'alimentation brutale peut abîmer la carte SD. Une fois tout
validé, la carte peut passer en lecture seule :

```bash
sudo raspi-config nonint do_overlayfs 0    # activer, puis : sudo reboot
sudo raspi-config nonint do_overlayfs 1    # desactiver (avant une mise a jour), puis : sudo reboot
```

Attention : en lecture seule, la boîte noire écrit en mémoire et tout est
perdu à l'extinction. Avant d'activer ce mode, il faudra lui donner une
partition ou une clé USB à part (`--boite-noire DOSSIER`).
