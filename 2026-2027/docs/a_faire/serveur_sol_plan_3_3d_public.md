# Serveur sol, plan 3 : vue 3D, site public, ouverture

**But :** voir le bateau naviguer en 3D, dans la console et sur un site
public. Le site montre le direct quand le Direct public est allumé, et le
rejeu des sorties publiées. Tout est prêt pour l'ouvrir sur Internet quand
l'équipe le décidera ; rien n'est ouvert par ce plan.

**Conception :** `serveur_sol.md` (validée le 2026-12-15). Plans 1 et 2 : faits.

**Décisions de l'équipe (2026-12-16) :**
- relief et three.js téléchargés, servis ensuite par la Pi ;
- modèle 3D simple pour l'instant, le modèle définitif viendra plus tard ;
- logo et couleurs repris de hydrovinci.fr ;
- nom de domaine pas encore passé chez Cloudflare : le tunnel est préparé,
  pas activé.

## Architecture

- `hydro_serveur/commun/` : pages et bibliothèques partagées par la console
  et le site (carte, horloge, lissage, bateau 3D, modèle, MapLibre, three.js).
  Servi à la même adresse que les pages de chaque programme.
- `hydro_serveur/site/` : programme public, Starlette, `127.0.0.1:8082`,
  utilisateur système `hydro-site`.
  - Lit le canal public du collecteur et `public.db` en lecture seule.
  - N'a ni `complet.db`, ni le socket des commandes, ni sortie réseau.
- `carte/preparer_relief.py` : fabrique `relief.pmtiles` (bibliothèque
  standard de Python seulement).
- `carte/modele_bateau.py` : dessine `commun/modeles/bateau.glb`.

## Contraintes

- Celles du plan 2 (Python, langue, commits, tests, aucun CDN).
- **Mode 2D :** aucune bibliothèque 3D chargée.
- **Site public, fermé par défaut :** tant que le collecteur n'a pas annoncé
  « Direct public allumé », le site ne donne ni position ni trace du direct.
  Extinction ou perte du collecteur : la photo en mémoire est jetée.
- **Rejeu public :** seulement une sortie présente dans la table `sorties` de
  `public.db`, seulement dans ses bornes.
- **Aucune donnée d'énergie :** le site reconstruit chaque réponse à partir
  de champs nommés, en plus du filtre du collecteur.
- **Visiteurs :** pas de cookie, pas de traceur, aucun service extérieur
  (interdit aussi par la CSP). Adresse du visiteur gardée en mémoire
  seulement, pour limiter les abus.
- **Débit :** un état de quatre fois par seconde au plus, le même pour tous.

## Tâches

### 1. Pages communes et relief
- [x] `commun/`, servi par superposition de dossiers.
- [x] Empreintes SHA-256 de toutes les bibliothèques vérifiées par un test.
- [x] `preparer_relief.py` : tuiles Terrarium, fonds marins ramenés à 0 m,
  altitude au demi-mètre, une seule archive PMTiles.

### 2. Modèle du bateau
- [x] GLB en mètres, +Y vers le haut, avant vers +Z, origine au centre du
  bateau sur la ligne de flottaison. Même contrat pour le modèle définitif.

### 3. Vue 3D
- [x] `carte.js` garde son interface ; bouton 2D / 3D, choix retenu.
- [x] Vue inclinée, relief, ciel, bâtiments en volume, caméra derrière le bateau.
- [x] Bateau posé sur l'eau, orienté par cap, roulis et tangage ; agrandi de
  loin pour rester visible.
- [x] Mouvement continu en direct entre deux mesures GPS (`lissage.js`).
- [x] Échec de la 3D : retour en 2D avec un message.

### 4. Site public, serveur
- [x] `/api/direct` (SSE), `/api/trace`, `/api/sorties`, `/api/sorties/{id}`,
  `/api/sorties/{id}/tranches/{n}`.
- [x] Limites par visiteur et au total ; battement toutes les 15 s.
- [x] CSP stricte, compression, cache des fichiers fixes.

### 5. Site public, pages
- [x] Direct : bandeau d'état, vitesse, cap, roulis, tangage, panneau
  batteries fermé par défaut.
- [x] Rejeu : liste des sorties, barre de temps.
- [x] Textes regroupés dans un module, pour l'anglais plus tard.
- [x] Lisible sur téléphone.

### 6. Installation et ouverture
- [x] `hydro-site` : utilisateur, service, pare-feu, section `[site]`,
  publication Tailscale sur le port 8443 (équipe seulement).
- [x] `ouverture.sh` : état, Funnel (essai), tunnel Cloudflare. Lancé à la
  main, jamais par `installer.sh`.
- [x] État de `hydro-site` dans la page Santé.

### 7. Vérification
- [x] Suite complète sous `-W error` sur le PC.
- [x] Installation sur la Pi (`sudo ./installer.sh`), copie de `relief.pmtiles`,
  suite de tests.
- [ ] Essai de la 3D depuis un téléphone, et d'un vrai direct avec le bateau.
- [x] Essai au navigateur : 2D, 3D, direct, rejeu, téléphone, coupures.
- [x] Relecture de toute la branche.

## Points à surveiller

1. Direct éteint pendant qu'un visiteur regarde : sa page doit se vider, et
   `/api/trace` ne plus rien rendre.
2. Sortie retirée pendant un rejeu : la tranche suivante répond 404.
3. Page publique ouverte des heures : mémoire stable, reconnexion seule.
4. Appareil sans WebGL : message clair, chiffres toujours affichés.
5. Beaucoup de visiteurs : un visiteur lent ne freine pas les autres.

## Hors de ce plan

- Activation du tunnel Cloudflare : quand le DNS du domaine sera passé chez
  Cloudflare.
- Modèle 3D définitif, version anglaise.
- Grafana : plan 4.
