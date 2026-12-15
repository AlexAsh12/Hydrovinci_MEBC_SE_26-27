# Serveur sol, plan 2 : console d'équipe (2D)

> **Pour les agents :** sous-compétence requise : superpowers:subagent-driven-development
> ou superpowers:executing-plans, tâche par tâche. Les étapes utilisent des cases
> (`- [ ]`) pour le suivi.

**But :** la console d'équipe, joignable par Tailscale seulement, avec
passkey. Elle montre toutes les données du bateau en direct et tout
l'historique (courbes, export, rejeu d'une sortie sur la carte en 2D). Elle
pilote le Direct public, le Suivi permanent, les sorties, les imports, les
messages au pilote et la priorité Wi-Fi / 4G. Elle montre aussi la santé du
serveur et le journal des actions.

**Architecture :**
- Sous-paquet `hydro_serveur/console/` : une application Starlette servie
  par uvicorn sur `127.0.0.1` ; `tailscale serve` la publie en HTTPS sur le
  nom `.ts.net` de la Pi.
- La console **ne modifie jamais** `complet.db` ni `public.db`. Elle lit
  `complet.db` en lecture seule (historique) et passe par les commandes du
  collecteur pour tout changement. Elle reçoit le direct par le canal
  complet du collecteur, et le redonne aux navigateurs.
- Elle a sa propre base, `console.db` : membres, passkeys, invitations,
  sessions, journal, messages au pilote.
- Seule à écrire vers le bateau (`POST /message`, `POST /reseau`).
- Pages en JavaScript sans étape de construction, bibliothèques copiées sur
  la Pi. Le mode 3D viendra au plan 3 : tout ce qui dessine la carte passe
  par un seul module, que la 3D remplacera sans toucher au reste.

**Pile :** Python 3.13+, Starlette, uvicorn, webauthn (py_webauthn), httpx,
sqlite3 ; pages : MapLibre GL, pmtiles, uPlot ; pytest.

**Conception :** `2026-2027/docs/a_faire/serveur_sol.md` (validée et
complétée le 2026-12-15), à lire avec ce plan. Plan 1 :
`serveur_sol_plan_1_donnees.md` (fait).

## Contraintes globales

- **Python :** 3.13 au moins (Pi : 3.13.5 ; PC : 3.14). Le code tourne sous
  Linux et sous Windows ; les tests utilisent des adresses `tcp:`.
- **Dépendances :** ajouts d'exécution `starlette`, `uvicorn`, `webauthn`,
  versions figées (`==`) dans `requirements.txt`. Rien d'autre sans raison
  écrite dans le rapport de tâche.
- **Langue du code :** commentaires, noms et textes en français sans
  accents (les textes affichés dans les pages peuvent avoir des accents,
  écrits en UTF-8). Fichiers UTF-8 sans BOM.
- **Commits :** en français (`feat: ...`, `fix: ...`, `test: ...`),
  terminés par la ligne `Co-Authored-By:` du modèle qui les écrit ;
  fichiers ajoutés par leur chemin, jamais `git add -A`.
- **Écoute :** la console n'écoute que sur `127.0.0.1`. Elle n'est jamais
  exposée sur Internet ; Tailscale Funnel ne la publie jamais.
- **Accès :**
  - toute route `/api/` sauf celles de connexion exige une session ;
  - pas de cookie : jeton de session dans `sessionStorage`, envoyé dans
    l'en-tête `Authorization: Bearer <jeton>` ;
  - jeton tiré au hasard (32 octets), gardé haché (SHA-256) en base ;
    session valable 8 h au plus et 1 h sans activité ;
  - toute requête qui n'est pas `GET` vérifie que l'en-tête `Origin` vaut
    l'origine configurée ;
  - en-tête `Host` limité aux noms configurés.
- **Données :** la console ouvre `complet.db` en lecture seule
  (`base.ouvrir_lecture`) et n'ouvre jamais `public.db`.
- **Bateau :** `POST {bateau}/message` (texte UTF-8 de 300 octets au plus)
  et `POST {bateau}/reseau` (`wifi` ou `4g`), toujours avec l'en-tête
  `X-Hydrovinci: 1`. Rien d'autre n'est envoyé au bateau.
- **Pages :** aucun CDN, aucun service extérieur appelé ; bibliothèques
  dans `hydro_serveur/console/pages/lib/`. Le mode 2D ne charge aucune
  bibliothèque 3D.
- **Tests :** pytest ; toute attente asynchrone bornée par
  `asyncio.wait_for` ; la suite entière passe sous `-W error` sur le PC et
  sur la Pi.

## Points à surveiller

Ce que les tests de chaque tâche n'exercent pas forcément, et qui gênerait
l'équipe :

1. **Page du direct ouverte des heures.** La mémoire ne grossit pas, la
   page se reconnecte après un redémarrage du collecteur ou de la console,
   et les « spectateur » cessent quand plus aucune page n'est ouverte (la
   4G s'arrête alors). Test : tâche 4.
2. **Collecteur arrêté pendant que la console tourne.** L'historique
   répond « base indisponible, réessayer » (le fichier `-shm` disparaît
   quand le collecteur s'arrête proprement), les commandes répondent
   « collecteur injoignable », rien ne plante. Tests : tâches 5 et 6.
3. **Session expirée en cours d'usage.** L'API répond 401 et la page
   renvoie vers la connexion. Test : tâche 3.
4. **Demande d'historique énorme** (toute la saison, beaucoup de champs).
   Le nombre de points rendus est plafonné et la mémoire de la Pi reste
   basse. Test : tâche 6.
5. **Envoi de fichier coupé, doublon ou mauvais fichier.** Un fichier
   partiel n'est jamais importé, le nom est vérifié, la place libre aussi.
   Test : tâche 7.

## Hors de ce plan (plans suivants)

- Vue 3D (console et site public), site public, accès de test par
  Tailscale Funnel, ouverture par Cloudflare Tunnel : plan 3.
- Agrégats précalculés : seulement si la mesure de la tâche 13 montre que
  le calcul à la demande est trop lent.
- Grafana : plan 4.

---

### Tâche 1 : collecteur, Suivi permanent

**Fichiers :**
- Modifier : `hydro_serveur/collecteur.py`
- Test : `tests/test_collecteur.py`

**Interfaces :**
- Nouvelle commande `{"cmd":"suivi_permanent","allume":bool}` → réponse
  `{"suivi_permanent": bool}`.
- La commande `etat` rend en plus `"suivi_permanent": bool`.
- Réglage `suivi_permanent` (`"1"` ou `"0"`) dans `complet.db`, relu par
  `demarrer`.
- Décision de rester connecté :
  `faut_il_rester(reseau, direct_public or suivi_permanent, spectateurs)`.
- Allumer réveille le lien (`lien.reveil.set()`), comme le Direct public.
  Idempotent, comme `direct_public` (règle R15 du plan 1).

- [ ] **Étape 1 : tests qui échouent**
  ```python
  def test_suivi_permanent_garde_la_4g(tmp_path):
      # sim "4g", sondage_s=60 ; apres la 1re deconnexion,
      # {"cmd":"suivi_permanent","allume":true} -> en moins de 1 s connecte True,
      # et toujours True 1 s plus tard sans aucun spectateur
      ...

  def test_suivi_permanent_garde_apres_redemarrage(tmp_path):
      # allume, arreter(), nouveau Collecteur sur le meme dossier :
      # etat -> "suivi_permanent" True
      ...

  def test_suivi_permanent_types(tmp_path):
      # {"allume":"oui"} et {} -> ok False ; etat -> suivi_permanent False
      ...
  ```
- [ ] **Étape 2 :** lancer, attendu : ÉCHEC.
- [ ] **Étape 3 :** écrire le code.
- [ ] **Étape 4 :** toute la suite passe.
- [ ] **Étape 5 : commit** `feat: suivi permanent du bateau, meme en 4G`.

---

### Tâche 2 : squelette de la console

**Fichiers :**
- Modifier : `requirements.txt`, `hydro_serveur/config.py`,
  `serveur.conf.exemple`
- Créer : `hydro_serveur/console/__init__.py`, `console/app.py`,
  `console/base_console.py`, `console/__main__.py`,
  `console/pages/index.html` (page vide pour l'instant)
- Test : `tests/test_console_base.py`, `tests/test_console_app.py`

**Interfaces :**
```python
# config.py
@dataclass(frozen=True)
class ConfigConsole:
    adresse: str              # [console] adresse, defaut "127.0.0.1"
    port: int                 # [console] port, defaut 8081
    origine: str              # [console] origine, ex. "https://rpi-serveur.xxx.ts.net"
    rp_id: str                # [console] rp_id, ex. "rpi-serveur.xxx.ts.net" (ou "localhost")
    hotes: frozenset[str]     # rp_id + "localhost" + "127.0.0.1"
    url_bateau: str           # [bateau] flux sans "/flux", ex. "http://100.117.22.0"
    messages_prets: tuple[str, ...]   # [console] messages_prets, separes par "|"
    seuil_place_mo: int       # [console] seuil_place_mo, defaut 2000
    dossier_console: Path     # <donnees>/console
def charger_console(chemin: Path) -> tuple[Config, ConfigConsole]

# console/base_console.py
def ouvrir(chemin: Path) -> sqlite3.Connection        # WAL, schema cree
def journaliser(conn, membre: str | None, tailscale: str | None,
                action: str, detail: dict) -> int
def journal(conn, avant_id: int | None = None, n: int = 100) -> list[dict]

# console/app.py
def creer_app(cfg: Config, cfgc: ConfigConsole, *,
              maintenant: Callable[[], int] = maintenant_ms,
              demarrer_direct: bool = True) -> Starlette
```
- **Schéma de `console.db`** (les tâches suivantes s'en servent) :
  `membres(id, nom UNIQUE, cree_ms, actif)`,
  `passkeys(id BLOB PK, membre_id, cle_publique BLOB, compteur, cree_ms,
  dernier_ms)`,
  `invitations(code_hache PK, nom, cree_ms, expire_ms, utilise_ms)`,
  `sessions(jeton_hache PK, membre_id, cree_ms, vu_ms, expire_ms)`,
  `journal(id PK, ts, membre, tailscale, action, detail JSON)`,
  `messages(id PK, ts, membre, texte, statut, erreur)`.
- `creer_app` : `TrustedHostMiddleware(hotes)`, fichiers fixes de
  `console/pages/` sur `/`, `GET /api/ping` → `{"ok": true}` sans session
  (sert aux tests et à la supervision locale). Démarrage et arrêt des
  tâches de fond par le `lifespan` de Starlette.
- `python -m hydro_serveur.console --config C` lance uvicorn sur
  `adresse:port` (`proxy_headers` coupé : l'en-tête
  `Tailscale-User-Login` est lu directement).

- [ ] **Étape 1 : tests qui échouent**
  ```python
  def test_charger_console(tmp_path):   # valeurs par defaut, url_bateau tiree de flux,
      ...                               # messages_prets decoupes, hotes contient rp_id
  def test_console_sans_section(tmp_path):   # [console] absente -> defauts, origine requise -> ErreurConfig
      ...
  def test_journal(tmp_path):           # journaliser x3 ; journal() du plus recent au plus ancien ; avant_id pagine
      ...
  def test_ping_et_hote(tmp_path):      # TestClient : /api/ping 200 ; Host "evil.example" -> 400
      ...
  def test_page_servie(tmp_path):       # GET / -> 200, text/html
      ...
  ```
- [ ] **Étape 2 :** lancer, attendu : ÉCHEC.
- [ ] **Étape 3 :** écrire le code (versions figées des trois dépendances).
- [ ] **Étape 4 :** toute la suite passe.
- [ ] **Étape 5 : commit** `feat: squelette de la console d'equipe`.

---

### Tâche 3 : accès par passkey

**Fichiers :**
- Créer : `hydro_serveur/console/acces.py`, `console/invitation.py`
- Modifier : `console/app.py`
- Test : `tests/test_console_acces.py`, `tests/outils_webauthn.py`

**Interfaces :**
```python
# console/acces.py
DUREE_SESSION_MS = 8 * 3600_000
INACTIVITE_MS = 3600_000
DUREE_INVITATION_MS = 24 * 3600_000
DUREE_DEFI_MS = 5 * 60_000
def creer_invitation(conn, nom: str, maintenant: int) -> str     # code lisible, garde hache
def session(conn, jeton: str, maintenant: int) -> dict | None     # {"membre_id","nom"} ; prolonge vu_ms
class Acces:  # defis WebAuthn en memoire, cle -> (defi, expire)
    routes: list[Route]   # voir ci-dessous
def exiger_session(...)   # garde des routes /api/ : 401 {"erreur":"session"} sans jeton valide
def verifier_origine(...) # 403 si methode != GET et Origin != cfgc.origine
```
- Routes (sans session) :
  - `POST /api/acces/inscription/debut` `{code, nom}` → options de
    création (`webauthn.generate_registration_options`, clé résidente
    exigée, vérification de l'utilisateur exigée, ES256 et RS256) et
    `defi_id`.
  - `POST /api/acces/inscription/fin` `{defi_id, reponse}` → vérifie,
    enregistre la passkey, marque l'invitation utilisée → `{jeton}`.
  - `POST /api/acces/connexion/debut` → options sans liste de clés
    (passkey découvrable) et `defi_id`.
  - `POST /api/acces/connexion/fin` `{defi_id, reponse}` → vérifie la
    signature et le compteur → `{jeton}`.
- Routes (avec session) : `POST /api/acces/deconnexion`,
  `POST /api/membres/invitation {nom}` → `{code}` (montré une seule fois),
  `GET /api/membres`, `POST /api/membres/retirer {id}` (désactive le
  membre et ferme ses sessions ; on ne peut pas se retirer soi-même).
- `python -m hydro_serveur.console.invitation --config C --nom N` : crée
  une invitation et affiche le code et l'adresse de la console. C'est la
  première passkey et le secours, lancé en SSH sur la Pi.
- Chaque inscription, connexion, invitation et retrait va au journal avec
  `Tailscale-User-Login` s'il est présent.
- `tests/outils_webauthn.py` : un petit authentificateur logiciel ES256
  (bibliothèque `cryptography`, déjà tirée par `webauthn`) qui fabrique
  une réponse d'inscription (attestation `none`) et une réponse de
  connexion à partir des options du serveur.

- [ ] **Étape 1 : tests qui échouent**
  ```python
  def test_inscription_puis_connexion(tmp_path):
      # invitation -> inscription (authentificateur logiciel) -> jeton ;
      # GET /api/membres avec le jeton -> 200 ; connexion -> nouveau jeton valide
  def test_sans_session_rien(tmp_path):
      # chaque route /api/ (hors acces et ping) sans jeton -> 401
  def test_invitation_usage_unique_et_perimee(tmp_path):
      # meme code deux fois -> 2e refusee ; code apres 24 h (horloge injectee) -> refuse
  def test_origine_etrangere(tmp_path):
      # POST avec Origin "https://evil.example" -> 403, meme avec un jeton valide
  def test_session_expire(tmp_path):
      # 1 h sans activite -> 401 ; activite reguliere mais 8 h passees -> 401
  def test_compteur_qui_recule(tmp_path):
      # reponse de connexion avec un compteur inferieur -> refusee
  def test_membre_retire(tmp_path):
      # retirer B -> ses sessions -> 401, sa passkey ne connecte plus
  def test_defi_unique(tmp_path):
      # rejouer la meme reponse de connexion -> refusee
  ```
- [ ] **Étape 2 :** lancer, attendu : ÉCHEC.
- [ ] **Étape 3 :** écrire le code.
- [ ] **Étape 4 :** toute la suite passe.
- [ ] **Étape 5 : commit** `feat: acces a la console par passkey`.

---

### Tâche 4 : le direct dans la console

**Fichiers :**
- Créer : `hydro_serveur/console/direct.py`
- Modifier : `console/app.py`
- Test : `tests/test_console_direct.py`

**Interfaces :**
```python
PERIODE_SPECTATEUR_S = 10.0
BATTEMENT_S = 15.0
class Direct:
    def __init__(self, adresse_complet: str, adresse_commandes: str,
                 taille_file: int = 1000) -> None
    async def tourner(self) -> None   # jusqu'a annulation
    photo: dict[str, dict]            # dernier evenement par cle (meme cle que local.Canal)
    abonnes: int
async def route_direct(request) -> StreamingResponse   # GET /api/direct (session exigee)
```
- Une seule connexion au canal complet du collecteur, reconnexion avec
  attente croissante (1 s puis jusqu'à 30 s). À chaque reconnexion la
  photo est reprise de ce que le collecteur renvoie.
- `GET /api/direct` : flux `text/event-stream`, d'abord la photo puis le
  direct, une ligne `data: <json>` par événement, un commentaire
  `: battement` toutes les 15 s. Un navigateur trop lent (file pleine) est
  coupé, sans gêner les autres.
- Tant qu'au moins un navigateur suit le direct : commande
  `{"cmd":"spectateur","id":"console"}` toutes les 10 s. Plus aucun
  navigateur : plus de commande (le collecteur oublie la console au bout
  de 30 s et la 4G s'arrête).
- Un événement `{"t":"console","collecteur":bool}` signale aux navigateurs
  la perte ou le retour du canal complet.
- Les pages lisent ce flux avec `fetch` (pas `EventSource`, qui ne sait
  pas envoyer l'en-tête `Authorization`).

- [ ] **Étape 1 : tests qui échouent** (faux collecteur : un
  `local.Canal` et un `local.Commandes` sur `tcp:127.0.0.1:0`)
  ```python
  def test_photo_puis_direct(tmp_path):    # publier 2 evts avant connexion, 1 apres -> recus dans l'ordre
  def test_spectateur_tant_qu_abonne(tmp_path):  # PERIODE_SPECTATEUR_S reduite ; 1 abonne -> >= 2 "spectateur" ;
                                                 # apres deconnexion -> plus aucun
  def test_reprise_apres_collecteur(tmp_path):   # fermer le canal puis le rouvrir -> l'abonne recoit
                                                 # {"t":"console","collecteur":false} puis true puis le direct
  def test_lent_coupe(tmp_path):           # abonne qui ne lit pas + taille_file=5 -> coupe, l'autre recoit tout
  def test_direct_sans_session(tmp_path):  # 401
  def test_memoire_stable(tmp_path):       # 5000 evts, 1 abonne : len(photo) borne au nombre de cles
  ```
- [ ] **Étape 2 :** lancer, attendu : ÉCHEC.
- [ ] **Étape 3 :** écrire le code.
- [ ] **Étape 4 :** toute la suite passe.
- [ ] **Étape 5 : commit** `feat: direct du bateau dans la console`.

---

### Tâche 5 : actions (collecteur et bateau)

**Fichiers :**
- Créer : `hydro_serveur/console/actions.py`
- Modifier : `console/app.py`
- Test : `tests/test_console_actions.py`

**Interfaces :**
- Routes (session exigée ; chaque `POST` va au journal avec le membre et
  `Tailscale-User-Login`) :

  | Route | Vers | Réponse |
  |---|---|---|
  | `GET /api/etat` | commande `etat` | réponse du collecteur |
  | `POST /api/direct_public {allume}` | `direct_public` | idem |
  | `POST /api/suivi_permanent {allume}` | `suivi_permanent` | idem |
  | `GET /api/sorties` | `sorties` | idem |
  | `POST /api/sorties/publier {id, publiee}` | `sortie_publier` | idem |
  | `POST /api/sorties/modifier {id, nom?, debut_ms?, fin_ms?}` | `sortie_modifier` | idem |
  | `GET /api/fichiers` | `fichiers` | idem |
  | `POST /api/fichiers/dater {fichier, debut_ms}` | `dater` | idem |
  | `POST /api/message {texte}` | `POST {bateau}/message` | `{statut}` |
  | `POST /api/reseau {priorite}` | `POST {bateau}/reseau` | `{statut}` |
  | `GET /api/messages` | table `messages` | 100 derniers |
  | `GET /api/messages/prets` | configuration | liste |

- Collecteur injoignable : `503 {"erreur":"collecteur injoignable"}`.
  Réponse `ok: false` du collecteur : `400` avec son `erreur`.
- Message : vide ou plus de 300 octets en UTF-8 → `400` sans rien envoyer.
  Priorité autre que `wifi` / `4g` → `400`. Bateau injoignable (délai
  5 s) → `502` ; le message est gardé dans `messages` avec le statut et
  l'erreur dans tous les cas.

- [ ] **Étape 1 : tests qui échouent** (faux collecteur `local.Commandes`,
  bateau `Simulateur` qui garde `messages` et `priorites`)
  ```python
  def test_message_au_pilote(tmp_path):   # "Rentre au port" -> sim.messages == ["Rentre au port"], statut 200,
                                          # ligne dans messages et dans le journal
  def test_message_300_octets(tmp_path):  # 300 octets -> envoye ; 301 (ou 150 "é") -> 400, rien envoye
  def test_priorite(tmp_path):            # "4g" -> sim.priorites == ["4g"] ; "5g" -> 400
  def test_bateau_injoignable(tmp_path):  # url_bateau sur un port ferme -> 502, message garde avec l'erreur
  def test_commandes_relayees(tmp_path):  # direct_public, suivi_permanent, sorties... -> requete recue par le faux collecteur
  def test_collecteur_injoignable(tmp_path):  # adresse_commandes fermee -> 503
  def test_ecritures_journalisees(tmp_path):  # chaque POST -> une ligne de journal avec le nom du membre
  ```
- [ ] **Étape 2 :** lancer, attendu : ÉCHEC.
- [ ] **Étape 3 :** écrire le code.
- [ ] **Étape 4 :** toute la suite passe.
- [ ] **Étape 5 : commit** `feat: actions de la console vers le collecteur et le bateau`.

---

### Tâche 6 : historique

**Fichiers :**
- Créer : `hydro_serveur/console/historique.py`
- Modifier : `console/app.py`
- Test : `tests/test_console_historique.py`

**Interfaces :**
```python
POINTS_MAX = 5000
PERIODE_MAX_MS = 400 * 24 * 3600_000
def champs() -> list[str]          # "imu.roulis", "gps.vit"... : colonnes numeriques de base.COLONNES
def series(conn, debut_ms: int, fin_ms: int, champs: list[str],
           points: int) -> dict    # {"imu.roulis": {"ts":[...], "min":[...], "moy":[...], "max":[...]}}
def trace(conn, debut_ms: int, fin_ms: int, points: int) -> dict
                                   # {"ts":[...], "lat":[...], "lon":[...], "vit":[...], "cap":[...]}
def exporter_csv(conn, sorte: str, debut_ms: int, fin_ms: int) -> Iterator[str]
```
- `series` : si la période a au plus `points` mesures, valeurs brutes
  (`min` = `moy` = `max`) ; sinon regroupement par tranches de temps égales
  en SQL (`GROUP BY (ts - debut) / pas`), min, moyenne, max. Valeurs NULL
  ignorées. `points` plafonné à `POINTS_MAX`, période à
  `PERIODE_MAX_MS`.
- `trace` : positions GPS avec `fix` ≥ 1, un point sur n pour tenir dans
  `points` (pas de moyenne de positions).
- Routes (session exigée) : `GET /api/champs`,
  `GET /api/series?debut&fin&champs=a,b&points=N`,
  `GET /api/trace?debut&fin&points=N`,
  `GET /api/export.csv?sorte&debut&fin` (réponse en flux, en-tête
  `Content-Disposition`).
- Champ ou sorte inconnus : `400`. Base indisponible (collecteur arrêté,
  `sqlite3.OperationalError` à l'ouverture) : `503 {"erreur":"base
  indisponible, reessayer"}`. Une connexion en lecture seule par requête,
  dans un fil à part (`asyncio.to_thread`), fermée à la fin.

- [ ] **Étape 1 : tests qui échouent** (base remplie par `base.inserer`)
  ```python
  def test_series_brutes(tmp_path):      # 10 imu, points=100 -> 10 valeurs, min == moy == max
  def test_series_regroupees(tmp_path):  # 10 000 imu, points=100 -> <= 100 tranches ; min/max exacts sur une tranche
  def test_trace(tmp_path):              # gps fix 0 exclus ; 1000 points, points=100 -> <= 100, dans l'ordre
  def test_null_ignores(tmp_path):       # roulis NULL -> absent, pas d'erreur
  def test_demande_enorme(tmp_path):     # points=10**9, periode d'un siecle -> plafonnes, reponse bornee
  def test_csv(tmp_path):                # en-tete + lignes, ts en ms et en heure lisible
  def test_champ_inconnu(tmp_path):      # "imu.x" -> 400 ; "bms.cellules" (liste) -> 400
  def test_base_indisponible(tmp_path):  # fichier absent -> 503
  ```
- [ ] **Étape 2 :** lancer, attendu : ÉCHEC.
- [ ] **Étape 3 :** écrire le code.
- [ ] **Étape 4 :** toute la suite passe.
- [ ] **Étape 5 : commit** `feat: historique et export de la console`.

---

### Tâche 7 : imports depuis la console

**Fichiers :**
- Créer : `hydro_serveur/console/imports.py`
- Modifier : `console/app.py`
- Test : `tests/test_console_imports.py`

**Interfaces :**
- `PUT /api/imports/{nom}` (session, `Origin`), corps = le fichier brut
  (`request.stream()`, pas de formulaire) :
  - `nom` doit passer `evenements.NOM_VALIDE` → sinon `400` ;
  - taille au plus 500 Mo (`Content-Length` et compte réel) → sinon `413` ;
  - place libre après écriture au moins `seuil_place_mo` → sinon `507` ;
  - écrit dans `import/.{nom}.part` (fichier caché : le collecteur
    l'ignore), `fsync`, puis renommé en `import/{nom}` ; un fichier du même
    nom déjà présent → `409` ;
  - puis commande `importer` ; réponse = ses `resultats` ;
  - en cas d'erreur ou de coupure, le `.part` est effacé.
- Journal : nom, taille, résultat.

- [ ] **Étape 1 : tests qui échouent** (faux collecteur qui note la
  commande `importer`)
  ```python
  def test_envoi_complet(tmp_path):     # boite synthetique -> fichier dans import/, commande importer recue
  def test_mauvais_nom(tmp_path):       # "photo.jpg", "../x.jsonl" -> 400, rien ecrit
  def test_trop_gros(tmp_path):         # Content-Length 600 Mo -> 413 sans lire le corps
  def test_coupure(tmp_path):           # corps qui leve en cours -> aucun fichier, ni .part ni final
  def test_doublon(tmp_path):           # deux fois le meme nom -> 409 la 2e fois
  def test_place(tmp_path):             # shutil.disk_usage simule presque plein -> 507
  ```
- [ ] **Étape 2 :** lancer, attendu : ÉCHEC.
- [ ] **Étape 3 :** écrire le code.
- [ ] **Étape 4 :** toute la suite passe.
- [ ] **Étape 5 : commit** `feat: envoi des fichiers de la boite noire depuis la console`.

---

### Tâche 8 : santé du serveur et journal

**Fichiers :**
- Créer : `hydro_serveur/console/sante.py`
- Modifier : `console/app.py`
- Test : `tests/test_console_sante.py`

**Interfaces :**
```python
SERVICES = ("hydro-collecteur", "hydro-console")
async def mesurer(cfg: Config, cfgc: ConfigConsole) -> dict
# {"place_libre_mo", "place_totale_mo", "alerte_place": bool,
#  "tailles_mo": {"complet", "public", "console", "boite_noire"},
#  "temperature_c": float | None, "services": {nom: "active" | ... | None}}
```
- Température : `/sys/class/thermal/thermal_zone0/temp` (None ailleurs).
- Services : `systemctl is-active <nom>` par sous-processus, délai 2 s
  (None si `systemctl` n'existe pas, comme sur le PC).
- Tailles : fichiers de base avec leurs `-wal` ; dossier `boite-noire`.
- Routes (session) : `GET /api/sante`,
  `GET /api/journal?avant=ID&n=100` (n plafonné à 500).

- [ ] **Étape 1 : tests qui échouent**
  ```python
  def test_mesures(tmp_path, monkeypatch):  # disk_usage simule : alerte si libre < seuil ; tailles en Mo
  def test_sans_systemctl(tmp_path, monkeypatch):  # services -> None, pas d'erreur
  def test_journal_pagine(tmp_path):        # 250 lignes -> 100, puis avant=... -> suite ; n=10**6 -> 500
  ```
- [ ] **Étape 2 :** lancer, attendu : ÉCHEC.
- [ ] **Étape 3 :** écrire le code.
- [ ] **Étape 4 :** toute la suite passe.
- [ ] **Étape 5 : commit** `feat: sante du serveur et journal dans la console`.

---

### Tâche 9 : bibliothèques des pages et carte de fond

**Téléchargements :** cette tâche télécharge des fichiers (bibliothèques
et extrait de carte). Le contrôleur demande l'accord de l'utilisateur,
avec la liste des fichiers, leur source et leur taille, avant de la
lancer.

**Fichiers :**
- Créer : `hydro_serveur/console/pages/lib/` (MapLibre GL JS et sa
  feuille de style, pmtiles, uPlot et sa feuille de style, polices et
  icônes du fond de carte Protomaps), `pages/lib/VERSIONS.txt` (nom,
  version, source, licence, empreinte SHA-256 de chaque fichier),
  `serveur/carte/zones.conf`, `serveur/carte/preparer_carte.sh`
- Modifier : `console/app.py` (route `/carte/{fichier}` qui sert
  `<donnees>/carte/` avec les requêtes partielles `Range`, que pmtiles
  utilise), `.gitignore` (`*.pmtiles`)
- Test : `tests/test_console_carte.py`

**Ce qu'il faut savoir :**
- Fond de carte : extrait PMTiles (vectoriel, données OpenStreetMap, licence
  ODbL, attribution affichée) tiré du build public de Protomaps par
  `pmtiles extract`, qui ne télécharge que les zones demandées.
- `zones.conf` : Monaco, lac de Côme (tout le lac), Nanterre (essais sur
  la Seine, comme `pi0/carte/zones.conf`), et le monde entier aux petits
  zooms (0 à 6) pour situer.
- `preparer_carte.sh` fabrique `carte.pmtiles` (quelques dizaines de Mo au
  plus) ; il se lance sur le PC ou sur la Pi, puis le fichier est copié
  dans `<donnees>/carte/`. Il n'est jamais dans git.
- Sans `carte.pmtiles`, la console marche quand même : fond uni et trace.

- [ ] **Étape 1 : tests qui échouent**
  ```python
  def test_carte_range(tmp_path):     # fichier de 1 Mo ; Range: bytes=100-199 -> 206, 100 octets exacts
  def test_carte_absente(tmp_path):   # 404 sans erreur
  def test_carte_chemin(tmp_path):    # "/carte/../console.db" -> 404
  ```
- [ ] **Étape 2 :** lancer, attendu : ÉCHEC.
- [ ] **Étape 3 :** écrire la route, `zones.conf` et le script ; avec
  l'accord de l'utilisateur, copier les bibliothèques et faire l'extrait.
- [ ] **Étape 4 :** toute la suite passe ; `VERSIONS.txt` complet.
- [ ] **Étape 5 : commit** `feat: bibliotheques des pages et carte de fond hors ligne`
  (sans le `.pmtiles`).

---

### Tâche 10 : pages, connexion et direct en 2D

**Fichiers :**
- Créer dans `hydro_serveur/console/pages/` : `index.html`,
  `console.css`, `api.js` (appels avec le jeton, lecture du flux par
  `fetch`, retour à la connexion sur 401), `connexion.js` (passkey :
  inscription avec code, connexion), `carte.js` (seul module qui dessine
  la carte : `creerCarte(conteneur)`, `bateau(position, cap)`,
  `trace(points)`, `centrer()` ; la 3D du plan 3 le remplacera),
  `instruments.js`, `courbes.js` (uPlot, fenêtre glissante),
  `direct.js`
- Créer : `hydro_serveur/dev.py`
- Test : `tests/test_dev.py`

**Ce que montre la vue Direct :**
- bandeau de liaison : bateau en ligne ou non, âge du dernier événement,
  Wi-Fi / 4G et signal (`reseau`, `sim`), perte du collecteur ;
- interrupteurs **Direct public** et **Suivi permanent**, bien visibles,
  avec confirmation pour allumer le Direct public ;
- carte 2D : bateau, cap, trace de la sortie en cours ;
- instruments : vitesse (nœuds), cap, roulis, tangage, énergie (tension,
  courant, charge, puissance), températures ;
- courbes au choix sur les dernières minutes ;
- envoi d'un message au pilote (compteur d'octets, messages tout prêts)
  et priorité Wi-Fi / 4G.
- Redessin au plus une fois par image (`requestAnimationFrame`), quel que
  soit le débit du flux.

**`dev.py` (développement sur le PC seulement) :**
`python -m hydro_serveur.dev --fichier <boite> [--vitesse 10]` lance dans
un même processus le bateau simulé, le collecteur et la console avec des
adresses `tcp:` et un dossier de données temporaire. Il crée un membre et
une session, et affiche
`http://localhost:8081/#jeton=<jeton>`. La page range ce jeton dans
`sessionStorage` et l'efface de l'adresse. Rien de cela n'existe dans
l'API de la console : il n'y a aucun moyen d'obtenir un jeton sans
passkey par HTTP.

- [ ] **Étape 1 : test qui échoue**
  ```python
  def test_dev_demarre(tmp_path):   # dev.demarrer(...) -> /api/ping 200, /api/etat avec le jeton affiche -> 200,
                                    # puis arret propre sans avertissement
  ```
- [ ] **Étape 2 :** lancer, attendu : ÉCHEC.
- [ ] **Étape 3 :** écrire `dev.py` et les pages.
- [ ] **Étape 4 :** suite verte ; puis vérification à l'œil par le
  contrôleur dans le navigateur intégré avec `dev.py` et une boîte
  synthétique : le bateau bouge sur la carte, les instruments et les
  courbes suivent, les interrupteurs et le message au pilote marchent,
  un 401 renvoie vers la connexion, la console Firefox/Chrome ne montre
  aucune erreur.
- [ ] **Étape 5 : commit** `feat: pages de la console, connexion et direct en 2D`.

---

### Tâche 11 : historique et rejeu d'une sortie

**Fichiers :**
- Créer dans `console/pages/` : `rejeu.js`, `horloge.js`
- Modifier : `index.html`, `console.css`, `courbes.js`

**Ce que montre la vue Historique :**
- liste des sorties (date, nom, durée, distance, vitesse max, publiée ou
  non) et choix libre d'une période ;
- une seule horloge : lecture, pause, vitesses ×1, ×2, ×5, ×10, ×30, ×60,
  saut à un instant ; la carte (trace entière en pâle, parcours déjà fait
  en plein, bateau à l'instant courant), les instruments et le curseur des
  courbes la suivent ;
- position interpolée entre deux points GPS, attitude entre deux mesures
  `imu` (le cap par le plus court chemin) ;
- courbes de n'importe quels champs sur la période, zoom qui redemande des
  points plus fins au serveur ;
- export CSV de la période.

`horloge.js` contient les fonctions de calcul sans dessin
(`interpoler(ts[], valeurs[], t)`, `interpolerCap(...)`, avance de
l'horloge selon la vitesse), pour qu'elles se vérifient à part.

- [ ] **Étape 1 :** écrire `horloge.js` et une page de vérification
  `pages/verif/horloge.html` qui exécute ses cas (cap 350° → 10° passe
  par 0°, instant hors des mesures, une seule mesure) et affiche OK ou
  les écarts.
- [ ] **Étape 2 :** écrire la vue Historique.
- [ ] **Étape 3 :** suite verte ; vérification à l'œil par le contrôleur
  (`dev.py`, boîte synthétique de plusieurs minutes) : rejeu à ×10, saut,
  zoom des courbes, export CSV ; la page de vérification affiche OK.
- [ ] **Étape 4 : commit** `feat: historique et rejeu des sorties dans la console`.

---

### Tâche 12 : pages d'administration

**Fichiers :**
- Créer dans `console/pages/` : `admin.js`
- Modifier : `index.html`, `console.css`

**Ce que montrent les pages :**
- **Sorties** : publier, retirer, renommer, corriger début et fin.
- **Imports** : envoi d'un ou plusieurs fichiers avec progression, liste
  des archives, datation d'un fichier « à dater ».
- **Messages** : historique (qui, quand, statut du bateau).
- **Membres** : liste, invitation (code montré une seule fois), retrait.
- **Santé** : place libre (alerte sous le seuil), tailles des bases,
  température de la Pi, état des services.
- **Journal** des actions, page par page.

- [ ] **Étape 1 :** écrire les pages.
- [ ] **Étape 2 :** suite verte ; vérification à l'œil par le contrôleur
  avec `dev.py` : chaque action marche et apparaît au journal.
- [ ] **Étape 3 : commit** `feat: pages d'administration de la console`.

---

### Tâche 13 : installation de la console sur la Pi

**Fichiers :**
- Modifier : `installer.sh`, `sauvegarder.sh`,
  `systemd/hydro-sauvegarde.service`, `serveur.conf.exemple`
- Créer : `systemd/hydro-console.service`

**Ce qu'il faut ajouter :**
- Utilisateur système `hydro-console` (sans connexion), dans les groupes
  `hydro-complet` (lecture de `complet.db`), `hydro-commandes` et
  `hydro-import`.
- Dossier `/var/lib/hydro-serveur/console` :
  `hydro-console:hydro-console`, 2750. Dossier `/var/lib/hydro-serveur/carte` :
  `root:root`, 0755.
- Pare-feu, chaîne `sortie` : `hydro-console` ne joint que `lo` et le
  bateau en TCP 80, comme le collecteur.
- `hydro-console.service` : même durcissement que le collecteur,
  `ReadWritePaths=/var/lib/hydro-serveur/console /var/lib/hydro-serveur/import`,
  `ExecStart=... -m hydro_serveur.console --config /etc/hydro-serveur/serveur.conf`.
- `tailscale serve --bg --https=443 http://127.0.0.1:8081`. Si les
  certificats HTTPS ne sont pas activés dans la console d'administration
  Tailscale, l'installateur n'échoue pas : il affiche la marche à suivre.
- `serveur.conf` existant : la section `[console]` est ajoutée si elle
  manque (avec `origine` et `rp_id` tirés de `tailscale status --json`),
  sans toucher au reste.
- Sauvegarde : `console.db` aussi (sept copies tournantes), le service de
  sauvegarde reçoit le groupe `hydro-console`.

**Vérifications sur la Pi** (avec l'utilisateur : `git push` puis
`sudo -v` dans sa session SSH) :
- [ ] **Étape 1 :** `bash -n installer.sh`, suite verte sur le PC et sur
  la Pi sous `-W error`, commit
  `feat: installation de la console sur la Pi serveur`.
- [ ] **Étape 2 :** `git pull` et `sudo ./installer.sh` sur la Pi ;
  `systemctl is-active hydro-console` → `active` ; journal sans trace
  d'erreur.
- [ ] **Étape 3 :** `sudo -u hydro-console curl -m 3 https://example.com`
  → échec ; la console ne lit pas `public.db`
  (`sudo -u hydro-console cat .../public.db` → refusé).
- [ ] **Étape 4 :** l'utilisateur lance la commande d'invitation en SSH,
  ouvre `https://<pi>.<réseau>.ts.net` depuis un appareil Tailscale,
  crée sa passkey et voit la console.
- [ ] **Étape 5 :** essai avec le bateau simulé (comme au plan 1) : le
  direct bouge, Suivi permanent et Direct public répondent, un message au
  simulateur arrive. Mesure : `/api/series` sur 3 h d'`imu` à 10 Hz
  répond en moins de 1 s sur la Pi (sinon, noter pour les agrégats).
  Remise en état et effacement des données d'essai avec l'accord de
  l'utilisateur.
