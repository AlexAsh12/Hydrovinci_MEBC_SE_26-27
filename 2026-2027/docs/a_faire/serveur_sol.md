# À faire : serveur sol (Pi 4)

Statut :
- Conception validée le 2026-12-15, complétée le 2026-12-15 (3D sur le
  site public, console en 2D ou en 3D, ouverture par Cloudflare Tunnel,
  « Suivi permanent »).
- **Plan 1 (socle de données) : fait et installé sur la Pi le 2026-12-15**
  (`serveur_sol_plan_1_donnees.md`) : collecteur, bases, import de la
  boîte noire, sorties, filtre public, sauvegarde.
- **Plan 2 (console d'équipe) : fait et installé sur la Pi**
  (`serveur_sol_plan_2_console.md`).
- **Plan 3 (3D et site public) : fait et installé sur la Pi le 2026-12-16**,
  visible par Tailscale seulement (`serveur_sol_plan_3_3d_public.md`). Le
  modèle 3D est provisoire ; le tunnel Cloudflare est préparé, pas activé.
- **Plan 4 (Grafana) : écrit et essayé sur la Pi le 2026-12-17**, à installer
  (`sudo ./grafana.sh`).
- **Reste** : ouvrir le site sur le domaine (`serveur/INSTALLATION.md`,
  partie 5, dès qu'un accès au compte Cloudflare du domaine est disponible)
  et le modèle 3D final.
- Branche : `saison-2026-2027-serveur`.

## Étapes

| Plan | Contenu | État |
|---|---|---|
| 1 | Collecteur, `complet.db` et `public.db`, import de la boîte noire, sorties, filtre public, bateau simulé, installation, sauvegarde | fait |
| 2 | Console d'équipe en 2D : accès Tailscale + passkey, direct (carte, instruments, courbes), historique et rejeu des sorties, messages au pilote, priorité Wi-Fi / 4G, Direct public, Suivi permanent, sorties, imports, santé du serveur, journal | fait |
| 3 | Vue 3D (commune à la console et au site public), site public en direct, accès de test puis ouverture par Cloudflare Tunnel | fait, pas encore ouvert sur Internet |
| 4 | Grafana | fait, à installer |

## Méthode de travail

- Chaque plan découpe le travail en tâches courtes, chacune testée
  (pytest, tests écrits d'abord) et relue avant la suivante, puis une
  relecture de toute la branche avant l'installation.
- Tout tourne d'abord sur le PC (Windows) avec le bateau simulé, puis la
  suite de tests est relancée sur la Pi (Linux) avant d'installer.
- Installation et mises à jour : `git pull` puis `sudo ./installer.sh`
  sur la Pi (le script peut être relancé sans risque).
- Rien ne change côté bateau : le serveur se sert de ce que le bateau
  fournit déjà.

## Pourquoi

Aujourd'hui, les données du bateau se voient de deux façons. La page de
l'écran du pilote est ouverte depuis le sol par Tailscale
(`http://hydro-mebc/`). La boîte noire est rapatriée sur un PC
(`ground/boite_noire.py`), puis tracée en courbes (`ground/analyse.py`).
Il n'y a aucun historique partagé dans l'équipe et aucune vue pour le public.

Le serveur sol, sur une Raspberry Pi 4, réunit tout ce que le bateau envoie,
le garde toute la saison et le montre de deux façons :

- **Un site public** pour faire suivre le bateau (supporters, sponsors,
  jury). Il sert le prix Communication et les Tech Talks, qui pèsent avec les
  courses dans le titre de champion.
- **Une console d'équipe** pour le stratège et l'équipe : toutes les données,
  les messages au pilote, le rejeu des sorties et des courses.

Le développement se fait d'abord sans rien ouvrir sur Internet (accès par
Tailscale seulement). L'ouverture du site public sur le nom de domaine de
l'équipe (enregistré chez OVH) est la dernière étape du plan 3. La console
ne sera jamais ouverte sur Internet : elle reste joignable par Tailscale
seulement.

## Objectifs

1. **Collecter**
   - le flux en direct du bateau quand il est en ligne ;
   - les fichiers de la boîte noire, qui font référence : heure exacte, pas
     de trou dû à la 4G.
2. **Garder** tout l'historique de la saison, consultable par période.
3. **Site public**
   - en direct, seulement quand l'équipe a allumé le « Direct public » :
     le bateau en 3D sur la carte, en temps réel, avec sa position, sa
     trace, sa vitesse, son cap, son roulis et son tangage ; un bouton
     passe en 2D pour les téléphones peu puissants ;
   - **température des batteries** dans un petit panneau fermé par défaut,
     qu'on ouvre et qu'on ferme ;
   - rejeu des sorties que l'équipe a publiées.
4. **Console d'équipe**, joignable par Tailscale seulement :
   - toutes les données, en direct et en rejeu, et des courbes de n'importe
     quel champ ;
   - deux modes d'affichage : 2D (léger, pour un appareil modeste ou quand
     l'aspect importe peu) et 3D ;
   - tout l'historique de la saison : on rejoue une sortie et son parcours
     comme si on y était ;
   - interrupteur « Suivi permanent » (voir le collecteur) ;
   - messages au pilote ;
   - interrupteur « Direct public » et publication des sorties ;
   - priorité Wi-Fi / 4G du bateau ;
   - import des fichiers de la boîte noire ;
   - état de la liaison et journal des actions.
5. **Rejeu** : une seule barre de temps (lecture, pause, vitesse, saut à un
   instant) fait avancer ensemble la carte, la 3D, les courbes et les
   instruments. Le direct, c'est la même barre calée sur « maintenant ».
6. **3D** : le bateau qui navigue, avec son cap, son roulis et son tangage,
   dans les eaux des courses (Monaco, lac de Côme).
7. **Grafana** pour l'équipe, en plus : tableaux libres sur la même base.

## Non-objectifs

- Remplacer l'écran du pilote ou l'enregistreur officiel NEMO.
- Agir sur le bateau au-delà de ce qui existe déjà : message au pilote et
  priorité Wi-Fi / 4G. Rien n'atteint l'ESP32.
- Modifier quoi que ce soit côté bateau (`tableau_bord`, règles Tailscale).
- Ouvrir sur Internet autre chose que le site public.
- Comptes ou connexion pour le public.
- Application mobile (le site doit cependant être lisible sur téléphone).

## Anti-objectifs (échec même si « ça marche »)

- Le site public laisse voir une donnée d'énergie (charge, tension, courant,
  puissance, cellules, capacité restante) ou permet d'agir sur le bateau.
- Le site public montre le bateau en dehors des moments choisis par
  l'équipe : à l'atelier, sur la route, chez quelqu'un.
- Le serveur gêne le bateau : il consomme le forfait 4G pour rien, ouvre
  plusieurs connexions au bateau ou prend les places de l'écran (16 clients
  au plus côté bateau).
- Un fichier de la boîte noire est perdu ou modifié à l'import.
- La carte SD se remplit ou s'use, et le serveur tombe en silence pendant
  une course.
- La console est joignable depuis Internet.

## Contraintes

### Matériel et système

- Raspberry Pi 4, 4 Go de RAM, carte SD de 32 Go (un SSD USB viendra
  peut-être : il faudra alors changer l'ordre de démarrage, aujourd'hui
  `BOOT_ORDER=0x1`, carte SD seulement). Wi-Fi à la maison.
- Raspberry Pi OS Lite 64 bits (Debian 13 Trixie), Python 3.13.
- `serveur/installer.sh` a déjà mis en place :
  - le SSH par clé ;
  - le pare-feu nftables, table `inet hydrovinci` : depuis le réseau local,
    seuls SSH et mDNS passent ; depuis Tailscale, tout passe ;
  - Tailscale avec `--accept-dns=false`. La Pi n'utilise donc pas les noms
    Tailscale : le bateau est désigné par son adresse Tailscale
    (`100.117.22.0` aujourd'hui) dans la configuration.
- `sudo` demande un mot de passe.

### Ce que le bateau fournit (rien ne change de ce côté)

- **Flux en direct** : `GET http://<bateau>/flux` (Server-Sent Events, servi
  par `tailscale serve` sur le port 80 du bateau).
  - Une ligne `data: <json>` par événement, champ `"t"` pour la sorte ;
    formats dans `pi0/src/tableau_bord.c` et `shared/PROTOCOLE_UART.md`.
  - **Pas d'heure dans les événements du flux** : le serveur les date à la
    réception.
  - À la connexion, le bateau renvoie d'un bloc le dernier événement de
    chaque sorte (`derniers[]`). Ces événements ne sont pas datés et peuvent
    être anciens.
  - `retry: 1000`.
  - 16 clients au plus côté bateau, écran compris.
- **Message au pilote** : `POST /message`, en-tête `X-Hydrovinci`
  obligatoire (sinon 403), corps = texte UTF-8 de 300 octets au plus.
- **Priorité réseau** : `POST /reseau`, même en-tête, corps `wifi` ou `4g`.
- **Boîte noire**
  - Fichiers : `/var/lib/boite-noire/boite_NNNNNN_AAAAMMJJ-HHMMSS.jsonl`,
    compressés en `.jsonl.gz` une fois terminés.
  - Un événement JSON par ligne avec `ts` (heure de la Pi en ms, fausse tant
    que l'horloge n'est pas synchronisée) et `up` (ms depuis le démarrage,
    toujours fiable).
  - Le recalage de l'heure existe déjà dans `ground/analyse.py`
    (`decalage_horloge`, `sessions`) ; voir `pi0/src/boite_noire.h`.
- **Températures des batteries**
  - Les trames BMS donnent `temps[]` en 0,1 °C (`bms`, `id` 1 ou 2).
  - Les sondes DS18B20 donnent `temp.sondes[]` : `rom`, `c` en 0,01 °C, et
    `nom` s'il est donné dans `sondes.conf`.
  - Aucune sonde n'est encore marquée « batterie » (voir
    `reglement_logiciel.md` §2).

### Volume

- Mesuré au banc, sans BMS ni GPS : environ 2 Ko/s, soit 7 Mo/h bruts et
  1 Mo/h compressés.
- Pour la saison : quelques Go au plus en base. On peut tout garder.

### Sécurité et dépôt

- Aucun secret dans git (comme `.env` : un fichier modèle versionné, les
  vraies valeurs hors dépôt).
- Le site public ne lit que des données qu'il a le droit de montrer : le
  filtrage se fait avant qu'elles lui parviennent.
- Tailscale formule Personal : 6 utilisateurs, usage non commercial.

### Ouverture plus tard

Ce qu'il faut respecter dès maintenant pour que l'ouverture sur un nom de
domaine ne demande pas de tout refaire :

- Le site public marche derrière un relais : pas d'adresse absolue codée en
  dur, adresse du visiteur lue dans l'en-tête du relais pour limiter les
  abus.
- Les flux en direct envoient un battement au moins toutes les 25 s (les
  relais coupent les connexions muettes).
- Les fichiers statiques peuvent être mis en cache.
- **Moyen d'ouverture retenu : Cloudflare Tunnel** (formule gratuite). La
  Pi ouvre elle-même une connexion sortante vers Cloudflare : aucun port
  ouvert sur la box, adresse IP du lieu cachée, HTTPS et protection contre
  les attaques fournis, fichiers fixes mis en cache.
  - Le domaine reste enregistré chez OVH, mais son DNS doit être géré par
    Cloudflare. Vérifié le 2026-12-17 : c'est déjà le cas de
    `hydrovinci.fr`. Il n'y a donc rien à changer chez OVH ; il faut un
    accès au compte Cloudflare qui gère ce domaine.
  - Le site prend une adresse à part (par exemple `direct.hydrovinci.fr`) :
    le site actuel de l'équipe et son courriel ne sont pas touchés.
  - Marche à suivre : `serveur/INSTALLATION.md`, partie 5.
  - Une simple « redirection » OVH ne suffit pas : elle renvoie le
    navigateur vers une autre adresse, elle n'héberge rien et ne passe pas
    la connexion en direct.
  - Plan B si le DNS doit rester chez OVH : enregistrement A (DynHost si
    l'adresse de la box change) vers la box, port 443 redirigé vers la Pi,
    certificat Let's Encrypt. Cela ouvre un port sur le réseau du lieu et
    montre son adresse, et ne marche pas derrière une box 4G ou un
    opérateur qui partage les adresses (CGNAT).
- **Accès de test avant le nom de domaine**
  - Équipe : le site public et la console sont joignables par Tailscale
    dès qu'ils sont installés.
  - Personnes hors de l'équipe : Tailscale Funnel peut montrer le site
    public seul sur une adresse publique `https://<pi>.<réseau>.ts.net`
    (port 8443), sans domaine ni port ouvert, le temps des essais. À
    couper une fois le tunnel en place.

## Approches étudiées

1. **Site sur mesure (retenue)**
   - Python sur la Pi, base SQLite, pages web avec carte, courbes et 3D.
   - Le public et la console sont deux programmes séparés sur le même code.
   - Avantages : le site voulu, exactement ; rejeu calé sur la 3D ; léger
     pour la Pi ; sûr à ouvrir.
   - Inconvénient : le plus de travail.
2. **Tout dans Grafana**
   - Courbes et carte GPS vite obtenues.
   - Mais son mode public est limité et plus dur à sécuriser sur Internet ;
     le rejeu calé sur la 3D est hors de portée ; l'aspect est imposé.
3. **Rerun** (outil d'analyse de données de robotique)
   - Carte, 3D et courbes sur une même barre de temps, presque sans coder.
   - Mais c'est un outil d'ingénieur, pas un site public, et le direct est
     moins naturel.

**Retenu : 1, avec Grafana en plus pour l'équipe** (Tailscale seulement,
même base). Grafana donne les tableaux libres, le site va plus loin : rejeu,
3D, public.

## Ce qui est décidé

### Trois programmes, trois utilisateurs système

Chaque programme est un service systemd qui redémarre tout seul s'il
tombe. Chacun tourne sous son propre utilisateur sans connexion possible.

**`collecteur`**, seul à lire le bateau :

- **Direct**
  - Une seule connexion à `/flux`, reconnexion avec attente croissante
    (1 s puis jusqu'à 30 s).
  - Chaque événement est daté à la réception (horloge de la Pi 4,
    synchronisée).
  - Le bloc `derniers[]` envoyé à la connexion sert à afficher l'état
    courant, mais n'est pas enregistré comme une mesure datée.
  - Écriture en base groupée (au plus toutes les 2 s).
  - **Quand se connecter**, pour ménager le forfait 4G : le serveur ne peut
    pas faire envoyer moins au bateau, il peut seulement choisir quand se
    connecter. L'événement `reseau` du bloc de connexion dit si le bateau
    est en Wi-Fi ou en 4G.
    - Bateau en Wi-Fi : connecté en permanence.
    - Bateau en 4G : connecté seulement si le Direct public est allumé,
      si un membre de l'équipe a la console ouverte en direct, ou si
      l'interrupteur **« Suivi permanent »** de la console est allumé
      (temps réel et enregistrement continus pendant une séance ou une
      course, au prix du forfait). Comme le Direct public, son état est
      gardé quand le serveur redémarre ; il est éteint par défaut.
    - Sinon, une courte connexion toutes les 5 min pour lire le bloc de
      connexion (état de la liaison, dernière position), puis
      déconnexion.
- **Import de la boîte noire**
  - Fichiers `.jsonl` ou `.jsonl.gz` déposés dans un dossier d'import (par
    SSH depuis le PC) ou envoyés depuis la console.
  - Heure recalée comme dans `ground/analyse.py`.
  - Fichier dont l'heure n'a jamais été synchronisée (`decalage_horloge`
    ne trouve rien) : archivé, puis la console demande sa date à l'import,
    préremplie avec l'heure GPS quand elle existe. Il reste hors de la barre
    de temps tant qu'il n'est pas daté. *(choix par défaut)*
  - Fichier archivé tel quel dans `/var/lib/hydro-serveur/boite-noire/`,
    jamais modifié ; il fait référence. La base doit pouvoir être
    reconstruite à partir de ces archives.
  - Ré-importer un fichier ne crée pas de doublons.
- **Recouvrement** : sur une période couverte par la boîte noire, ses
  données remplacent celles du direct. La règle ne s'applique qu'aux
  fichiers dont l'heure est sûre, synchronisée ou datée à la main ; un
  fichier mal daté ne peut donc pas effacer le direct d'un autre jour.
- **Rediffusion locale**
  - Il repasse les événements aux deux autres programmes par des sockets
    locaux.
  - Côté public, une liste blanche de sortes et de champs, appliquée dans
    le collecteur : le programme public ne reçoit jamais de donnée
    d'énergie. Il ne reçoit rien non plus quand le Direct public est
    éteint.

**`public`**, site grand public :

- Écoute seulement en local (127.0.0.1).
- Lit une base à part, `public.db`, que le collecteur remplit avec les
  seuls champs autorisés. Il n'a pas le droit de lire la base complète
  (droits des fichiers).
- N'a aucun droit d'écriture.
- Le pare-feu l'empêche de sortir de la Pi (règle `meta skuid`).
- Pas de cookie, pas de traceur, pas de service extérieur appelé par la
  page.

**`console`**, console d'équipe :

- Écoute seulement en local.
- Lit la base complète, `complet.db`, et reçoit tous les événements.
- Seul programme qui écrit vers le bateau (`/message`, `/reseau`) et qui
  déclenche les imports.
- Le pare-feu ne le laisse sortir que vers l'adresse Tailscale du bateau.
  Le collecteur, lui, ne peut joindre que cette même adresse.

### Base de données

- SQLite en mode WAL : `complet.db` et `public.db`.
- Heures en ms UTC.
- Chaque ligne garde sa source (`direct` ou `boite`) et sa sortie (session).
- Tables typées pour les mesures fréquentes (`imu`, `mouv`, `vitesse`,
  `gps`, `bms`, `temp`, `power`) ; une table générique (sorte + JSON brut)
  pour le reste, pour que rien ne se perde. Les sortes inconnues ou
  nouvelles vont aussi dans la table générique.
- Agrégats précalculés (par exemple 1 s et 10 s : min, max, moyenne) pour
  que les courbes sur plusieurs heures restent rapides.

### Direct public et sorties

- **Interrupteur « Direct public »**
  - Dans la console, éteint par défaut. Son état est gardé quand le
    serveur redémarre.
  - Allumé : le collecteur copie en direct les champs autorisés dans
    `public.db` et vers le programme public.
  - Éteint : rien du direct n'entre dans `public.db`, et le site affiche
    « pas de sortie en cours ».
  - Pas de retard en course.
- **Sortie** : une période où le bateau avance (vitesse GPS au-dessus
  d'environ 1 nœud). Elle se coupe quand il reste immobile ou sans données
  plus de 15 min, que la Pi du bateau ait redémarré ou non. Elle est
  détectée automatiquement, et l'équipe peut la renommer et corriger son
  début et sa fin. *(choix par défaut)*
- **Publication**
  - Le rejeu public ne montre que les sorties publiées, une par une,
    depuis la console.
  - Publier une sortie copie ses champs autorisés dans `public.db` ; la
    retirer les efface.
  - Ce qui a été montré en Direct public devient une sortie publiée, que
    l'équipe peut retirer ensuite. *(choix par défaut)*
- L'état de publication, les noms des sorties et les dates saisies à la
  main ne sont pas dans les archives de la boîte noire. Ils sont donc
  compris dans la sauvegarde.

### Site public

- **Carte** : MapLibre GL, fond OpenStreetMap servi par la Pi elle-même
  (extrait PMTiles des zones de course et des zones d'essai, petit niveau
  de zoom pour le reste du monde). Aucune clé d'API pour la 2D.
- **En direct**, quand le Direct public est allumé :
  - position, trace de la sortie, vitesse (nœuds), cap, roulis et tangage ;
  - bandeau d'état : « en direct », « liaison perdue depuis … » (direct
    allumé mais bateau muet) ou « pas de sortie en cours ».
- **Panneau batteries** : petit, fermé par défaut, ouvert et fermé d'un
  clic. Il montre la température de chaque batterie et la plus haute.
  Sources :
  - BMS `temps[]` ;
  - sondes désignées comme batteries dans la configuration du serveur
    (liste d'adresses `rom`, ou nom qui commence par « Batterie »).
- **Vue 3D par défaut** : le bateau sur la carte en relief, en temps
  réel (voir plus bas). Un bouton passe en 2D (même carte vue de dessus,
  sans relief) pour les téléphones peu puissants ; le choix est retenu par
  le navigateur.
- **Flux allégé** : le programme public n'envoie aux visiteurs que les
  champs utiles à la vue, au plus quelques fois par seconde, et un
  battement toutes les 25 s ; beaucoup de spectateurs tiennent ainsi dans
  le débit montant du lieu.
- **Rejeu** : liste des sorties publiées (date, lieu, durée, distance,
  vitesse max), puis la barre de temps commune.
- Français d'abord, textes regroupés pour ajouter l'anglais ensuite.
- Lisible sur téléphone.

### Console d'équipe

- **Direct et rejeu** de tous les champs, courbes au choix (plusieurs
  panneaux, zoom, export CSV).
- **Deux modes d'affichage**, au choix de chacun :
  - **2D** : carte vue de dessus, trace, instruments et courbes. Léger
    pour l'appareil qui l'affiche (la Pi, elle, envoie les mêmes données
    dans les deux modes).
  - **3D** : la même vue 3D que le site public, avec toutes les données
    autour.
- **Rejeu d'une sortie** : choisir une sortie (ou une période) dans
  l'historique, puis la rejouer sur la barre de temps : le parcours se
  dessine sur la carte, instruments et courbes suivent.
- **Suivi permanent** : l'interrupteur, à côté du Direct public, avec
  l'état de la connexion au bateau (voir le collecteur).
- **Liaison** : bateau en ligne ou non, âge du dernier événement,
  Wi-Fi / 4G et signal (événements `reseau`, `sim`), alertes.
- **Messages au pilote**
  - Saisie avec compteur des 300 octets.
  - Messages tout prêts configurables (boutons).
  - Historique : qui, quand, réponse du bateau.
- **Priorité Wi-Fi / 4G** du bateau.
- **Direct public** : l'interrupteur, bien visible, et la liste des
  sorties à publier, renommer, corriger ou retirer.
- **Imports** : envoi de fichiers, suivi, liste des archives.
- **Santé du serveur** : place libre, taille des bases, température de la
  Pi, état des trois programmes.
- **Journal des actions** : messages, priorité, imports, connexions, avec
  la personne et l'heure.
- Lien vers Grafana.

### Accès à la console

- Joignable seulement par Tailscale, en HTTPS sur le nom `.ts.net` de la Pi
  (`tailscale serve`). Il faut activer les certificats HTTPS dans la
  console Tailscale ; le nom de la machine apparaît alors dans les
  registres publics de certificats.
- En plus, **passkey** (WebAuthn, `py_webauthn`) pour chaque membre de
  l'équipe.
- **Pas de cookie.** En développement, le site public et la console
  partagent le même nom sur des ports différents, et les cookies ignorent
  le port. Le jeton de session est donc gardé dans `sessionStorage` et
  envoyé dans un en-tête. Les requêtes qui écrivent vérifient l'en-tête
  `Origin`. Les sessions sont courtes.
- **Première passkey et secours** : un code à usage unique créé par une
  commande sur la Pi, en SSH. Les membres suivants sont invités depuis la
  console.
- L'identité Tailscale (`Tailscale-User-Login`, ajouté par
  `tailscale serve`) va dans le journal des actions.

### Rejeu

- Le serveur renvoie les données d'une période à une résolution adaptée
  au zoom : brutes sur une courte période, agrégats sur une longue.
- Dans la page, une seule horloge (×1, ×2, ×5, ×10, ×30, ×60) ; carte,
  3D, courbes et instruments suivent cette horloge.
- La position est interpolée entre deux points GPS, l'attitude entre deux
  mesures `imu`.

### 3D

- Le bateau : un modèle glTF simple du catamaran Energy Class (coque
  standard). Orientation tirée de `imu` (cap, roulis, tangage en 0,01°),
  position tirée du GPS.
- **Calculée dans le navigateur** de celui qui regarde : la Pi n'envoie que
  quelques nombres par seconde. La 3D ne coûte donc presque rien à la Pi ;
  le mode 2D sert à soulager l'appareil du spectateur.
- **Décor servi par la Pi, sans clé ni service extérieur** *(choix par
  défaut)* :
  - MapLibre GL en vue inclinée, avec le relief (extrait d'un modèle
    numérique de terrain libre, limité aux zones de course et d'essai :
    Monaco, lac de Côme, zone d'essai habituelle) et les bâtiments
    OpenStreetMap en volume là où l'extrait les contient ;
  - le modèle du bateau posé sur la carte par une couche three.js ;
  - même moteur pour la 2D (vue de dessus, relief coupé) : un seul code
    pour les deux modes.
- Plus tard, si l'équipe veut un décor photoréaliste (Google Maps 3D ou
  CesiumJS), il pourra venir en option ; il appellerait alors un service
  extérieur, signalé sur la page.

### Grafana

- Grafana OSS depuis son dépôt officiel, en écoute locale.
- Joignable par Tailscale seulement (`tailscale serve`, port 8444). Pas de
  mot de passe : l'identité vient de Tailscale.
- Extension SQLite (`frser-sqlite-datasource`) en lecture seule sur
  `complet.db`.
- Tableaux fournis avec le code (énergie, attitude, températures, liaison).
- Accès anonyme coupé.

### Code et exploitation

- **Code** : dans `2026-2027/serveur/`, en Python 3.13.
  - Serveur web asynchrone : Starlette et uvicorn.
  - Dépendances figées dans un environnement virtuel, dans
    `/opt/hydro-serveur`.
- **Pages** : JavaScript sans étape de construction, comme les pages de
  l'écran du bateau.
  - Bibliothèques (MapLibre, uPlot pour les courbes, three.js pour le
    bateau en 3D) copiées sur la Pi, aucun CDN.
- **Installation** : `installer.sh` est complété pour installer les
  services, les utilisateurs, les droits et les règles de pare-feu par
  utilisateur. Il doit pouvoir être relancé sans risque.
- **Emplacements**
  - Configuration : `/etc/hydro-serveur/serveur.conf` (adresse du bateau,
    sondes des batteries, ports, messages tout prêts), avec un modèle
    versionné.
  - Secrets hors dépôt.
  - Données : `/var/lib/hydro-serveur/`.
- **Carte SD**
  - Écritures groupées.
  - Les journaux sont déjà limités à 200 Mo.
  - Le serveur prévient dans la console quand la place libre passe sous un
    seuil.
- **Alertes** : dans la console seulement. Pas d'alerte poussée vers les
  téléphones ni de surveillance extérieure dans ce projet : il faudrait
  un service extérieur, des secrets et une sortie de plus dans le
  pare-feu. À revoir avant la saison des courses. *(choix par défaut)*
- **Sauvegarde** : chaque nuit à 3 h 30, copie cohérente des bases
  (`VACUUM INTO`, qui n'est pas relancé sans fin par les écritures du
  collecteur), avec la publication des sorties et leurs noms : deux
  copies tournantes de `complet.db` (pour ne pas remplir la carte SD),
  sept de `public.db`, et rien n'est copié s'il ne reste pas deux fois la
  taille de la base en place libre. Les
  archives de la boîte noire sont la seule donnée irremplaçable : il en
  faut une copie hors de la Pi (le PC la garde déjà via
  `ground/boite_noire.py`).
- **Développement sans le bateau**
  - Un **bateau simulé** rejoue un fichier de la boîte noire sous forme de
    flux `/flux`, à vitesse réelle ou accélérée : il sert à développer et
    tester le direct.
  - Tout doit aussi tourner sur le PC (Windows) avec les enregistrements
    de `C:\Hydrovinci_donnees\boite-noire`.
- **Tests (pytest)**
  - lecture du flux et des fichiers, y compris lignes abîmées ;
  - recalage de l'heure ;
  - absence de doublons, recouvrement direct / boîte noire ;
  - **filtre public** : aucun champ d'énergie ne passe ;
  - **Direct public** : rien n'entre dans `public.db` quand il est éteint,
    hors sorties publiées ; retirer une sortie l'efface de `public.db` ;
  - choix de la connexion au bateau selon Wi-Fi / 4G, la présence d'un
    spectateur et le Suivi permanent ;
  - accès à la console : sans passkey, rien ; `Origin` étrangère refusée ;
  - longueur des messages au pilote.

## Laissé au constructeur

- Le schéma exact des tables, les niveaux d'agrégats, les routes de l'API,
  les numéros de port.
- La disposition des pages, dans le respect des contenus ci-dessus.
- L'ordre des étapes : voir le tableau « Étapes » en tête du document.
- Le modèle 3D du bateau.
