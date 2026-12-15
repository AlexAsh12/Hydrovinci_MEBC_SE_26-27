# Serveur sol, plan 1 : socle de données

> **Pour les agents :** sous-compétence requise : superpowers:subagent-driven-development
> ou superpowers:executing-plans, tâche par tâche. Les étapes utilisent des cases
> (`- [ ]`) pour le suivi.

**But :** le collecteur qui lit le bateau (direct et boîte noire), remplit
`complet.db` et `public.db`, gère le Direct public et les sorties, et
rediffuse en local. S'y ajoutent un bateau simulé et l'installation sur la
Pi.

**Architecture :**
- Paquet Python `hydro_serveur` dans `2026-2027/serveur/`.
- Un seul processus asyncio, le collecteur, est le seul à écrire dans les
  deux bases SQLite.
- Il parle aux futurs programmes `console` et `public` par trois sockets
  locaux : flux complet, flux public et commandes. Les messages sont en
  JSON, une ligne par message.
- Les calculs (lecture, heure, sorties, filtre public) sont des fonctions
  pures, testées seules.

**Pile :** Python 3.13+, asyncio, sqlite3 (WAL), httpx, tzdata ; pytest.

**Conception :** `2026-2027/docs/a_faire/serveur_sol.md` (validée), à lire
avec ce plan.

## Contraintes globales

- **Python :** 3.13 au moins (Pi : 3.13.5 ; PC : 3.14).
- **Systèmes :** le code tourne sous Linux et sous Windows. Les adresses
  `unix:` ne marchent que sous Linux ; les tests utilisent `tcp:`.
- **Dépendances :** d'exécution `httpx` et `tzdata`, de développement
  `pytest`. Versions figées (`==`) dans `requirements.txt` et
  `requirements-dev.txt`.
- **Langue du code :** commentaires, noms et textes en français sans
  accents, comme `pi0/` et `ground/`.
- **Commits :**
  - en français (`feat: ...`, `test: ...`, `fix: ...`), terminés par la
    ligne `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` ;
  - fichiers ajoutés par leur chemin, jamais `git add -A`.
- **Heures :** entiers en ms UTC partout. `Europe/Paris` ne sert qu'aux
  noms affichés.
- **Bateau :** aucune écriture vers le bateau dans ce plan. Seul le bateau
  simulé reçoit des POST.
- **Archive :** un fichier archivé n'est jamais modifié ni effacé.
- **Énergie :** aucun de ces champs ne sort côté public : `soc`, `tension`,
  `courant`, `restant`, `cellules`, `mv`, `ma`, `mw`, ni les sortes `bms`
  et `power` telles quelles. Les températures BMS sortent seulement
  transformées en événement `batteries`.
- **Écriture :** le collecteur est le seul à écrire dans `complet.db` et
  `public.db`.
- **Secrets :** aucun dans git. Le vrai `serveur.conf` reste hors dépôt ;
  `serveur.conf.exemple` est versionné.
- **Tests :** depuis `2026-2027/serveur`, environnement virtuel activé :
  `python -m pytest ...`. Sous Windows, activer avec
  `.venv\Scripts\activate` ; sous Linux, `source .venv/bin/activate`.

## Points à surveiller

Situations que la conception implique sans les détailler. Chacune a son
test dans la tâche indiquée.

1. **Fichier `.jsonl.gz` tronqué** par une coupure de courant : l'import
   garde les lignes lisibles, archive le fichier et ne plante pas.
   → tâche 2, `test_lire_fichier_gz_tronque`.
2. **Horloge du bateau synchronisée au milieu d'un fichier** : toutes les
   lignes, même celles d'avant la synchro, prennent
   `ts = up + décalage`.
   → tâches 3 et 5, `test_decalage_propre_synchro_au_milieu` et
   `test_synchro_au_milieu_du_fichier`.
3. **Même fichier importé en `.jsonl`** (en cours d'écriture) puis en
   `.jsonl.gz` (complet) : il est remplacé, sans doublon.
   → tâche 5, `test_jsonl_puis_gz`.
4. **Connexion au bateau muette sans coupure nette** (4G) : détectée après
   10 s de silence, puis reconnexion.
   → tâche 9, `test_silence`.
5. **Commande mal formée** sur le socket de commandes (mauvais type, champ
   manquant, JSON cassé) : réponse `{"ok": false, ...}`, le collecteur
   continue.
   → tâche 11, `test_commandes_mal_formees`.

## Hors de ce plan (plans suivants)

- Console : HTTPS par `tailscale serve`, passkey, messages au pilote,
  santé du serveur, alerte de place libre, règle de pare-feu de son
  utilisateur.
- Site public, avec la règle de pare-feu qui l'empêche de sortir de la Pi.
- Agrégats pour les courbes, et rejeu.
- Grafana.
- 3D.

---

### Tâche 1 : squelette, configuration, outils de test

**Fichiers :**
- Créer :
  - `2026-2027/serveur/requirements.txt`, `requirements-dev.txt`,
    `pytest.ini`, `serveur.conf.exemple`
  - `2026-2027/serveur/hydro_serveur/__init__.py`, `hydro_serveur/config.py`
  - `2026-2027/serveur/tests/outils.py`, `tests/test_config.py`
- Modifier : `.gitignore` à la racine, ajouter `**/serveur/.venv/`.

**Interfaces :**
- Produit, dans `hydro_serveur/config.py` :
  ```python
  class ErreurConfig(Exception): ...

  @dataclass(frozen=True)
  class Config:
      url_flux: str
      dossier_donnees: Path
      adresse_complet: str
      groupe_complet: str | None
      adresse_public: str
      groupe_public: str | None
      adresse_commandes: str
      groupe_commandes: str | None
      sondes_batteries: frozenset[str]   # adresses en majuscules
      prefixe_batteries: str
      fuseau: str
      # proprietes
      base_complete    -> dossier_donnees / "complet" / "complet.db"
      base_publique    -> dossier_donnees / "public" / "public.db"
      dossier_archive  -> dossier_donnees / "boite-noire"
      dossier_import   -> dossier_donnees / "import"

  def charger(chemin: Path) -> Config   # ErreurConfig si fichier absent ou cle manquante
  ```
- Produit, dans `tests/outils.py` (importable grâce à
  `pythonpath = . tests`) :
  ```python
  def boite_synthetique(up0=1000, n=10, decalage=1_797_000_000_000, synchro=1, numero=1) -> list[dict]
  def ecrire_boite(dossier: Path, nom: str, lignes: list[dict], gz=False, tronquer=0) -> Path
  ```
  - `boite_synthetique` :
    - une ligne `session`
      (`{"ts","up":up0,"t":"session","version":1,"numero","horloge_synchro":synchro}`) ;
    - puis, pour `i` de 0 à n-1, avec `up = up0 + 200*(i+1)` :
      - une ligne `imu` :
        `{"roulis": i, "tangage": -i, "cap": 9000, "precision": 3, "incertitude": 100}` ;
      - une ligne `gps` :
        `{"fix": 1, "lat": 43.73 + i*1e-5, "lon": 7.42, "vit": 2.0, "cap": 90.0, "alt": 0.0, "heure": "12:00:00", "pt": i}` ;
    - `ts = up + decalage` si `synchro`, sinon `ts = up` (horloge
      fausse).
  - `ecrire_boite` écrit une ligne JSON compacte par dict. Avec `gz=True`,
    le fichier est compressé en gzip. `tronquer=k` retire les `k` derniers
    octets du fichier écrit.

**Étapes :**
- [ ] **Étape 1 : environnement**
  - Windows : `py -3 -m venv .venv`, puis
    `.venv\Scripts\python -m pip install httpx tzdata`.
  - Écrire la sortie de `pip freeze` dans `requirements.txt`.
  - Installer `pytest`.
  - `requirements-dev.txt` : `-r requirements.txt`, puis les seules lignes
    que `pytest` a ajoutées à `pip freeze`.
- [ ] **Étape 2 : `pytest.ini`**
  ```ini
  [pytest]
  testpaths = tests
  pythonpath = . tests
  ```
- [ ] **Étape 3 : `serveur.conf.exemple`**
  ```ini
  [bateau]
  # adresse Tailscale du bateau (la Pi serveur n'utilise pas les noms Tailscale)
  flux = http://100.117.22.0/flux

  [stockage]
  donnees = /var/lib/hydro-serveur

  [local]
  complet = unix:/run/hydro-serveur/complet.sock
  groupe_complet = hydro-complet
  public = unix:/run/hydro-serveur/public.sock
  groupe_public = hydro-public
  commandes = unix:/run/hydro-serveur/commandes.sock
  groupe_commandes = hydro-commandes

  [batteries]
  # adresses des sondes DS18B20 posees sur les batteries, separees par des virgules
  sondes =
  prefixe = Batterie

  [general]
  fuseau = Europe/Paris
  ```
- [ ] **Étape 4 : tests qui échouent** (`tests/test_config.py`)
  ```python
  EXEMPLE = Path(__file__).parent.parent / "serveur.conf.exemple"

  def test_charger_exemple():
      c = charger(EXEMPLE)
      assert c.url_flux == "http://100.117.22.0/flux"
      assert c.base_complete == Path("/var/lib/hydro-serveur/complet/complet.db")
      assert c.base_publique == Path("/var/lib/hydro-serveur/public/public.db")
      assert c.dossier_import == Path("/var/lib/hydro-serveur/import")
      assert c.adresse_commandes == "unix:/run/hydro-serveur/commandes.sock"
      assert c.groupe_public == "hydro-public"
      assert c.sondes_batteries == frozenset()
      assert c.prefixe_batteries == "Batterie"
      assert c.fuseau == "Europe/Paris"

  def test_sondes_en_majuscules(tmp_path):
      p = tmp_path / "s.conf"
      p.write_text(EXEMPLE.read_text().replace("sondes =", "sondes = 28dc9c9f110000ab, 28AA00000000001F"))
      assert charger(p).sondes_batteries == {"28DC9C9F110000AB", "28AA00000000001F"}

  def test_groupe_vide_devient_none(tmp_path):
      p = tmp_path / "s.conf"
      p.write_text(EXEMPLE.read_text().replace("groupe_complet = hydro-complet", "groupe_complet ="))
      assert charger(p).groupe_complet is None

  def test_cle_manquante(tmp_path):
      p = tmp_path / "s.conf"
      p.write_text("[stockage]\ndonnees = /tmp\n")
      with pytest.raises(ErreurConfig):
          charger(p)
  ```
- [ ] **Étape 5 :** `python -m pytest tests/test_config.py -v`. Attendu :
  ÉCHEC (`ModuleNotFoundError: hydro_serveur`).
- [ ] **Étape 6 :** écrire `config.py` avec `configparser`, et
  `tests/outils.py`.
- [ ] **Étape 7 :** `python -m pytest tests/test_config.py -v`. Attendu :
  4 réussis.
- [ ] **Étape 8 : commit**
  ```bash
  git add -- .gitignore 2026-2027/serveur/requirements.txt 2026-2027/serveur/requirements-dev.txt 2026-2027/serveur/pytest.ini 2026-2027/serveur/serveur.conf.exemple 2026-2027/serveur/hydro_serveur 2026-2027/serveur/tests
  git commit -m "feat: squelette du serveur sol et configuration"
  ```

### Tâche 2 : lecture des événements

**Fichiers :**
- Créer : `hydro_serveur/evenements.py`, `tests/test_evenements.py`.

**Interfaces :**
- Produit :
  ```python
  NOM_VALIDE = re.compile(r"^boite_(\d{6})_[0-9-]+\.jsonl(\.gz)?$")
  SORTES_TYPEES = ("imu", "mouv", "vitesse", "gps", "bms", "temp", "power")
  def lire_ligne(ligne: str | bytes) -> dict | None    # objet JSON avec "t" chaine, sinon None
  def lire_fichier(chemin: Path) -> list[dict]         # lignes ayant "up" et "t" ; .gz ou non
  def premiere_ligne(chemin: Path) -> bytes             # premiere ligne decompressee, sans fin de ligne
  def empreinte(chemin: Path) -> str                    # sha256 hex des octets du fichier tel quel
  ```
- Ce qu'on attend de la lecture :
  - lecture en binaire, ligne par ligne ;
  - une ligne abîmée est sautée ;
  - une erreur de fin de fichier (`EOFError`, `OSError`, `zlib.error`) sur
    un `.gz` tronqué rend ce qui a déjà été lu.

**Étapes :**
- [ ] **Étape 1 : tests qui échouent**
  ```python
  def test_lire_ligne():
      assert lire_ligne('{"t":"imu","roulis":5}') == {"t": "imu", "roulis": 5}
      assert lire_ligne(b'{"t":"hb"}\n') == {"t": "hb"}
      assert lire_ligne('{"roulis":5}') is None
      assert lire_ligne('[1,2]') is None
      assert lire_ligne('{"t":"imu"') is None

  def test_lire_fichier_saute_lignes_abimees(tmp_path):
      p = tmp_path / "boite_000001_20261212-195919.jsonl"
      p.write_text('{"ts":1,"up":1,"t":"session"}\n{"t":"imu"\n{"ts":2,"t":"imu"}\n{"ts":3,"up":3,"t":"hb"}\n')
      assert [e["t"] for e in lire_fichier(p)] == ["session", "hb"]

  def test_lire_fichier_gz_tronque(tmp_path):   # point a surveiller 1
      lignes = boite_synthetique(n=2000)
      p = ecrire_boite(tmp_path, "boite_000001_20261212-195919.jsonl.gz", lignes, gz=True, tronquer=200)
      ev = lire_fichier(p)
      assert 0 < len(ev) < len(lignes)
      assert ev[0]["t"] == "session"

  def test_premiere_ligne_identique_gz_ou_non(tmp_path):
      lignes = boite_synthetique()
      a = ecrire_boite(tmp_path, "boite_000001_20261212-195919.jsonl", lignes)
      b = ecrire_boite(tmp_path, "boite_000001_20261212-195919.jsonl.gz", lignes, gz=True)
      assert premiere_ligne(a) == premiere_ligne(b)
      assert empreinte(a) != empreinte(b)

  def test_nom_valide():
      assert NOM_VALIDE.match("boite_000123_20261212-195919.jsonl.gz").group(1) == "000123"
      assert NOM_VALIDE.match("photo.jpg") is None
      assert NOM_VALIDE.match("boite_12_x.jsonl") is None
  ```
- [ ] **Étape 2 :** `python -m pytest tests/test_evenements.py -v`.
  Attendu : ÉCHEC (import).
- [ ] **Étape 3 :** écrire `evenements.py`.
- [ ] **Étape 4 :** relancer. Attendu : 5 réussis.
- [ ] **Étape 5 : commit** `feat: lecture des fichiers de la boite noire`.

### Tâche 3 : heure des fichiers

**Fichiers :**
- Créer : `hydro_serveur/horloge.py`, `tests/test_horloge.py`.

**Interfaces :**
- Produit :
  ```python
  def decalage_propre(evenements: list[dict]) -> int | None

  @dataclass(frozen=True)
  class InfoFichier:
      id: int
      numero: int
      up_debut: int
      up_fin: int
      decalage_propre: int | None
      decalage_main: int | None

  def allumages(fichiers: list[InfoFichier]) -> list[list[InfoFichier]]
  def decalage_groupe(groupe: list[InfoFichier]) -> tuple[int | None, str | None]
  ```
- Règles :
  - **`decalage_propre`** : c'est `decalage_horloge` de
    `ground/analyse.py`, à l'identique.
    - On parcourt les événements par `up` croissant.
    - L'état « synchro » est donné par `session.horloge_synchro` puis par
      `horloge.synchro`.
    - Écarts `ts - up` des événements reçus pendant la synchro ; on rend
      l'élément `ecarts[len//2]` de la liste triée, ou `None` s'il n'y en
      a pas.
  - **`allumages`** : tri par `numero`. Un nouveau groupe commence quand
    `numero != precedent.numero + 1` ou quand
    `up_debut < precedent.up_fin` (la Pi a redémarré).
  - **`decalage_groupe`** :
    - si au moins un `decalage_propre` existe : leur médiane
      (`trie[len//2]`), avec `"horloge"` ;
    - sinon, le `decalage_main` du plus petit `numero` qui en a un, avec
      `"main"` ;
    - sinon `(None, None)`.

**Étapes :**
- [ ] **Étape 1 : tests qui échouent**
  ```python
  def test_decalage_propre_mediane():
      ev = [{"t": "session", "up": 0, "ts": 5, "horloge_synchro": 1},
            {"t": "imu", "up": 100, "ts": 1100}, {"t": "imu", "up": 200, "ts": 1203},
            {"t": "imu", "up": 300, "ts": 1300}]
      assert decalage_propre(ev) == 1000

  def test_decalage_propre_synchro_au_milieu():   # point a surveiller 2
      ev = [{"t": "session", "up": 0, "ts": 50, "horloge_synchro": 0},
            {"t": "imu", "up": 100, "ts": 150},
            {"t": "horloge", "up": 200, "ts": 9_000_200, "synchro": 1},
            {"t": "imu", "up": 300, "ts": 9_000_300}]
      assert decalage_propre(ev) == 9_000_000

  def test_jamais_synchro():
      assert decalage_propre([{"t": "session", "up": 0, "ts": 0, "horloge_synchro": 0},
                              {"t": "imu", "up": 1, "ts": 1}]) is None

  def test_allumages():
      f = [InfoFichier(1, 10, 0, 3600, None, None), InfoFichier(2, 11, 3600, 7200, 500, None),
           InfoFichier(3, 12, 100, 900, None, None), InfoFichier(4, 14, 0, 10, None, None)]
      assert [[x.id for x in g] for g in allumages(f)] == [[1, 2], [3], [4]]

  def test_decalage_groupe():
      a = InfoFichier(1, 10, 0, 1, None, None)
      b = InfoFichier(2, 11, 1, 2, 700, None)
      m = InfoFichier(1, 10, 0, 1, None, 42)
      assert decalage_groupe([a, b]) == (700, "horloge")
      assert decalage_groupe([m]) == (42, "main")
      assert decalage_groupe([a]) == (None, None)
      assert decalage_groupe([m, b]) == (700, "horloge")
  ```
- [ ] **Étape 2 :** lancer, attendu : ÉCHEC.
- [ ] **Étape 3 :** écrire `horloge.py`.
- [ ] **Étape 4 :** lancer, attendu : 5 réussis.
- [ ] **Étape 5 : commit** `feat: heure des fichiers de la boite noire`.

### Tâche 4 : base complète

**Fichiers :**
- Créer : `hydro_serveur/base.py`, `tests/test_base.py`.

**Interfaces :**
- Produit :
  ```python
  COLONNES = {
      "imu": ("roulis", "tangage", "cap", "precision", "incertitude"),
      "mouv": ("acc_avant", "acc_lateral", "acc_vertical", "vit_roulis", "vit_tangage", "giration"),
      "vitesse": ("src", "ms", "sigma"),
      "gps": ("fix", "lat", "lon", "vit", "cap", "alt", "heure"),
      "bms": ("id", "ok", "tension", "courant", "soc", "restant", "cellules", "temps"),
      "temp": ("sondes",),
      "power": ("mv", "ma", "mw"),
  }
  LISTES = frozenset({"cellules", "temps", "sondes"})      # gardees en texte JSON
  def ouvrir(chemin: Path) -> sqlite3.Connection          # cree dossier et schema ; WAL ; synchronous=NORMAL ; busy_timeout=5000 ; row_factory=sqlite3.Row
  def ouvrir_lecture(chemin: Path) -> sqlite3.Connection  # URI file:...?mode=ro
  def inserer(conn, evenements: Iterable[dict], source: str, fichier_id: int | None = None) -> int
  def effacer(conn, debut_ms: int, fin_ms: int, *, source: str | None = None) -> None
  def effacer_fichier(conn, fichier_id: int) -> None
  def lire(conn, debut_ms: int, fin_ms: int, sortes: Iterable[str] | None = None) -> list[dict]
  def reglage(conn, cle: str, defaut: str | None = None) -> str | None
  def regler(conn, cle: str, valeur: str) -> None
  ```
- **Schéma** (`CREATE ... IF NOT EXISTS`) :
  - une table par sorte de `COLONNES` :
    `(ts INTEGER NOT NULL, source TEXT NOT NULL, fichier_id INTEGER, <colonnes sans type>)`,
    index `<sorte>_ts(ts)` et `<sorte>_fichier(fichier_id)` ;
  - `evenements(ts INTEGER NOT NULL, source TEXT NOT NULL, fichier_id INTEGER, t TEXT NOT NULL, json TEXT NOT NULL)`,
    index `(t, ts)`, `(ts)` et `(fichier_id)` ;
  - `fichiers(id INTEGER PRIMARY KEY, cle TEXT UNIQUE NOT NULL, nom TEXT NOT NULL, archive TEXT NOT NULL, sha256 TEXT NOT NULL, numero INTEGER NOT NULL, up_debut INTEGER NOT NULL, up_fin INTEGER NOT NULL, decalage_propre INTEGER, decalage_main INTEGER, decalage INTEGER, origine TEXT, ts_debut INTEGER, ts_fin INTEGER, importe_ms INTEGER NOT NULL)` ;
  - `sorties(id INTEGER PRIMARY KEY, debut_ms INTEGER NOT NULL, fin_ms INTEGER NOT NULL, nom TEXT NOT NULL, manuelle INTEGER NOT NULL DEFAULT 0, publiee INTEGER NOT NULL DEFAULT 0, distance_m REAL, vmax_ms REAL)` ;
  - `reglages(cle TEXT PRIMARY KEY, valeur TEXT NOT NULL)`.
- **Règles :**
  - `inserer`
    - Un événement sans `"ts"` lève `ValueError`.
    - Sortes typées : valeurs `ev.get(colonne)` ; les listes sont
      écrites avec `json.dumps`.
    - Autres sortes : dans `evenements`, avec `json` = l'événement sans
      `ts` ni `up` (`ensure_ascii=False`, séparateurs compacts).
    - Ne valide pas la transaction : l'appelant entoure l'appel d'un
      `with conn:`.
  - `effacer` : bornes incluses, sur toutes les tables de données.
  - `lire`
    - Rend `{"t", "ts", champs...}` trié par `ts`.
    - Les colonnes NULL sont omises.
    - Les listes sont décodées ; le `json` de `evenements` est décodé,
      puis complété par `t` et `ts`.

**Étapes :**
- [ ] **Étape 1 : tests qui échouent**
  ```python
  def test_aller_retour(tmp_path):
      c = ouvrir(tmp_path / "c.db")
      ev = [{"t": "imu", "ts": 10, "roulis": 5, "tangage": -3, "cap": 9000, "precision": 3, "incertitude": -1},
            {"t": "bms", "ts": 20, "id": 1, "ok": 1, "tension": 5000, "courant": -120, "soc": 800,
             "restant": 4000, "cellules": [3300, 3310], "temps": [251, 260]},
            {"t": "sim", "ts": 30, "actif": 1, "signal": 18},
            {"t": "gps", "ts": 40, "fix": 0}]
      with c:
          assert inserer(c, ev, "direct") == 4
      assert lire(c, 0, 100) == ev
      assert lire(c, 0, 100, ["bms"]) == [ev[1]]
      assert lire(c, 15, 35) == ev[1:3]

  def test_effacer_par_source(tmp_path):
      c = ouvrir(tmp_path / "c.db")
      with c:
          inserer(c, [{"t": "imu", "ts": 10, "roulis": 1}], "direct")
          inserer(c, [{"t": "imu", "ts": 10, "roulis": 2}], "boite", fichier_id=7)
          effacer(c, 0, 100, source="direct")
      assert [r["source"] for r in c.execute("SELECT source FROM imu")] == ["boite"]

  def test_effacer_fichier(tmp_path):
      c = ouvrir(tmp_path / "c.db")
      with c:
          inserer(c, [{"t": "hb", "ts": 1}], "boite", fichier_id=7)
          inserer(c, [{"t": "hb", "ts": 2}], "boite", fichier_id=8)
          effacer_fichier(c, 7)
      assert [e["ts"] for e in lire(c, 0, 10)] == [2]

  def test_sans_ts_refuse(tmp_path):
      c = ouvrir(tmp_path / "c.db")
      with pytest.raises(ValueError):
          inserer(c, [{"t": "imu"}], "direct")

  def test_reglages(tmp_path):
      c = ouvrir(tmp_path / "c.db")
      assert reglage(c, "x") is None and reglage(c, "x", "d") == "d"
      regler(c, "x", "1"); regler(c, "x", "0")
      assert reglage(c, "x") == "0"

  def test_lecture_seule(tmp_path):
      ouvrir(tmp_path / "c.db").close()
      lecteur = ouvrir_lecture(tmp_path / "c.db")
      with pytest.raises(sqlite3.OperationalError):
          lecteur.execute("INSERT INTO reglages VALUES ('a','b')")
  ```
- [ ] **Étape 2 :** lancer, attendu : ÉCHEC.
- [ ] **Étape 3 :** écrire `base.py`.
- [ ] **Étape 4 :** lancer, attendu : 6 réussis.
- [ ] **Étape 5 : commit** `feat: base de donnees complete du serveur sol`.

### Tâche 5 : import de la boîte noire

**Fichiers :**
- Créer : `hydro_serveur/importation.py`, `tests/test_importation.py`.

**Interfaces :**
- Utilise :
  - `evenements.lire_fichier`, `premiere_ligne`, `empreinte`,
    `NOM_VALIDE` ;
  - `horloge.InfoFichier`, `allumages`, `decalage_groupe`,
    `decalage_propre` ;
  - `base.inserer`, `effacer`, `effacer_fichier`.
- Produit :
  ```python
  class ErreurImport(Exception): ...

  @dataclass
  class Resultat:
      fichier_id: int
      statut: str                      # "importe" | "deja_la" | "remplace" | "a_dater"
      plages: list[tuple[int, int]]    # periodes (ms UTC) reecrites, tous fichiers du groupe compris

  def importer(conn, chemin: Path, dossier_archive: Path, maintenant_ms: int) -> Resultat
  def dater(conn, fichier_id: int, debut_ms: int, dossier_archive: Path) -> list[tuple[int, int]]
  def fichiers(conn) -> list[dict]     # id, nom, numero, ts_debut, ts_fin, origine, a_dater (bool), tri par numero
  ```
- **Règles de `importer`** (tout dans un seul `with conn:`) :
  1. **Refus**
     - Nom hors `NOM_VALIDE` : `ErreurImport("nom de fichier refuse")`.
     - Lecture vide : `ErreurImport("fichier vide ou illisible")`.
  2. **Identité**
     - `cle = sha256(premiere_ligne)` : c'est la même pour le `.jsonl` et
       le `.jsonl.gz` d'un même fichier.
     - `sha = empreinte(chemin)`.
  3. **Déjà vu**
     - Même `cle` et même `sha256` : statut `"deja_la"`, rien d'autre.
     - Même `cle` mais autre `sha256` : statut `"remplace"`. Les lignes de
       l'ancien import sont effacées (`effacer_fichier`) et sa fiche est
       mise à jour.
  4. **Archive**
     - Copie dans `dossier_archive`, sous le nom d'origine : d'abord vers
       un `.tmp`, puis `os.replace`.
     - Si ce nom existe déjà avec un autre contenu, le nouveau fichier
       devient `boite_NNNNNN_...<sha[:8]>.jsonl(.gz)` (empreinte insérée
       avant `.jsonl`).
     - Un fichier déjà archivé n'est jamais écrasé.
  5. **Fiche**
     - `numero` : groupe 1 du nom.
     - `up_debut` et `up_fin` : min et max des `up`.
     - `decalage_propre` : calculé sur le fichier.
  6. **Regroupement**
     - `allumages()` sur toutes les fiches.
     - Pour chaque fichier du groupe du fichier importé, nouveau décalage
       = `decalage_groupe(groupe)[0]`.
     - Fichier nouveau, remplacé, ou dont le décalage change :
       - `effacer_fichier` ;
       - si le décalage n'est pas nul :
         - relire l'archive ;
         - `ts = up + decalage` pour chaque ligne ;
         - `effacer(ts_min, ts_max, source="direct")`, ce qui fait que la
           boîte noire remplace le direct ;
         - `inserer(..., "boite", fichier_id)` ;
         - remplir `decalage`, `origine`, `ts_debut` et `ts_fin` ;
         - ajouter `(ts_min, ts_max)` aux `plages`.
  7. **Statut** : `"a_dater"` si le fichier importé reste sans décalage.
     Ses lignes ne sont alors pas en base.
- **Règles de `dater`**
  - Si le groupe du fichier a déjà `origine == "horloge"` :
    `ErreurImport("fichier deja date par l'horloge du bateau")`.
  - Sinon : `decalage_main = debut_ms - up_debut` sur ce fichier, puis le
    regroupement du point 6. Rend les plages.
  - Id inconnu : `ErreurImport("fichier inconnu")`.

**Étapes :**
- [ ] **Étape 1 : tests qui échouent**

  Ces tests utilisent `D = 1_797_000_000_000` et les outils de
  `tests/outils.py`. Chaque test a son dossier source et son dossier
  d'archive, tous deux dans `tmp_path`.
  ```python
  NOM = "boite_000001_20261212-195919.jsonl"

  def test_import_simple(tmp_path):
      lignes = boite_synthetique(up0=1000, n=10)
      p = ecrire_boite(tmp_path / "src", NOM, lignes)
      c = ouvrir(tmp_path / "c.db")
      r = importer(c, p, tmp_path / "arch", 0)
      assert r.statut == "importe"
      assert (tmp_path / "arch" / NOM).read_bytes() == p.read_bytes()
      imu = lire(c, 0, 2**62, ["imu"])
      assert len(imu) == 10 and all(e["ts"] == 1000 + 200 * (i + 1) + D for i, e in enumerate(imu))
      assert r.plages == [(1000 + D, 1000 + 2000 + D)]

  def test_deja_la(tmp_path):
      # importer deux fois le meme fichier : 2e statut "deja_la", 10 lignes imu en base
      ...

  def test_jsonl_puis_gz(tmp_path):   # point a surveiller 3
      lignes = boite_synthetique(n=20)
      p1 = ecrire_boite(tmp_path / "a", NOM, lignes[:11])
      p2 = ecrire_boite(tmp_path / "b", NOM + ".gz", lignes, gz=True)
      c = ouvrir(tmp_path / "c.db")
      importer(c, p1, tmp_path / "arch", 0)
      assert importer(c, p2, tmp_path / "arch", 0).statut == "remplace"
      assert len(lire(c, 0, 2**62, ["imu"])) == 20
      assert sorted(x.name for x in (tmp_path / "arch").iterdir()) == [NOM, NOM + ".gz"]

  def test_remplace_le_direct(tmp_path):
      # direct imu a ts = D + 1500 (dans le fichier) et D + 999_999 (dehors) ;
      # apres import : seul le direct a D + 999_999 reste, plus les 10 lignes "boite"
      ...

  def test_a_dater_puis_dater(tmp_path):
      lignes = boite_synthetique(up0=1000, n=10, synchro=0)
      c = ouvrir(tmp_path / "c.db")
      r = importer(c, ecrire_boite(tmp_path / "s", NOM, lignes), tmp_path / "arch", 0)
      assert r.statut == "a_dater" and lire(c, 0, 2**62) == []
      assert fichiers(c)[0]["a_dater"] is True
      plages = dater(c, r.fichier_id, 1_797_100_000_000, tmp_path / "arch")
      imu = lire(c, 0, 2**62, ["imu"])
      assert imu[0]["ts"] == 1_797_100_000_000 + 200
      assert plages == [(1_797_100_000_000, 1_797_100_000_000 + 2000)]

  def test_heure_venue_du_fichier_voisin(tmp_path):
      # fichier 000002 (synchro=0, up0=3000) importe AVANT 000001 (synchro=1, up0=1000, n=10)
      # 000002 : "a_dater" ; puis import de 000001 -> les lignes de 000002 ont ts = up + D
      # et r.plages contient la plage de 000002
      ...

  def test_dater_refuse_si_horloge(tmp_path):
      # fichier synchro=1 importe ; dater(...) leve ErreurImport
      ...

  def test_nom_refuse(tmp_path):
      p = tmp_path / "photo.jpg"; p.write_text("x")
      with pytest.raises(ErreurImport):
          importer(ouvrir(tmp_path / "c.db"), p, tmp_path / "arch", 0)

  def test_synchro_au_milieu_du_fichier(tmp_path):   # point a surveiller 2
      # session synchro 0, deux imu avec ts faux, "horloge" synchro 1, deux imu avec ts = up + D
      # apres import : les 4 imu ont ts == up + D
      ...
  ```
  Les tests notés `...` sont à écrire selon leur commentaire, avec des
  assertions sur les valeurs indiquées.
- [ ] **Étape 2 :** lancer, attendu : ÉCHEC.
- [ ] **Étape 3 :** écrire `importation.py`.
- [ ] **Étape 4 :** lancer, attendu : 9 réussis.
- [ ] **Étape 5 : commit** `feat: import de la boite noire dans le serveur sol`.

### Tâche 6 : sorties

**Fichiers :**
- Créer : `hydro_serveur/sorties.py`, `tests/test_sorties.py`.

**Interfaces :**
- Utilise : `base.lire`, `base.inserer` (dans les tests).
- Produit :
  ```python
  SEUIL_MS = 0.5144                # 1 noeud, en m/s
  PAUSE_MS = 15 * 60 * 1000
  DUREE_MIN_MS = 2 * 60 * 1000
  class ErreurSortie(Exception): ...
  def detecter(points: list[tuple[int, float]]) -> list[tuple[int, int]]          # (ts, vit m/s) tries
  def resumer(points: list[tuple[int, float, float, float]]) -> tuple[float, float]  # (ts, lat, lon, vit) -> (distance_m, vmax_ms)
  def nom_auto(debut_ms: int, fuseau: str, prefixe: str = "Sortie du") -> str     # "Sortie du 15/12/2026 14:05"
  def mettre_a_jour(conn, debut_ms: int, fin_ms: int, fuseau: str) -> None
  def modifier(conn, sortie_id: int, *, nom: str | None = None, debut_ms: int | None = None, fin_ms: int | None = None) -> None
  def publier(conn, sortie_id: int, publiee: bool) -> None
  def creer_direct(conn, debut_ms: int, fin_ms: int, fuseau: str) -> int | None
  def lister(conn) -> list[dict]   # id, debut_ms, fin_ms, nom, manuelle, publiee, distance_m, vmax_ms ; tri par debut_ms
  ```
- **Règles :**
  - **`detecter`**
    - Un point est « en mouvement » si `vit > SEUIL_MS`.
    - Les points en mouvement sont regroupés tant que l'écart entre deux
      points ne dépasse pas `PAUSE_MS`.
    - Chaque groupe donne l'intervalle (premier `ts`, dernier `ts`),
      gardé s'il dure au moins `DUREE_MIN_MS`.
  - **`resumer`** : distance par haversine (R = 6 371 000 m), sur les
    points pris dans l'ordre ; `vmax` est le plus grand `vit`.
  - **`mettre_a_jour`** (dans un `with conn:`) :
    1. La fenêtre `[debut_ms - PAUSE_MS, fin_ms + PAUSE_MS]` est élargie
       aux sorties automatiques (`manuelle = 0`) qui la touchent.
    2. On prend les points `gps` avec `fix = 1` de la fenêtre.
    3. `detecter`, puis on écarte les intervalles qui chevauchent une
       sortie manuelle.
    4. Chaque intervalle restant reprend l'id et le nom de la première
       sortie automatique (par `debut_ms`) qui le chevauche ; sinon, une
       nouvelle sortie est créée avec `nom_auto`.
    5. Les sorties automatiques de la fenêtre qui ne sont pas reprises
       sont effacées.
    6. Distance et vitesse max sont recalculées avec `resumer`.
  - **`modifier`** et **`publier`**
    - Ils passent `manuelle = 1` : une sortie touchée par l'équipe n'est
      plus jamais redécoupée.
    - `modifier` recalcule le résumé.
    - `ErreurSortie` si l'id est inconnu ou si `fin <= debut`.
  - **`creer_direct`**
    - S'il y a au moins un point `gps` `fix = 1` dans `[debut, fin]` :
      crée une sortie `manuelle = 1`, `publiee = 1`, avec
      `nom_auto(debut, fuseau, "Direct du")`, et rend son id.
    - Sinon, rend `None`.

**Étapes :**
- [ ] **Étape 1 : tests qui échouent**
  ```python
  MIN = 60_000

  def test_detecter():
      pts = [(0, 0.0)] + [(MIN * i, 2.0) for i in range(1, 6)] + [(MIN * 30, 2.0), (MIN * 33, 2.0), (MIN * 60, 2.0)]
      assert detecter(pts) == [(MIN, 5 * MIN), (30 * MIN, 33 * MIN)]

  def test_pause_de_15_min_ne_coupe_pas():
      assert detecter([(0, 2.0), (15 * MIN, 2.0), (16 * MIN, 2.0)]) == [(0, 16 * MIN)]

  def test_resumer():
      d, v = resumer([(0, 43.0, 7.0, 1.0), (1000, 43.001, 7.0, 3.0)])
      assert d == pytest.approx(111.2, abs=0.5) and v == 3.0

  def test_nom_auto():
      t = int(datetime(2026, 12, 15, 13, 5, tzinfo=timezone.utc).timestamp() * 1000)
      assert nom_auto(t, "Europe/Paris") == "Sortie du 15/12/2026 14:05"

  def gps(c, de_min, a_min, vit=2.0):
      with c:
          inserer(c, [{"t": "gps", "ts": MIN * m, "fix": 1, "lat": 43.73 + m * 1e-4, "lon": 7.42, "vit": vit}
                      for m in range(de_min, a_min + 1)], "direct")

  def test_mettre_a_jour_cree_puis_reprend(tmp_path):
      c = ouvrir(tmp_path / "c.db")
      gps(c, 0, 10); mettre_a_jour(c, 0, 10 * MIN, "Europe/Paris")
      [s] = lister(c)
      gps(c, 11, 20); mettre_a_jour(c, 11 * MIN, 20 * MIN, "Europe/Paris")
      [s2] = lister(c)
      assert s2["id"] == s["id"] and s2["nom"] == s["nom"] and s2["fin_ms"] == 20 * MIN

  def test_sortie_manuelle_protegee(tmp_path):
      c = ouvrir(tmp_path / "c.db")
      gps(c, 0, 10); mettre_a_jour(c, 0, 10 * MIN, "Europe/Paris")
      [s] = lister(c); publier(c, s["id"], True)
      gps(c, 11, 20); mettre_a_jour(c, 11 * MIN, 20 * MIN, "Europe/Paris")
      assert [(x["id"], x["fin_ms"], x["manuelle"], x["publiee"]) for x in lister(c)] == [(s["id"], 10 * MIN, 1, 1)]

  def test_creer_direct(tmp_path):
      c = ouvrir(tmp_path / "c.db")
      assert creer_direct(c, 0, 10 * MIN, "Europe/Paris") is None
      gps(c, 0, 1)
      i = creer_direct(c, 0, 10 * MIN, "Europe/Paris")
      [s] = lister(c)
      assert s["id"] == i and s["publiee"] == 1 and s["nom"].startswith("Direct du ")

  def test_modifier_refuse_fin_avant_debut(tmp_path):
      # sortie creee par gps(0, 10) ; modifier(fin_ms=0) leve ErreurSortie ; id 999 leve ErreurSortie
      ...
  ```
- [ ] **Étape 2 :** lancer, attendu : ÉCHEC.
- [ ] **Étape 3 :** écrire `sorties.py`.
- [ ] **Étape 4 :** lancer, attendu : 8 réussis.
- [ ] **Étape 5 : commit** `feat: detection et publication des sorties`.

### Tâche 7 : filtre public et base publique

**Fichiers :**
- Créer : `hydro_serveur/public.py`, `tests/test_public.py`.

**Interfaces :**
- Utilise : `base.lire` ; `sorties.lister` (sorties publiées).
- Produit :
  ```python
  DUREE_VIE_BATTERIE_MS = 30_000
  class FiltrePublic:
      def __init__(self, sondes: frozenset[str], prefixe: str) -> None
      def filtrer(self, ev: dict) -> list[dict]     # 0 ou 1 evenement public, garde "ts"
  def ouvrir_public(chemin: Path) -> sqlite3.Connection
  def inserer_public(connp, evenements: Iterable[dict]) -> int
  def rafraichir(connc, connp, debut_ms: int, fin_ms: int, sondes: frozenset[str], prefixe: str,
                 direct_depuis_ms: int | None) -> None
  ```
- **Ce que rend `filtrer`** (rien d'autre ne sort) :

  | Événement reçu | Ce qui sort |
  |---|---|
  | `gps` avec `fix == 1` | `{"t":"gps","ts","lat","lon","vit"}`, plus `"cap"` seulement s'il est ≥ 0 |
  | `gps` avec `fix == 0` | rien |
  | `vitesse` avec `"ms"` | `{"t":"vitesse","ts","ms"}` |
  | `imu` | `{"t":"imu","ts","roulis","tangage","cap"}` |
  | `bms` ou `temp` | `{"t":"batteries","ts","liste":[{"nom","c"}, ...],"max"}`, voir ci-dessous |
  | `liaison` | `{"t":"liaison","ts","connecte","dernier_ms"}` |
  | `direct` | `{"t":"direct","ts","allume"}` |
  | toute autre sorte | rien |

  Pour les batteries :
  - **BMS** : chaque élément de `temps[]` du BMS `id` donne
    `"Batterie {id} - capteur {i}"` (i à partir de 1), avec
    `c = dixieme / 10`.
  - **Sondes** : une sonde dont la `rom` est dans `sondes`, ou dont le
    `nom` commence par `prefixe`, donne `nom` (sinon la `rom`), avec
    `c = centieme / 100`.
  - Chaque valeur garde l'heure de sa dernière mise à jour. Celles qui ont
    plus de 30 s sont retirées.
  - L'événement ne sort que si la liste n'est pas vide : liste triée par
    nom, `max` = la plus haute valeur de `c`.
- **Schéma public** :
  - `gps(ts INTEGER NOT NULL, lat, lon, vit, cap)`
  - `vitesse(ts INTEGER NOT NULL, ms)`
  - `imu(ts INTEGER NOT NULL, roulis, tangage, cap)`
  - `batteries(ts INTEGER NOT NULL, liste TEXT NOT NULL, max REAL)`
  - index `ts` sur ces quatre tables
  - `sorties(id INTEGER PRIMARY KEY, debut_ms, fin_ms, nom, distance_m, vmax_ms)`
- **`inserer_public`** : enregistre `gps`, `vitesse`, `imu` et
  `batteries` ; ignore `liaison` et `direct`. Ne valide pas la
  transaction.
- **`rafraichir`** (dans un `with connp:`) :
  1. Efface les données publiques de `[debut_ms, fin_ms]`.
  2. Zones à recopier :
     - les sorties publiées qui touchent la période, coupées à la
       période ;
     - plus `[max(direct_depuis_ms, debut_ms), fin_ms]` si
       `direct_depuis_ms` n'est pas `None`.
  3. Pour chaque zone : un `FiltrePublic` neuf, puis
     `base.lire(connc, zone, ["gps","vitesse","imu","bms","temp"])`, puis
     `inserer_public` des sorties du filtre.
  4. La table `sorties` publique est remplacée par toutes les sorties
     publiées de `connc` (id, bornes, nom, distance, vmax).

**Étapes :**
- [ ] **Étape 1 : tests qui échouent**
  ```python
  ENERGIE = {"soc", "tension", "courant", "restant", "cellules", "mv", "ma", "mw"}
  TOUT = [
      {"t": "bms", "ts": 1, "id": 1, "ok": 1, "tension": 5000, "courant": 10, "soc": 800, "restant": 1,
       "cellules": [3300], "temps": [251]},
      {"t": "power", "ts": 1, "mv": 12000, "ma": 500, "mw": 6000},
      {"t": "sim", "ts": 1, "signal": 20}, {"t": "reseau", "ts": 1, "actif": "4g"},
      {"t": "mouv", "ts": 1, "acc_avant": 3}, {"t": "hello", "ts": 1}, {"t": "sms", "ts": 1, "texte": "x"},
      {"t": "alerte", "ts": 1, "code": 1}, {"t": "log", "ts": 1, "texte": "x"}, {"t": "pilot", "ts": 1, "ok": 1},
      {"t": "gps", "ts": 1, "fix": 1, "lat": 43.7, "lon": 7.4, "vit": 2.0, "cap": -1.0, "alt": 3.0, "heure": "x"},
      {"t": "imu", "ts": 1, "roulis": 1, "tangage": 2, "cap": 3, "precision": 3, "incertitude": 4},
      {"t": "vitesse", "ts": 1, "src": "gps", "ms": 2.0, "sigma": 0.1},
  ]

  def test_aucun_champ_energie():
      f = FiltrePublic(frozenset(), "Batterie")
      sortis = [p for ev in TOUT for p in f.filtrer(ev)]
      assert {p["t"] for p in sortis} == {"gps", "imu", "vitesse", "batteries"}
      assert all(not (set(p) & ENERGIE) for p in sortis)
      assert [p for p in sortis if p["t"] == "gps"][0] == {"t": "gps", "ts": 1, "lat": 43.7, "lon": 7.4, "vit": 2.0}

  def test_batteries():
      f = FiltrePublic(frozenset({"28AA"}), "Batterie")
      [b] = f.filtrer({"t": "bms", "ts": 1000, "id": 1, "temps": [251, 262]})
      assert b == {"t": "batteries", "ts": 1000, "max": 26.2,
                   "liste": [{"nom": "Batterie 1 - capteur 1", "c": 25.1}, {"nom": "Batterie 1 - capteur 2", "c": 26.2}]}
      [b] = f.filtrer({"t": "temp", "ts": 2000, "sondes": [
          {"rom": "28AA", "c": 3050}, {"rom": "28BB", "c": 2000, "nom": "Batterie arriere"},
          {"rom": "28CC", "c": 4000, "nom": "Moteur"}]})
      assert {x["nom"] for x in b["liste"]} == {"28AA", "Batterie arriere", "Batterie 1 - capteur 1", "Batterie 1 - capteur 2"}
      assert b["max"] == 30.5

  def test_batterie_perimee():
      f = FiltrePublic(frozenset(), "Batterie")
      f.filtrer({"t": "bms", "ts": 0, "id": 1, "temps": [251]})
      assert f.filtrer({"t": "temp", "ts": 31_000, "sondes": []}) == []

  def test_rafraichir(tmp_path):
      # complet : gps fix 1 chaque minute de 0 a 20 min ; sortie [5, 10] min creee par
      # creer_direct puis rien d'autre de publie
      # rafraichir(0, 20 min, direct_depuis_ms=None) -> gps publics : minutes 5 a 10 seulement ;
      #   sorties publiques : 1
      # publier(id, False) puis rafraichir(0, 20 min, None) -> 0 gps public, 0 sortie publique
      ...

  def test_rafraichir_direct(tmp_path):
      # meme complet, aucune sortie publiee ; rafraichir(0, 20 min, direct_depuis_ms=15 min)
      # -> gps publics : minutes 15 a 20
      ...
  ```
- [ ] **Étape 2 :** lancer, attendu : ÉCHEC.
- [ ] **Étape 3 :** écrire `public.py`.
- [ ] **Étape 4 :** lancer, attendu : 5 réussis.
- [ ] **Étape 5 : commit** `feat: filtre public et base publique`.

### Tâche 8 : bateau simulé

**Fichiers :**
- Créer : `hydro_serveur/simulateur.py`, `tests/test_simulateur.py`.

**Interfaces :**
- Utilise : `evenements.lire_fichier`.
- Produit :
  ```python
  class Simulateur:
      def __init__(self, evenements: list[dict], vitesse: float = 1.0, boucle: bool = False,
                   reseau: str | None = None) -> None
      messages: list[str]
      priorites: list[str]
      connexions: int                                  # connexions /flux recues
      async def demarrer(self, hote: str = "127.0.0.1", port: int = 0, lecture: bool = True) -> int  # port reel
      async def emettre(self, ev: dict) -> None        # garde le dernier par sorte et l'envoie a tous
      async def arreter(self) -> None
  def main(argv: list[str] | None = None) -> None
  # python -m hydro_serveur.simulateur --fichier F [--vitesse 1] [--hote 127.0.0.1] [--port 8090] [--boucle] [--reseau wifi|4g]
  ```
- **Comportement** (le même que `pi0/src/tableau_bord.c`) :
  - **`GET /flux`**
    - D'abord, octets exacts :
      `HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nCache-Control: no-store\r\nConnection: keep-alive\r\n\r\nretry: 1000\n\n`.
    - Puis la photo : le dernier événement de chaque sorte (clé `t`, ou
      `bms1` et `bms2` selon l'`id`), au format `data: <json>\n\n`.
    - Avec `reseau` donné, la photo contient aussi
      `{"t":"reseau","actif":R,"iface":"wlan0" ou "usb0","priorite":"wifi","wifi":1,"4g":1,"bascule":1}`.
    - Ensuite, le direct.
    - Le JSON est compact, sans `ts` ni `up`.
  - **Lecture** (`lecture=True`)
    - L'événement `i` part à `debut + (up_i - up_0) / vitesse` secondes.
    - Les sortes `session`, `journal` et `horloge` ne sont pas envoyées.
    - Avec `boucle`, la lecture recommence à la fin.
  - **`POST /message` et `POST /reseau`**
    - Sans en-tête `X-Hydrovinci` : `403 Forbidden`.
    - Sinon, le corps (UTF-8, `Content-Length` obligatoire) est ajouté à
      `messages` ou `priorites` : `200 OK`.
  - **Toute autre requête** : `404 Not Found`, puis la connexion est
    fermée.

**Étapes :**
- [ ] **Étape 1 : tests qui échouent** (`asyncio.run` dans des tests
  synchrones ; lecture avec `httpx`)
  ```python
  def test_photo_puis_direct():
      async def scenario():
          sim = Simulateur([], reseau="4g")
          port = await sim.demarrer(lecture=False)
          await sim.emettre({"t": "imu", "roulis": 1})
          async with httpx.AsyncClient() as c, c.stream("GET", f"http://127.0.0.1:{port}/flux") as r:
              lignes = r.aiter_lines()
              recus = [json.loads(l[6:]) async for l in prendre(lignes, 2)]   # prendre : 2 lignes "data: "
              assert {"t": "imu", "roulis": 1} in recus
              assert any(e["t"] == "reseau" and e["actif"] == "4g" for e in recus)
              await sim.emettre({"t": "imu", "roulis": 2})
              assert [json.loads(l[6:]) async for l in prendre(lignes, 1)] == [{"t": "imu", "roulis": 2}]
          assert sim.connexions == 1
          await sim.arreter()
      asyncio.run(scenario())

  def test_post():
      # sans X-Hydrovinci : 403 ; avec : 200 et sim.messages == ["bonjour"] ; GET /autre : 404
      ...

  def test_rythme():
      # evenements imu a up 0 et up 1000, vitesse 10 : le 2e arrive entre 0.05 et 0.5 s apres le 1er
      ...
  ```
  `prendre(lignes, n)` est une petite aide du fichier de test : elle rend
  les `n` prochaines lignes qui commencent par `data: `.
- [ ] **Étape 2 :** lancer, attendu : ÉCHEC.
- [ ] **Étape 3 :** écrire `simulateur.py` (serveur `asyncio.start_server`,
  HTTP minimal).
- [ ] **Étape 4 :** lancer, attendu : 3 réussis.
- [ ] **Étape 5 : commit** `feat: bateau simule pour developper sans le bateau`.

### Tâche 9 : lien avec le bateau

**Fichiers :**
- Créer : `hydro_serveur/flux.py`, `tests/test_flux.py`.

**Interfaces :**
- Utilise : `evenements.lire_ligne` ; `simulateur.Simulateur` (dans les
  tests).
- Produit :
  ```python
  SILENCE_S = 10.0
  SONDAGE_S = 300.0
  DUREE_PHOTO_MS = 1000
  class AnalyseurSSE:
      def ligne(self, ligne: str) -> str | None     # rend le contenu "data" complet a la ligne vide
  class Photo:
      def est_photo(self, ev: dict, maintenant_ms: int) -> bool
  def faut_il_rester(reseau: str | None, direct_public: bool, spectateurs: int) -> bool
  def delai_reconnexion(echecs: int) -> float
  @dataclass
  class EtatLien:
      connecte: bool = False
      reseau: str | None = None
      dernier_ms: int | None = None
  class Lien:
      def __init__(self, url: str, sur_evenement: Callable[[dict, bool], None],
                   sur_etat: Callable[[EtatLien], None], decision: Callable[[str | None], bool],
                   maintenant: Callable[[], int], silence_s: float = SILENCE_S,
                   sondage_s: float = SONDAGE_S) -> None
      etat: EtatLien
      reveil: asyncio.Event
      async def tourner(self) -> None
  ```
- **Règles :**
  - **`AnalyseurSSE`**
    - Les lignes `data:` (suivies d'un espace ou non) s'accumulent.
    - À la ligne vide, il rend les données jointes par `"\n"`, ou `None`
      s'il n'y en avait pas.
    - Il ignore `retry:`, `event:`, `id:` et les lignes qui commencent
      par `:`.
  - **`Photo`**
    - Le premier événement fixe `t0`.
    - Un événement fait partie de la photo tant que
      `maintenant - t0 <= DUREE_PHOTO_MS` et que sa clé (`t`, ou
      `bms<id>`) n'a pas déjà été vue.
    - Dès le premier `False`, la photo est finie pour de bon.
  - **`faut_il_rester`** : `True` si `reseau in ("wifi", "filaire")`, ou
    si `direct_public`, ou si `spectateurs > 0`.
  - **`delai_reconnexion`** : 0 pour 0 échec, sinon
    `min(30, 2 ** (echecs - 1))`.
  - **`Lien.tourner`** (boucle sans fin) :
    1. `GET url` en flux avec `httpx`, délai de connexion 10 s, délai de
       lecture `silence_s`.
    2. **En cas d'échec** (exception ou statut différent de 200) :
       `etat.connecte = False`, puis `sur_etat`. On compte un échec de
       plus et on attend `delai_reconnexion(echecs)` ou `reveil`.
    3. **Une fois connecté** : remise à zéro des échecs,
       `etat.connecte = True`, `sur_etat`, puis une nouvelle `Photo`.
    4. **Pour chaque événement :**
       - `ev["ts"] = maintenant()` ;
       - `p = photo.est_photo(ev, ts)` ;
       - si `t == "reseau"` : `etat.reseau = ev.get("actif")` ;
       - si ce n'est pas la photo : `etat.dernier_ms = ts` ;
       - `sur_evenement(ev, p)` ;
       - une fois la photo finie, si `decision(etat.reseau)` est faux : on
         ferme et on passe en sondage.
    5. **Fin de connexion** (silence, fermeture ou sondage) :
       `etat.connecte = False`, `sur_etat`. On attend ensuite `sondage_s`
       si on est en sondage, sinon 1 s, en se réveillant plus tôt si
       `reveil` est mis. `reveil` est vidé après chaque attente.

**Étapes :**
- [ ] **Étape 1 : tests qui échouent**
  ```python
  def test_analyseur():
      a = AnalyseurSSE()
      assert [a.ligne(l) for l in ["retry: 1000", "", ": rien", 'data: {"t":"hb"}', ""]] == [None, None, None, None, '{"t":"hb"}']
      assert [a.ligne(l) for l in ["data:a", "data: b", ""]] == [None, None, "a\nb"]

  def test_photo():
      p = Photo()
      assert p.est_photo({"t": "imu"}, 0) and p.est_photo({"t": "gps"}, 10)
      assert not p.est_photo({"t": "imu"}, 20)
      assert not p.est_photo({"t": "sim"}, 30)
      q = Photo(); q.est_photo({"t": "imu"}, 0)
      assert not q.est_photo({"t": "gps"}, 1500)

  def test_faut_il_rester():
      assert faut_il_rester("wifi", False, 0) and faut_il_rester("filaire", False, 0)
      assert not faut_il_rester("4g", False, 0) and not faut_il_rester(None, False, 0)
      assert faut_il_rester("4g", True, 0) and faut_il_rester("4g", False, 1)

  def test_delai_reconnexion():
      assert [delai_reconnexion(i) for i in range(8)] == [0, 1, 2, 4, 8, 16, 30, 30]

  def test_lien_wifi_reste():
      # simulateur reseau "wifi", imu emis avant la connexion ; Lien(decision=lambda r: faut_il_rester(r, False, 0))
      # -> les evenements de la photo arrivent avec photo=True ; un imu emis ensuite arrive avec photo=False ;
      #    etat.connecte True et etat.reseau == "wifi" apres 0.5 s
      ...

  def test_lien_4g_sonde(tmp_path):
      # simulateur reseau "4g" en lecture=False, sondage_s=0.3 ; une tache emet un "hb" toutes les 0.1 s
      # -> au bout de 1.2 s : sim.connexions >= 2 et sur_etat a recu connecte False au moins une fois
      ...

  def test_reveil():
      # simulateur "4g", sondage_s=60 ; apres la 1re deconnexion, reveil.set() -> sim.connexions == 2 en moins de 1 s
      ...

  def test_silence():   # point a surveiller 4
      # simulateur sans aucun evenement (lecture=False) ; silence_s=0.3
      # -> en moins de 1.5 s, sur_etat a recu connecte True puis connecte False, et sim.connexions >= 2
      ...
  ```
- [ ] **Étape 2 :** lancer, attendu : ÉCHEC.
- [ ] **Étape 3 :** écrire `flux.py`.
- [ ] **Étape 4 :** lancer, attendu : 8 réussis.
- [ ] **Étape 5 : commit** `feat: lien avec le bateau, menageant le forfait 4G`.

### Tâche 10 : sockets locaux

**Fichiers :**
- Créer : `hydro_serveur/local.py`, `tests/test_local.py`.

**Interfaces :**
- Produit :
  ```python
  TAILLE_MAX_LIGNE = 65536
  async def ouvrir_serveur(adresse: str, sur_client, groupe: str | None = None) -> asyncio.Server
  async def connecter(adresse: str) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]
  def adresse_reelle(serveur: asyncio.Server, adresse: str) -> str   # "tcp:127.0.0.1:0" -> port reel
  class Canal:
      def __init__(self, taille_file: int = 1000) -> None
      def publier(self, ev: dict) -> None
      def oublier(self) -> None
      async def servir(self, reader, writer) -> None
      @property
      def abonnes(self) -> int: ...
  class Commandes:
      def __init__(self, gestionnaires: dict[str, Callable[[dict], Awaitable[dict]]]) -> None
      async def servir(self, reader, writer) -> None
  ```
- **Règles :**
  - **Adresses**
    - Format : `tcp:HOTE:PORT` ou `unix:/chemin`.
    - Tout autre format lève `ValueError`, de même que `unix:` sous
      Windows.
    - Pour `unix:` : l'ancien fichier est supprimé, le nouveau prend le
      mode `0o660` et le `groupe` (`os.chown`) s'il est donné.
  - **Format des messages** : une ligne JSON
    `json.dumps(ev, ensure_ascii=False, separators=(",", ":")) + "\n"`,
    en UTF-8.
  - **`Canal`**
    - `publier` garde le dernier événement par clé (`t`, ou `bms<id>`) et
      le pousse dans la file de chaque abonné (`put_nowait`).
    - Un abonné dont la file est pleine est retiré et sa connexion
      fermée.
    - `servir` envoie d'abord les derniers événements, puis le direct.
    - `oublier` vide les derniers événements.
  - **`Commandes`**
    - Une requête par ligne, plusieurs requêtes possibles par connexion.
    - JSON invalide : `{"ok": false, "erreur": "json invalide"}`.
    - `cmd` absent ou inconnu :
      `{"ok": false, "erreur": "commande inconnue"}`.
    - Exception du gestionnaire (`KeyError`, `TypeError`, `ValueError`,
      ou toute erreur de `importation` et `sorties`) :
      `{"ok": false, "erreur": str(e)}`.
    - Succès : `{"ok": true, **resultat}`.
    - Ligne de plus de `TAILLE_MAX_LIGNE` : la connexion est fermée.

**Étapes :**
- [ ] **Étape 1 : tests qui échouent** (adresses `tcp:127.0.0.1:0`)
  ```python
  def test_canal_photo_puis_direct():
      # publier imu puis gps ; un client se connecte -> lit 2 lignes (imu, gps) ;
      # publier imu2 -> le client lit imu2 ; canal.abonnes == 1
      ...

  def test_canal_oublier():
      # publier imu ; oublier() ; un nouveau client ne recoit rien en 0.2 s
      ...

  def test_abonne_lent_retire():
      # taille_file=10 ; un client qui ne lit jamais ; 2000 evenements de 10 ko publies
      # (avec await asyncio.sleep(0) entre chaque) -> canal.abonnes == 0
      ...

  def test_commandes():
      async def ping(d): return {"pong": d["x"]}
      # sur une meme connexion :
      #   '{"cmd":"ping","x":1}' -> {"ok": True, "pong": 1}
      #   'pas du json'          -> {"ok": False, "erreur": "json invalide"}
      #   '{"cmd":"zut"}'        -> {"ok": False, "erreur": "commande inconnue"}
      #   '{"cmd":"ping"}'       -> ok False
      #   '{"cmd":"ping","x":2}' -> {"ok": True, "pong": 2}
      ...

  def test_adresse_mal_formee():
      with pytest.raises(ValueError):
          asyncio.run(ouvrir_serveur("http://x", lambda r, w: None))

  @pytest.mark.skipif(sys.platform == "win32", reason="unix seulement")
  def test_unix(tmp_path):
      # serveur unix:<tmp>/s.sock -> stat mode & 0o777 == 0o660 ; connecter() marche
      ...
  ```
- [ ] **Étape 2 :** lancer, attendu : ÉCHEC.
- [ ] **Étape 3 :** écrire `local.py`.
- [ ] **Étape 4 :** lancer, attendu : 6 réussis (5 sous Windows).
- [ ] **Étape 5 : commit** `feat: sockets locaux du collecteur`.

### Tâche 11 : le collecteur

**Fichiers :**
- Créer : `hydro_serveur/collecteur.py`, `hydro_serveur/commande.py`,
  `tests/test_collecteur.py`.

**Interfaces :**
- Utilise : tout ce qui précède.
- Produit :
  ```python
  SPECTATEUR_MS = 30_000
  PERIODE_ECRITURE_S = 2.0
  PERIODE_IMPORT_S = 10.0
  PERIODE_SORTIES_S = 60.0
  class Collecteur:
      def __init__(self, config: Config, maintenant: Callable[[], int] = maintenant_ms,
                   silence_s: float = SILENCE_S, sondage_s: float = SONDAGE_S) -> None
      adresses: dict[str, str]       # "complet", "public", "commandes" -> adresse reelle apres demarrer
      async def demarrer(self) -> None
      async def arreter(self) -> None
      async def vider(self) -> None
      async def importer_dossier(self, attendre_stable: bool) -> list[dict]
  def main(argv: list[str] | None = None) -> None     # --config, defaut /etc/hydro-serveur/serveur.conf

  # commande.py
  async def envoyer(adresse: str, requete: dict) -> dict
  def main(argv: list[str] | None = None) -> int   # python -m hydro_serveur.commande [--config C] '<json>' ; 0 si "ok"
  ```
- **Fonctionnement :**
  - **`demarrer`**
    - Ouvre `complet.db` (`base.ouvrir`) et `public.db`
      (`public.ouvrir_public`).
    - Relit `direct_public` (`"1"` ou `"0"`) et `direct_public_depuis` dans
      les réglages.
    - Ouvre les trois sockets : `Canal` complet, `Canal` public,
      `Commandes`.
    - Lance `Lien` avec
      `decision = lambda r: faut_il_rester(r, direct_public, spectateurs actifs)`,
      puis les tâches périodiques.
  - **`sur_evenement(ev, photo)`**
    - Toujours : `canal_complet.publier(ev)`.
    - Si le Direct public est allumé : chaque sortie de
      `filtre.filtrer(ev)` part vers `canal_public.publier`.
    - Si ce n'est pas la photo : l'événement va dans le tampon.
  - **`sur_etat(etat)`** : crée
    `{"t":"liaison","ts","connecte","reseau","dernier_ms"}` ; l'envoie au
    canal complet, au canal public s'il est allumé (après filtre), et au
    tampon.
  - **`vider`** (toutes les 2 s)
    - Écrit le tampon : `inserer(..., "direct")`. Les événements
      `liaison` et `direct` sont écrits avec la source `"serveur"`.
    - Si le Direct public est allumé : `inserer_public` des sorties du
      filtre.
  - **Toutes les 60 s**
    - `sorties.mettre_a_jour(maintenant - 3_600_000, maintenant, fuseau)` ;
    - oubli des spectateurs muets depuis plus de 30 s ;
    - `importer_dossier(attendre_stable=True)` toutes les 10 s.
  - **`importer_dossier`**
    - Prend chaque fichier du dossier d'import. Avec
      `attendre_stable=True`, seulement ceux dont la taille n'a pas bougé
      depuis le passage précédent.
    - Appelle `importation.importer`, puis `sorties.mettre_a_jour` et
      `public.rafraichir` sur chaque plage, et retire le fichier du
      dossier d'import.
    - En cas d'`ErreurImport` : le fichier va dans `import/refuses/`.
    - Rend une liste de `{"nom", "statut", "fichier_id"}` ; pour un refus,
      `statut` vaut `"refuse"` et `"erreur"` est ajouté.
- **Commandes** :
  - Les types sont vérifiés : une erreur lève
    `TypeError("<cle> : entier attendu")` ou équivalent.
  - Un booléen n'est jamais pris pour un entier.

  | Commande | Paramètres | Effet | Réponse |
  |---|---|---|---|
  | `etat` | | | `liaison: {connecte, reseau, dernier_ms}`, `direct_public`, `spectateurs` |
  | `direct_public` | `allume: bool` | voir ci-dessous | `direct_public`, `sortie` (id ou `null`) |
  | `spectateur` | `id: str` | note l'heure ; `reveil.set()` si c'est le premier spectateur actif | `{}` |
  | `importer` | | `importer_dossier(attendre_stable=False)` | `resultats` |
  | `fichiers` | | | `fichiers` |
  | `dater` | `fichier: int`, `debut_ms: int` | `importation.dater`, puis `mettre_a_jour` et `rafraichir` sur les plages | `plages` |
  | `sorties` | | | `sorties` |
  | `sortie_publier` | `id: int`, `publiee: bool` | `sorties.publier`, puis `rafraichir` sur la sortie | `{}` |
  | `sortie_modifier` | `id: int`, `nom` ?, `debut_ms` ?, `fin_ms` ? | `rafraichir` sur l'ancienne puis la nouvelle période | `{}` |

  `direct_public` :
  - **Allumé** : réglages `"1"` et `depuis = maintenant`, événement
    `{"t":"direct","allume":true}` sur les deux canaux, `reveil.set()`.
  - **Éteint** :
    1. `vider()` ;
    2. `sortie = creer_direct(depuis, maintenant)` ;
    3. réglage `"0"` ;
    4. `rafraichir(depuis, maintenant, direct_depuis_ms=None)` ;
    5. `canal_public.oublier()` ;
    6. événement `{"t":"direct","allume":false}` sur les deux canaux.

**Étapes :**
- [ ] **Étape 1 : tests qui échouent**

  Chaque test utilise une `Config` construite dans `tmp_path` : adresses
  `tcp:127.0.0.1:0`, aucun groupe, et un `Simulateur` comme bateau.
  ```python
  def test_direct_stocke_et_rediffuse(tmp_path):
      # sim "wifi" ; collecteur demarre ; client sur adresses["complet"] ;
      # sim.emettre(imu) -> le client le recoit ; apres vider() : >= 1 ligne imu source "direct" dans complet.db
      ...

  def test_public_muet_quand_eteint(tmp_path):
      # client sur adresses["public"] ne recoit rien en 0.5 s malgre des gps emis ; public.db sans gps apres vider()
      ...

  def test_direct_public(tmp_path):
      # envoyer {"cmd":"direct_public","allume":true} -> client public recoit {"t":"direct","allume":true...}
      # puis le gps emis (sans champ d'energie) ; vider() -> gps dans public.db ;
      # {"cmd":"direct_public","allume":false} -> reponse sortie non nulle ;
      # {"cmd":"sorties"} -> une sortie publiee dont le nom commence par "Direct du "
      ...

  def test_commandes_mal_formees(tmp_path):   # point a surveiller 5
      for requete in ({"cmd": "direct_public", "allume": "oui"}, {"cmd": "dater"},
                      {"cmd": "dater", "fichier": True, "debut_ms": 1},
                      {"cmd": "sortie_publier", "id": 999, "publiee": True}):
          assert (await envoyer(adresse, requete))["ok"] is False
      assert (await envoyer(adresse, {"cmd": "etat"}))["ok"] is True

  def test_import_dossier(tmp_path):
      # boite synthetique + "photo.jpg" dans dossier_import ; {"cmd":"importer"} ->
      # un resultat "importe" et un "refuse" ; dossier_import ne contient plus que refuses/photo.jpg ;
      # le fichier est dans dossier_archive ; {"cmd":"sorties"} -> [] (2 s de mouvement seulement,
      # sous DUREE_MIN_MS)
      ...

  def test_spectateur_reveille(tmp_path):
      # sim "4g", sondage_s=60 ; apres la 1re deconnexion, {"cmd":"spectateur","id":"a"}
      # -> en moins de 1 s, etat.liaison.connecte True et le reste 0.5 s
      ...
  ```
- [ ] **Étape 2 :** lancer, attendu : ÉCHEC.
- [ ] **Étape 3 :** écrire `collecteur.py` et `commande.py`.
- [ ] **Étape 4 :** lancer toute la suite :
  `python -m pytest -v`. Attendu : tout réussi.
- [ ] **Étape 5 : commit** `feat: collecteur du serveur sol`.

### Tâche 12 : installation sur la Pi

**Fichiers :**
- Modifier : `2026-2027/serveur/installer.sh`.
- Créer :
  - `2026-2027/serveur/systemd/hydro-collecteur.service`
  - `systemd/hydro-sauvegarde.service`, `systemd/hydro-sauvegarde.timer`

**Interfaces :** utilise `python -m hydro_serveur.collecteur --config ...`
et `python -m hydro_serveur.commande`.

**Ce qu'il faut ajouter à `installer.sh`.** Le script doit toujours pouvoir
être relancé sans risque.

- **En tête :**
  - `BATEAU_TS=${BATEAU_TS:-100.117.22.0}` ;
  - `ICI=$(cd "$(dirname "$0")" && pwd)`.
- **Nouvelle section « Utilisateurs du serveur sol », avant le
  pare-feu** :
  - les groupes système `hydro-complet`, `hydro-public`,
    `hydro-commandes` et `hydro-import` (`groupadd --system -f`) ;
  - l'utilisateur `hydro-collecte` : système, sans dossier personnel,
    shell `/usr/sbin/nologin`, groupe à son nom ;
  - `$UTILISATEUR` ajouté à `hydro-complet`, `hydro-commandes` et
    `hydro-import`.
- **Pare-feu** :
  - Le heredoc garde ses guillemets. Le repère `__BATEAU_TS__` y est
    remplacé par `sed`.
  - Nouvelle chaîne :
    ```
    chain sortie {
        type filter hook output priority filter; policy accept;
        meta skuid "hydro-collecte" oif lo accept
        meta skuid "hydro-collecte" ip daddr __BATEAU_TS__ tcp dport 80 accept
        meta skuid "hydro-collecte" drop
    }
    ```
- **Nouvelle section « Serveur sol : collecteur »** :
  - `apt-get install python3-venv sqlite3` ;
  - le code :
    - `/opt/hydro-serveur/hydro_serveur` remplacé par une copie de
      `$ICI/hydro_serveur`, sans `__pycache__` ;
    - `requirements.txt` copié ;
    - environnement `/opt/hydro-serveur/venv`, créé s'il manque ;
    - `pip install -r requirements.txt` ;
  - la configuration :
    - `/etc/hydro-serveur` en 0755 ;
    - `serveur.conf` en 0644, copié depuis l'exemple seulement s'il est
      absent, avec la ligne `flux` remplie par `BATEAU_TS` ;
  - les dossiers de données :

    | Dossier | Propriétaire et groupe | Mode |
    |---|---|---|
    | `/var/lib/hydro-serveur` | `hydro-collecte:hydro-collecte` | 0755 |
    | `complet/` | `hydro-collecte:hydro-complet` | 2750 |
    | `public/` | `hydro-collecte:hydro-public` | 2750 |
    | `boite-noire/` | `hydro-collecte:hydro-complet` | 2750 |
    | `import/` et `import/refuses/` | `hydro-collecte:hydro-import` | 2770 |
    | `sauvegarde/` | `hydro-collecte:hydro-complet` | 2750 |

    Le bit setgid (le 2 en tête) est indispensable : sans lui, les bases
    et leurs fichiers `-wal` et `-shm` prendraient le groupe
    `hydro-collecte`, et ni la console ni Grafana ne pourraient les
    lire.
  - les unités systemd copiées, puis `daemon-reload`,
    `enable --now hydro-collecteur hydro-sauvegarde.timer` et
    `restart hydro-collecteur`.

**`hydro-collecteur.service`** :
```ini
[Unit]
Description=Serveur sol : collecteur
After=network-online.target tailscaled.service
Wants=network-online.target

[Service]
User=hydro-collecte
Group=hydro-collecte
SupplementaryGroups=hydro-complet hydro-public hydro-commandes hydro-import
Environment=PYTHONPATH=/opt/hydro-serveur
WorkingDirectory=/opt/hydro-serveur
ExecStart=/opt/hydro-serveur/venv/bin/python -m hydro_serveur.collecteur --config /etc/hydro-serveur/serveur.conf
RuntimeDirectory=hydro-serveur
RuntimeDirectoryMode=0755
UMask=0027
Restart=always
RestartSec=5
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
ReadWritePaths=/var/lib/hydro-serveur
CapabilityBoundingSet=
RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6

[Install]
WantedBy=multi-user.target
```

**Sauvegarde :**
- `hydro-sauvegarde.service` : `Type=oneshot`, `User=hydro-collecte` ;
  `ExecStart=/bin/sh -c 'sqlite3 /var/lib/hydro-serveur/complet/complet.db ".backup /var/lib/hydro-serveur/sauvegarde/complet-$(date +%%u).db"'`.
  Cela fait sept copies tournantes, une par jour de la semaine.
- `hydro-sauvegarde.timer` : `OnCalendar=*-*-* 03:30`, `Persistent=true`.

**Étapes** (`sudo` demande le mot de passe : l'utilisateur lance
l'installation, ou tape `sudo -v` dans sa session SSH sur la Pi juste
avant) :
- [ ] **Étape 1 :** écrire les trois unités et compléter `installer.sh` ;
  `bash -n installer.sh`, attendu : aucune sortie.
- [ ] **Étape 2 : commit et push**
  `feat: installation du collecteur sur la Pi serveur`, puis
  `git pull --ff-only` dans le dépôt de la Pi.
- [ ] **Étape 3 :** sur la Pi, `sudo ./installer.sh`. Attendu :
  « Termine. ».
- [ ] **Étape 4 : vérifications sur la Pi**
  - `systemctl is-active hydro-collecteur hydro-sauvegarde.timer` →
    `active active`.
  - `journalctl -u hydro-collecteur -n 30` → aucune trace d'exception.
  - `ls -l /run/hydro-serveur/` → trois sockets, groupes
    `hydro-complet`, `hydro-public` et `hydro-commandes`.
  - En `hydrovinci` (reconnecté pour prendre ses nouveaux groupes) :
    copier `boite_000001_20261212-195919.jsonl` (depuis le PC, par `scp`)
    dans `/var/lib/hydro-serveur/import/`, puis
    `PYTHONPATH=/opt/hydro-serveur /opt/hydro-serveur/venv/bin/python -m hydro_serveur.commande --config /etc/hydro-serveur/serveur.conf '{"cmd":"importer"}'`
    → statut `importe`.
  - `sqlite3 -readonly /var/lib/hydro-serveur/complet/complet.db "select count(*) from imu"`
    → plus de 0. Cela vérifie qu'un autre utilisateur lit bien la base en
    WAL.
  - `sudo -u hydro-collecte curl -m 3 -sS https://example.com` → échec :
    le pare-feu bloque la sortie.
  - Commande `etat` → `liaison.connecte` est faux tant que le bateau est
    éteint.
- [ ] **Étape 5 : essai avec le bateau simulé**
  1. Lancer en `hydrovinci` :
     `python -m hydro_serveur.simulateur --fichier <fichier> --port 8090 --vitesse 10 --boucle --reseau wifi`.
  2. Mettre `flux = http://127.0.0.1:8090/flux` dans `serveur.conf`, puis
     `sudo systemctl restart hydro-collecteur`.
  3. Attendu : `etat` → `connecte` vrai, et `select count(*) from imu`
     augmente.
  4. Remettre l'adresse du bateau, redémarrer le collecteur, arrêter le
     simulateur par son PID.
- [ ] **Étape 6 :** `sudo systemctl start hydro-sauvegarde`, puis
  `ls /var/lib/hydro-serveur/sauvegarde/` → `complet-<jour>.db`.
