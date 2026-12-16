/*
 * Carte (MapLibre GL) en 2D ou en 3D : seul module qui dessine la carte, pour la console et
 * le site public.
 *   creerCarte(conteneur, { defaut, cle, surMode, surPointer }) ->
 *     { bateau(position, attitude), trace(points), traceComplete(points), cadrer(points),
 *       balises(liste), centrer(), retirer(), mode(), suivi() }
 *   defaut : "2d" ou "3d" au premier passage ; cle : nom sous lequel le navigateur retient le
 *   choix ; surMode(mode) : appelee a chaque changement de vue ou de suivi.
 *   position : { lat, lon } ou null (pas de position) ;
 *   attitude : { cap, roulis, tangage } en degres, comme les instruments les affichent
 *   (cap 0-360 vers l'est ; roulis > 0 : gite tribord ; tangage > 0 : avant haut), chacun
 *   null s'il est inconnu. La 2D n'utilise que le cap. La 3D accepte aussi hauteur : montee
 *   (> 0) ou descente du bateau sur l'eau, en metres ; sinon elle suit la vague dessinee.
 *   points : [[lon, lat], ...] dans l'ordre du temps ; un null coupe la ligne (trou de
 *   positions : rien n'est dessine entre les deux bouts).
 *   trace : ligne pleine (direct : sortie en cours ; rejeu : parcours deja fait).
 *   traceComplete : ligne pale sous la trace (rejeu : toute la periode) ; [] l'efface.
 *   balises : points du parcours, [{ nom, lat, lon, couleur }] (couleurs : COULEURS_BALISE) ;
 *   "retirer" ne les enleve pas. surPointer({ lat, lon }) : clic sur la carte, sans la deplacer.
 *   De loin, le bateau devient un simple point (ZOOM_POINT).
 *   retirer : enleve le bateau et les traces (autre sortie, ou plus rien a montrer).
 *   cadrer : montre tous les points et cesse de suivre le bateau (Suivre ou Centrer le refait).
 * 2D : vue de dessus, legere ; rien de la 3D n'est charge (ni three.js, ni modele, ni relief).
 * Suivre : la carte avance et tourne avec le bateau, vu de derriere en 3D, avant vers le haut
 * en 2D (une page qui dessine alors en continu le montre sans a-coups : suivi()). Zoomer ne
 * l'arrete pas ; tourner la vue a la main dure quelques secondes ; deplacer la carte l'arrete.
 * En service des le depart en 3D. "Centrer" suit le bateau, mais en 2D garde le nord en haut.
 * 3D : vue inclinee, relief, batiments en volume, bateau 3D (bateau3d.js). Si la 3D
 * ne demarre pas, retour en 2D avec un message. Vagues decoratives (eau3d.js, mer3d.js), avec
 * un bouton pour les couper ; ce choix vaut pour toutes les cartes du navigateur.
 * Donnees, servies tuile par tuile par le programme lui-meme (hydro_serveur/cartes.py) :
 * <donnees>/carte/fond.pmtiles et relief.pmtiles (3D). Sans eux : un fond uni ou plat, le bateau
 * et sa trace. Aucune requete vers l'exterieur.
 */
import * as maplibregl from "./lib/maplibre-gl.mjs";
import { ecartCap } from "./horloge.js";

const VUE_INITIALE = { center: [7.4246, 43.7384], zoom: 11 };   // Monaco
const ZOOM_ATTENTE_3D = 14.2;       // sans bateau : la ville et la mer
const ZOOM_BATEAU = 15;
const ZOOM_BATEAU_3D = 20.4;
const INCLINAISON_3D = 76;
const HAUTEUR_LIBRE_3D = 0.3;        // part du haut de la vue laissee au paysage
const HAUTEUR_LIBRE_SUIVI = 0.35;    // 2D, avant vers le haut : montrer surtout ce qui vient
const ZOOM_POINT = { "2d": 12, "3d": 15 };   // en dessous, le bateau est un point
const RAYON_BALISE_M = 0.9, HAUTEUR_BALISE_M = 1.8;
const ZOOM_BALISE_3D = 17.5;         // plus pres, la balise est un volume a sa vraie taille
const NOM_BALISE = { "2d": [0, -0.9],  // en 3D, le nom monte avec le volume qui grandit
  "3d": ["interpolate", ["exponential", 2], ["zoom"], ZOOM_BALISE_3D, ["literal", [0, -0.9]], 22, ["literal", [0, -11]]] };
export const COULEURS_BALISE = { jaune: "#ffd60a", orange: "#ff7a00", rouge: "#e03131",
  vert: "#2f9e44", blanc: "#ffffff", noir: "#212529" };
const FOND_UNI = "#dfe8ef";
const CIEL = { "sky-color": "#6fb2ee", "horizon-color": "#e3f0fa", "fog-color": "#dbe9f5",
  "sky-horizon-blend": 0.6, "horizon-fog-blend": 0.6, "fog-ground-blend": 0.85 };
// En 3D, la carte sert de decor : mer et terre plus soutenues que sur le fond clair
const COULEURS_3D = { water: "#3c8dc0", earth: "#dde2d0" };
const RAYON_DEGAGE_M = 60;           // 3D : pas de batiment entre le bateau et la camera
const PAS_DEGAGE_M = 20;             // deplacement du bateau avant de le refaire
const BATIMENTS = ["in", ["get", "kind"], ["literal", ["building", "building_part"]]];
const FINESSE_MAX = 2;               // pixels par point : au-dela, cher et invisible
const CONSTANTE_CAMERA_MS = 900;     // la camera tourne avec le bateau, en douceur
const CONSTANTE_RATTRAPAGE_MS = 250; // retour au bateau apres un geste
const RATTRAPAGE_MAX_DEG = 0.02;     // plus loin (2 km), le retour est immediat
const REGARD_MS = 4000;              // vue tournee a la main : duree avant de revenir derriere
const DUREE_MESSAGE_MS = 8000;
const ATTRIBUTION = '© <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a>';
const ATTRIBUTION_RELIEF = 'Relief : <a href="https://github.com/tilezen/joerd/blob/master/docs/attribution.md" target="_blank" rel="noopener">Terrain Tiles, SRTM, EU-DEM (Copernicus)</a>';

const SVG_BATEAU = '<svg viewBox="0 0 30 30" aria-hidden="true">' +
  '<path d="M15 2 L23 26 L15 21 L7 26 Z" fill="#d6336c" stroke="#fff" stroke-width="2" stroke-linejoin="round"/></svg>';

const scripts = new Map();      // deux cartes dans la console : chaque script une seule fois
function chargerScript(src) {
  if (!scripts.has(src)) {
    scripts.set(src, new Promise((ok, ko) => {
      const s = document.createElement("script");
      s.src = new URL(src, import.meta.url);
      s.onload = ok;
      s.onerror = () => { scripts.delete(src); ko(new Error("script introuvable : " + src)); };
      document.head.append(s);
    }));
  }
  return scripts.get(src);
}

/* Ce que le serveur a comme cartes : { fond: { version, zoom_max, bornes... }, relief: ... } */
let cartes = null;
function lireCartes() {
  cartes ??= fetch("/carte/index.json", { cache: "no-cache" })
    .then((r) => { if (!r.ok) throw new Error("cartes : " + r.status); return r.json(); })
    .catch((e) => { cartes = null; console.warn(e); return {}; });
  return cartes;
}
/* MapLibre veut des adresses completes */
function sourceTuiles(nom, { version, zoom_max, bornes }) {
  return { tiles: [`${location.origin}/carte/${nom}/${version}/{z}/{x}/{y}`], maxzoom: zoom_max,
    bounds: bornes };
}

function lireChoix(cle, defaut) {
  try {
    const v = cle && localStorage.getItem(cle);
    if (v === "2d" || v === "3d") return v;
  } catch { /* stockage refuse par le navigateur */ }
  return defaut;
}
function garderChoix(cle, mode) {
  try { if (cle) localStorage.setItem(cle, mode); } catch { /* idem */ }
}

const CLE_VAGUES = "vagues";
function lireVagues() {
  try {
    const v = localStorage.getItem(CLE_VAGUES);
    if (v) return v === "oui";
  } catch { /* stockage refuse */ }
  return !matchMedia("(prefers-reduced-motion: reduce)").matches;
}
function garderVagues(oui) {
  try { localStorage.setItem(CLE_VAGUES, oui ? "oui" : "non"); } catch { /* idem */ }
}

/* Style : un fond, puis les couches Protomaps (leur fond a elles est remplace par le notre) */
async function creerStyle() {
  const origine = location.origin;
  const style = {
    version: 8,
    glyphs: origine + "/lib/fonts/{fontstack}/{range}.pbf",
    sprite: origine + "/lib/sprites/light",
    sources: {},
    layers: [{ id: "fond", type: "background", paint: { "background-color": FOND_UNI } }],
  };
  const [{ fond }] = await Promise.all([lireCartes(), chargerScript("lib/basemaps.js")]);
  if (!fond) return style;
  const saveur = window.basemaps.namedFlavor("light");
  style.layers[0].paint["background-color"] = saveur.background;
  // sparse : la ou le detail manque, MapLibre agrandit la tuile du dessus
  style.sources.fond = { type: "vector", sparse: true, attribution: ATTRIBUTION,
    ...sourceTuiles("fond", fond) };
  style.layers.push(...window.basemaps.layers("fond", saveur, { lang: "fr" })
    .filter((c) => c.type !== "background"));
  return style;
}

function geojson(points) {
  const morceaux = [[]];
  for (const p of points) {
    if (p) morceaux[morceaux.length - 1].push(p);
    else if (morceaux[morceaux.length - 1].length) morceaux.push([]);
  }
  const lignes = morceaux.filter((m) => m.length >= 2);
  if (!lignes.length) return { type: "FeatureCollection", features: [] };
  return { type: "Feature", properties: {},
    geometry: { type: "MultiLineString", coordinates: lignes } };
}

/* Balises en deux sources : des points (pastille et nom) et des ronds (volume en 3D) */
function geojsonBalises(liste) {
  const point = [], rond = [];
  for (const { nom, lat, lon, couleur } of liste) {
    const properties = { nom, couleur: COULEURS_BALISE[couleur] ?? COULEURS_BALISE.jaune };
    point.push({ type: "Feature", properties, geometry: { type: "Point", coordinates: [lon, lat] } });
    const dLat = RAYON_BALISE_M / 111320, dLon = dLat / Math.cos((lat * Math.PI) / 180);
    const tour = Array.from({ length: 17 }, (_, i) => {
      const a = ((i % 16) * Math.PI) / 8;
      return [lon + dLon * Math.cos(a), lat + dLat * Math.sin(a)];
    });
    rond.push({ type: "Feature", properties, geometry: { type: "Polygon", coordinates: [tour] } });
  }
  return [point, rond].map((features) => ({ type: "FeatureCollection", features }));
}

/* Boutons de la carte : suivre le bateau, le remettre au centre, le passage 2D / 3D et, en 3D,
 * les vagues */
class Commandes {
  constructor(surSuivre, surCentrer, surMode, surVagues) {
    const bouton = (texte, titre, surClic) => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "bouton-centrer";
      b.textContent = texte;
      b.title = titre;
      b.addEventListener("click", surClic);
      return b;
    };
    this.suivre = bouton("Suivre", "Rester derrière le bateau, même quand il avance et tourne", surSuivre);
    this.suivre.hidden = true;             // montre des qu'une page donne un bateau
    this.centrer = bouton("Centrer", "Remettre le bateau au centre de la carte", surCentrer);
    this.mode = bouton("3D", "", surMode);
    this.eau = bouton("Vagues", "Vagues décoratives, dessinées d'après le tangage et le roulis mesurés", surVagues);
    this.eau.hidden = true;
  }
  onAdd() {
    this.div = document.createElement("div");
    this.div.className = "maplibregl-ctrl maplibregl-ctrl-group";
    this.div.append(this.suivre, this.centrer, this.mode, this.eau);
    return this.div;
  }
  onRemove() { this.div.remove(); }
  montrer(mode, enCours) {
    this.mode.textContent = enCours ? "3D…" : mode === "3d" ? "2D" : "3D";
    this.mode.disabled = enCours;
    this.mode.title = mode === "3d" ? "Vue de dessus, plus légère pour l'appareil" : "Vue en 3D";
    this.eau.hidden = mode !== "3d" || enCours;
  }
  suivi(oui) { this.suivre.setAttribute("aria-pressed", String(oui)); }
  vagues(oui) { this.eau.setAttribute("aria-pressed", String(oui)); }
}

export function creerCarte(conteneur, { defaut = "2d", cle = null, surMode = null, surPointer = null } = {}) {
  let carte = null;
  let prete = false;
  let chargee = false;        // sources et couches de la trace posees
  let suivre = true;          // la carte suit le bateau tant qu'on ne la deplace pas
  let cadree = false;         // premier cadrage sur le bateau fait
  let position = null, connue = null;      // actuelle (ou null), et derniere connue
  let points = [], complete = [];
  let attitude = { cap: null, roulis: null, tangage: null };
  let traceAJour = true, completeAJour = true;
  let parcours = [], parcoursAJour = true;      // balises
  let aCadrer = null;         // points a montrer des que la carte est prete
  let mode = "2d";
  let bateau3d = null;        // cree au premier passage en 3D
  let chargement3d = null;    // sa promesse
  let decor = false;          // couches de la 3D ajoutees au style
  let couches3d = [];         // couches du style montrees en 3D seulement
  let aplats = [];            // [couche, couleur en 2D, couleur en 3D]
  let etiquettes2d = [];      // noms de rues, commerces... : illisibles en vue inclinee
  let degage = null;          // centre du cercle sans batiments, et s'il en a retire
  let relief = false;         // le serveur a le relief
  let derriere = false;       // la carte tourne avec le bateau (3D : camera derriere lui)
  let demande = false;        // suivi demande par le bouton : garde en passant en 2D
  let rattraper = false;      // revenir en douceur au bateau, d'ou que soit la carte
  let retard = null;          // ce qu'il en reste, { lon, lat }
  let regard = 0;             // fin de la derniere rotation a la main
  let tourne = false;         // rotation a la main en cours
  let zoomAuCentre = false;
  let suite = 0;              // prochaine image demandee par la camera
  let geste = false;          // l'utilisateur zoome ou tourne : ne pas lui reprendre la camera
  let dernierCadre = 0;

  const element = document.createElement("div");
  element.className = "bateau-marque";
  element.innerHTML = SVG_BATEAU;
  const marqueur = new maplibregl.Marker({ element, rotationAlignment: "map", pitchAlignment: "map" });
  let marqueurPose = false;
  const rond = document.createElement("div");
  rond.className = "bateau-point";
  const point = new maplibregl.Marker({ element: rond });
  let pointPose = false;
  let perdu = false;

  const commandes = new Commandes(() => basculerSuivi(), () => centrer(), () => {
    const voulu = mode === "3d" ? "2d" : "3d";
    garderChoix(cle, voulu);
    changerMode(voulu);
  }, () => {
    vagues = !vagues;
    garderVagues(vagues);
    commandes.vagues(vagues);
    bateau3d?.vagues(vagues, vagues);
  });
  let vagues = lireVagues();
  commandes.vagues(vagues);
  function surLenteur() {
    vagues = false;                // pas retenu : le prochain passage reessaie
    commandes.vagues(false);
    messageCarte("Vagues coupées pour garder une carte fluide sur cet appareil.", DUREE_MESSAGE_MS);
  }

  function messageCarte(texte, duree = 0) {
    const m = document.createElement("div");
    m.className = duree ? "carte-message passager" : "carte-message";
    m.setAttribute("role", "status");
    m.textContent = texte;
    conteneur.append(m);
    if (duree) setTimeout(() => m.remove(), duree);
  }

  const suivi = () => suivre && derriere;

  /* Bouton et gestes d'apres l'etat du suivi : zoomer ne doit pas ecarter la carte du bateau */
  function refleter() {
    commandes.suivi(suivi());
    const auCentre = suivre && !!connue;
    if (!prete || auCentre === zoomAuCentre) return;
    zoomAuCentre = auCentre;
    for (const g of [carte.scrollZoom, carte.touchZoomRotate]) {
      g.disable();
      g.enable(auCentre ? { around: "center" } : undefined);
    }
  }

  /* Camera : centre sur le bateau ; tourne doucement pour rester derriere lui (2D sans suivi :
   * revient au nord). Redemande une image tant qu'elle n'est pas en place. */
  function suivreBateau() {
    const vue = { center: [position.lon, position.lat] };
    const mur = performance.now();
    const dt = Math.min(mur - dernierCadre, 1000);
    dernierCadre = mur;
    if (!cadree) {
      vue.zoom = Math.max(carte.getZoom(), mode === "3d" ? ZOOM_BATEAU_3D : ZOOM_BATEAU);
      if (mode === "3d" && attitude.cap !== null) vue.bearing = attitude.cap;
      cadree = true;
    } else if (!suivre || geste) {
      return;
    }
    let bouge = false;
    if (rattraper) {
      const c = carte.getCenter();
      retard = { lon: c.lng - position.lon, lat: c.lat - position.lat };
      if (Math.hypot(retard.lon, retard.lat) > RATTRAPAGE_MAX_DEG) retard = null;
      rattraper = false;
    }
    if (retard) {
      const k = Math.exp(-dt / CONSTANTE_RATTRAPAGE_MS);
      retard = { lon: retard.lon * k, lat: retard.lat * k };
      if (Math.hypot(retard.lon, retard.lat) < 1e-7) retard = null;      // 1 cm
      else { vue.center = [position.lon + retard.lon, position.lat + retard.lat]; bouge = true; }
    }
    const cap = derriere ? attitude.cap : mode === "2d" ? 0 : null;
    if (cap !== null && vue.bearing === undefined && mur - regard > REGARD_MS) {
      const ecart = ecartCap(carte.getBearing(), cap);
      vue.bearing = Math.abs(ecart) < 0.05 ? cap : carte.getBearing() + ecart * (1 - Math.exp(-dt / CONSTANTE_CAMERA_MS));
      bouge ||= Math.abs(ecart) >= 0.05;
    }
    carte.jumpTo(vue);
    if (bouge && !suite) suite = requestAnimationFrame(() => { suite = 0; appliquer(); });
  }

  /* Le bateau est montre par un point (de loin), le modele (3D) ou la fleche (2D). Position
   * perdue : il reste, pali, a la derniere connue */
  function montrerBateau() {
    const enPoint = !!connue && carte.getZoom() < ZOOM_POINT[mode];
    const enFleche = !!connue && !enPoint && mode === "2d";
    if (enPoint) point.setLngLat([connue.lon, connue.lat]);
    if (enFleche) marqueur.setLngLat([connue.lon, connue.lat]).setRotation(attitude.cap ?? 0);
    if (enPoint !== pointPose) { if (enPoint) point.addTo(carte); else point.remove(); }
    if (enFleche !== marqueurPose) { if (enFleche) marqueur.addTo(carte); else marqueur.remove(); }
    pointPose = enPoint;
    marqueurPose = enFleche;
    bateau3d?.montrer(mode === "3d", mode === "3d" && !!connue && !enPoint);
  }

  function appliquer() {
    refleter();
    if (!prete) return;
    const en3d = mode === "3d";
    if (position) {
      suivreBateau();
    }
    montrerBateau();
    if (perdu !== !position) {
      perdu = !position;
      for (const e of [element, rond]) e.classList.toggle("perdu", perdu);
      bateau3d?.perdu(perdu);
    }
    if (en3d) {
      if (position) { degagerBateau(); bateau3d?.placer(position, attitude); }
      carte.triggerRepaint();
    }
    if (!traceAJour) {
      carte.getSource("trace").setData(geojson(points));
      traceAJour = true;
    }
    if (!completeAJour) {
      carte.getSource("trace-complete").setData(geojson(complete));
      completeAJour = true;
    }
    if (!parcoursAJour) {
      const [pastilles, volumes] = geojsonBalises(parcours);
      carte.getSource("balises").setData(pastilles);
      carte.getSource("balises-volume").setData(volumes);
      parcoursAJour = true;
    }
    if (aCadrer) {
      const b = new maplibregl.LngLatBounds();
      for (const p of aCadrer) if (p) b.extend(p);
      aCadrer = null;
      carte.fitBounds(b, { padding: 40, maxZoom: 17, duration: 0 });
    }
  }

  /* three.js et le modele : longs a venir, demandes des que la 3D est voulue */
  function chargerBateau3d() {
    chargement3d ??= import("./bateau3d.js").then((m) => m.creerBateau3d({ couleurEau: COULEURS_3D.water, surLenteur }));
    chargement3d.catch(() => { chargement3d = null; });
    return chargement3d;
  }

  (async () => {
    if (lireChoix(cle, defaut) === "3d") chargerBateau3d();
    let style;
    try {
      style = await creerStyle();
    } catch (e) {
      console.warn("carte : fond indisponible", e);
      style = { version: 8, sources: {}, layers: [{ id: "fond", type: "background", paint: { "background-color": FOND_UNI } }] };
    }
    try {
      carte = new maplibregl.Map({
        container: conteneur, style, ...VUE_INITIALE,
        ...(position ? { center: [position.lon, position.lat] } : {}),
        pixelRatio: Math.min(window.devicePixelRatio || 1, FINESSE_MAX),
        refreshExpiredTiles: false, fadeDuration: 100,
        attributionControl: { compact: true },
        dragRotate: false, touchPitch: false, maxPitch: 0,
      });
    } catch (e) {
      console.warn("carte : MapLibre indisponible", e);
      messageCarte("Carte indisponible sur cet appareil (WebGL).");
      return;
    }
    carte.touchZoomRotate.disableRotation();
    carte.keyboard.disableRotation();
    carte.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");
    carte.addControl(commandes, "top-left");
    carte.on("dragstart", () => {
      suivre = demande = false;
      refleter();
    });
    // moveend : la carte glisse encore un peu apres le geste
    carte.on("dragend", () => carte.once("moveend", () => { if (mode === "2d" && !suivre) remettreAuNord(); }));
    carte.on("zoom", () => { if (prete) montrerBateau(); });
    if (surPointer) carte.on("click", (e) => surPointer({ lat: e.lngLat.lat, lon: e.lngLat.lng }));
    // originalEvent : geste de l'utilisateur, pas un mouvement fait par ce module
    for (const g of ["zoom", "rotate", "pitch"]) {
      carte.on(g + "start", (e) => {
        if (!e.originalEvent) return;
        geste = true;
        if (g === "rotate") tourne = true;
      });
      carte.on(g + "end", () => {
        if (geste) rattraper = true;
        geste = false;
        if (!tourne || g !== "rotate") return;
        tourne = false;
        regard = performance.now();
        setTimeout(appliquer, REGARD_MS + 50);
      });
    }
    new ResizeObserver(() => {
      carte.resize();
      carte.setPadding(margesVue());
    }).observe(conteneur);
    // L'appareil peut reprendre la carte graphique (page en arriere-plan, memoire). MapLibre
    // refait la carte a son retour, sauf la couche du bateau
    carte.on("webglcontextlost", () => {
      prete = false;
      bateau3d?.liberer();
    });
    carte.on("webglcontextrestored", () => {
      if (!chargee) return;
      if (carte.style?._loaded) reprendre(); else carte.once("style.load", reprendre);
    });
    // style.load et non load : la trace et la 3D n'attendent pas les tuiles
    carte.once("style.load", () => {
      chargee = true;
      // maxzoom : avec la valeur par defaut (18), MapLibre laisse l'ancienne trace sur le
      // relief aux zooms plus forts (son cache ne reconnait pas les tuiles agrandies)
      carte.addSource("trace-complete", { type: "geojson", data: geojson([]), maxzoom: 24 });
      carte.addLayer({ id: "trace-complete", type: "line", source: "trace-complete",
        layout: { "line-join": "round", "line-cap": "round" },
        paint: { "line-color": "#d6336c", "line-width": 3, "line-opacity": 0.3 } });
      carte.addSource("trace", { type: "geojson", data: geojson([]), maxzoom: 24 });
      carte.addLayer({ id: "trace", type: "line", source: "trace",
        layout: { "line-join": "round", "line-cap": "round" },
        paint: { "line-color": "#d6336c", "line-width": 3, "line-opacity": 0.85 } });
      ajouterBalises(!!style.glyphs);
      prete = true;
      parcoursAJour = false;
      traceAJour = false;
      completeAJour = false;
      appliquer();
      if (lireChoix(cle, defaut) === "3d") changerMode("3d");
    });
  })();

  function ajouterBalises(noms) {
    for (const s of ["balises", "balises-volume"]) {
      carte.addSource(s, { type: "geojson", data: geojson([]), maxzoom: 24 });
    }
    carte.addLayer({ id: "balises-volume", type: "fill-extrusion", source: "balises-volume",
      minzoom: ZOOM_BALISE_3D, layout: { visibility: "none" },
      paint: { "fill-extrusion-color": ["get", "couleur"], "fill-extrusion-height": HAUTEUR_BALISE_M } });
    carte.addLayer({ id: "balises", type: "circle", source: "balises",
      paint: { "circle-color": ["get", "couleur"], "circle-stroke-color": "#17202a",
        "circle-radius": ["interpolate", ["linear"], ["zoom"], 8, 3, 14, 7],
        "circle-stroke-width": ["interpolate", ["linear"], ["zoom"], 8, 1, 14, 2] } });
    if (noms) {
      carte.addLayer({ id: "balises-noms", type: "symbol", source: "balises", minzoom: 11,
        layout: { "text-field": ["get", "nom"], "text-font": ["Noto Sans Medium"], "text-size": 13,
          "text-anchor": "bottom", "text-offset": NOM_BALISE["2d"] },
        paint: { "text-color": "#17202a", "text-halo-color": "#ffffff", "text-halo-width": 1.6 } });
    }
  }

  function reprendre() {
    if (bateau3d) ajouterBateau3d(bateau3d);
    prete = true;
    traceAJour = completeAJour = parcoursAJour = false;
    if (decor) regler(mode === "3d", false);
    appliquer();
  }

  /* --- 3D --------------------------------------------------------------------------------- */

  /* Relief, ombrage et batiments en volume : ajoutes au premier passage en 3D, puis montres
   * ou caches */
  async function preparerDecor() {
    const { relief: donnees } = await lireCartes();
    if (!prete) throw new Error("contexte WebGL perdu");
    const ids = [];
    const couches = carte.getStyle().layers;
    relief = !!donnees;
    if (relief) {
      // tileSize double : quatre fois moins de tuiles, pour un relief aussi net a l'oeil
      const source = { type: "raster-dem", encoding: "terrarium", tileSize: 512,
        attribution: ATTRIBUTION_RELIEF, ...sourceTuiles("relief", donnees) };
      carte.addSource("relief", source);
      carte.addSource("relief-ombre", source);         // conseil de MapLibre : une source par usage
      const eau = couches.find((c) => c["source-layer"] === "water");
      carte.addLayer({ id: "relief-ombre", type: "hillshade", source: "relief-ombre",
        layout: { visibility: "none" },
        paint: { "hillshade-exaggeration": 0.45, "hillshade-shadow-color": "#4b5b52" } },
      eau ? eau.id : "trace-complete");
      ids.push("relief-ombre");
    }
    if (carte.getSource("fond")) {
      const etiquettes = couches.find((c) => c.type === "symbol");
      carte.addLayer({ id: "batiments-3d", type: "fill-extrusion", source: "fond",
        "source-layer": "buildings", minzoom: 14, layout: { visibility: "none" },
        filter: BATIMENTS,
        paint: { "fill-extrusion-color": "#fffaf0", "fill-extrusion-opacity": 0.95,
          "fill-extrusion-height": ["coalesce", ["get", "height"], 9],
          "fill-extrusion-base": ["coalesce", ["get", "min_height"], 0] } },
      etiquettes ? etiquettes.id : undefined);
      ids.push("batiments-3d");
    }
    aplats = couches.filter((c) => c.type === "fill" && COULEURS_3D[c["source-layer"]])
      .map((c) => [c.id, c.paint["fill-color"], COULEURS_3D[c["source-layer"]]]);
    etiquettes2d = couches.filter((c) => c.type === "symbol" && !/places|balises/.test(c.id)).map((c) => c.id);
    couches3d = ids;
    decor = true;
  }

  /* Batiments effaces autour du bateau : pres d'un quai ou en ville, ils le cacheraient. Le
   * filtre fait relire les tuiles : change seulement s'il y a des batiments a cet endroit. */
  function degagerBateau() {
    if (!couches3d.includes("batiments-3d")) return;
    const ici = new maplibregl.LngLat(position.lon, position.lat);
    const ecart = degage ? degage.centre.distanceTo(ici) : Infinity;
    if (ecart < PAS_DEGAGE_M) return;
    const distance = ["distance", { type: "Point", coordinates: ici.toArray() }];
    const proches = carte.querySourceFeatures("fond", { sourceLayer: "buildings",
      filter: ["<", distance, RAYON_DEGAGE_M] }).length > 0;
    // loin de l'ancien cercle, les tuiles d'ici ne sont pas encore lues : on ne sait pas
    if (proches || ecart > 10 * RAYON_DEGAGE_M || degage.actif) {
      carte.setFilter("batiments-3d", ["all", BATIMENTS, [">", distance, RAYON_DEGAGE_M]]);
    }
    degage = { centre: ici, actif: proches };
  }

  /* Sous les balises : la mer animee les voilerait */
  function ajouterBateau3d(b) {
    if (carte.getLayer("bateau-3d")) return;
    carte.addLayer(b.couche, "balises");
  }

  async function poserBateau3d() {
    const nouveau = await chargerBateau3d();
    if (!prete) throw new Error("contexte WebGL perdu");
    ajouterBateau3d(nouveau);
    if (connue) nouveau.placer(connue, attitude);      // meme si la position vient d'etre perdue
    nouveau.perdu(perdu);
    nouveau.vagues(vagues);
    bateau3d = nouveau;
    montrerBateau();
  }

  /* En 3D ou suivi, le bateau se place sous le milieu de la vue : le paysage garde le haut */
  function margesVue() {
    const part = mode === "3d" ? HAUTEUR_LIBRE_3D : suivi() ? HAUTEUR_LIBRE_SUIVI : 0;
    return { top: conteneur.clientHeight * part, bottom: 0, left: 0, right: 0 };
  }

  /* 2D : applique les marges sans que la carte bouge a l'ecran ; suivreBateau fait le reste */
  function changerMarges() {
    const padding = margesVue();
    const center = carte.unproject([conteneur.clientWidth / 2, (padding.top + conteneur.clientHeight) / 2]);
    carte.jumpTo({ center, padding });
    rattraper = true;
  }

  function remettreAuNord() {
    changerMarges();
    if (carte.getBearing()) carte.easeTo({ bearing: 0, duration: 400 });
  }

  /* cadrer = false : la camera reste ou elle est */
  function regler(mode3d, cadrer = true) {
    for (const id of couches3d) carte.setLayoutProperty(id, "visibility", mode3d ? "visible" : "none");
    for (const [id, en2d, en3d] of aplats) carte.setPaintProperty(id, "fill-color", mode3d ? en3d : en2d);
    montrerBateau();
    carte.setLayoutProperty("balises-volume", "visibility", mode3d ? "visible" : "none");
    if (carte.getLayer("balises-noms")) {
      carte.setLayoutProperty("balises-noms", "text-offset", NOM_BALISE[mode3d ? "3d" : "2d"]);
    }
    carte.setLayerZoomRange("balises", 0, mode3d ? ZOOM_BALISE_3D : 24);
    carte.setTerrain(mode3d && relief ? { source: "relief", exaggeration: 1 } : null);
    carte.setSky(mode3d ? CIEL : undefined);
    // au loin, la ou il n'y a plus de tuiles : une brume plutot que le fond de la page
    conteneur.style.backgroundColor = mode3d ? CIEL["fog-color"] : "";
    for (const id of etiquettes2d) carte.setLayoutProperty(id, "visibility", mode3d ? "none" : "visible");
    for (const g of [carte.dragRotate, carte.touchPitch]) if (mode3d) g.enable(); else g.disable();
    for (const g of [carte.touchZoomRotate, carte.keyboard]) {
      if (mode3d) g.enableRotation(); else g.disableRotation();
    }
    if (mode3d) carte.setLight({ anchor: "map", position: [1.2, 200, 35], intensity: 0.3 });
    if (!cadrer) return;
    derriere = mode3d || demande;
    if (mode3d) {
      carte.setMaxPitch(80);
      const ici = suivre ? connue : null;
      carte.jumpTo({ pitch: INCLINAISON_3D,
        padding: margesVue(), ...(ici ? { zoom: ZOOM_BATEAU_3D,
          center: [ici.lon, ici.lat], bearing: attitude.cap ?? 0 }
          : cadree ? {} : { zoom: ZOOM_ATTENTE_3D }) });
    } else {
      carte.jumpTo({ pitch: 0, bearing: suivi() ? attitude.cap ?? 0 : 0, padding: margesVue(),
        ...(suivre && connue ? { zoom: Math.min(carte.getZoom(), ZOOM_BATEAU) } : {}) });
      carte.setMaxPitch(0);
    }
  }

  let changement = false;
  async function changerMode(voulu) {
    if (!prete || changement || voulu === mode) return;
    changement = true;
    commandes.montrer(voulu, true);
    try {
      if (voulu === "3d" && !decor) await preparerDecor();
      mode = voulu;
      regler(voulu === "3d");
      if (voulu === "3d" && !bateau3d) {       // le paysage se charge pendant ce temps
        appliquer();
        await poserBateau3d();
      }
    } catch (e) {
      console.warn("carte : 3D indisponible", e);
      mode = "2d";
      try { regler(false); } catch { /* deja en 2D */ }
      messageCarte("Vue 3D indisponible sur cet appareil : carte en 2D.", DUREE_MESSAGE_MS);
    } finally {
      changement = false;
      commandes.montrer(mode, false);
    }
    surMode?.(mode);
    appliquer();
  }

  function basculerSuivi() {
    if (suivi()) {
      suivre = derriere = demande = false;
      if (prete && mode === "2d") remettreAuNord();
      refleter();
    } else {
      centrer(true);
    }
    surMode?.(mode);
  }

  function centrer(suivi = false) {
    suivre = true;
    demande = suivi;
    derriere = suivi || mode === "3d";
    regard = 0;
    refleter();
    if (!prete) return;
    // position perdue : la derniere connue, ou au moins la fin de la trace
    const fin = points.findLast((p) => p);
    const ici = connue ? [connue.lon, connue.lat] : fin;
    if (!ici) { messageCarte("Position du bateau inconnue pour l'instant.", DUREE_MESSAGE_MS / 2); return; }
    if (mode === "3d") {
      carte.jumpTo({ center: ici, pitch: INCLINAISON_3D,
        zoom: Math.max(carte.getZoom(), ZOOM_BATEAU_3D - 2), bearing: attitude.cap ?? carte.getBearing() });
      appliquer();
      return;
    }
    const zoom = Math.max(carte.getZoom(), suivi ? ZOOM_BATEAU : ZOOM_POINT["2d"]);
    changerMarges();
    if (position) {
      if (zoom !== carte.getZoom()) carte.jumpTo({ zoom });
      appliquer();
    } else {
      carte.easeTo({ center: ici, zoom, bearing: suivi ? attitude.cap ?? 0 : 0, duration: 400 });
    }
  }

  return {
    bateau(nouvelle, angles) {
      position = nouvelle;
      connue = nouvelle ?? connue;
      attitude = { cap: angles?.cap ?? null, roulis: angles?.roulis ?? null, tangage: angles?.tangage ?? null,
        hauteur: angles?.hauteur ?? null };
      commandes.suivre.hidden = false;
      appliquer();
    },
    trace(nouveaux) {
      points = nouveaux;
      traceAJour = false;
      appliquer();
    },
    traceComplete(nouveaux) {
      complete = nouveaux;
      completeAJour = false;
      appliquer();
    },
    cadrer(montres) {
      if (!montres.some((p) => p)) return;
      aCadrer = montres;
      cadree = true;
      suivre = demande = false;
      appliquer();
    },
    balises(liste) {
      if (JSON.stringify(liste) === JSON.stringify(parcours)) return;      // relue sans changement
      parcours = liste;
      parcoursAJour = false;
      appliquer();
    },
    centrer: () => centrer(),
    retirer() {
      position = connue = null;
      bateau3d?.retirer();
      points = []; complete = [];
      traceAJour = completeAJour = false;
      aCadrer = null;
      cadree = false;           // le prochain bateau sera cadre et suivi
      suivre = true;
      derriere = mode === "3d" || demande;
      retard = null;
      rattraper = false;
      appliquer();
    },
    mode: () => mode,
    suivi,
    moteur: () => carte,        // pages de verification seulement
  };
}
