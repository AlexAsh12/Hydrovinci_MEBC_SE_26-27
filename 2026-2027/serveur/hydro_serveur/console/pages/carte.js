/*
 * Carte 2D (MapLibre GL) : seul module qui dessine la carte. La vue 3D (plan 3) le
 * remplacera en gardant la meme interface :
 *   creerCarte(conteneur) -> { bateau(position, attitude), trace(points),
 *                              traceComplete(points), cadrer(points), centrer() }
 *   position : { lat, lon } ou null (pas de position) ;
 *   attitude : { cap, roulis, tangage } en degres, comme les instruments les affichent
 *   (cap 0-360 vers l'est ; roulis > 0 : gite tribord ; tangage > 0 : avant haut), chacun
 *   null s'il est inconnu. La 2D n'utilise que le cap ; roulis et tangage servent a la 3D.
 *   points : [[lon, lat], ...] dans l'ordre du temps ; un null coupe la ligne (trou de
 *   positions : rien n'est dessine entre les deux bouts).
 *   trace : ligne pleine (direct : sortie en cours ; rejeu : parcours deja fait).
 *   traceComplete : ligne pale sous la trace (rejeu : toute la periode) ; [] l'efface.
 *   cadrer : montre tous les points et cesse de suivre le bateau (Centrer le refait suivre).
 * Fond : <donnees>/carte/monde.pmtiles (monde, petits zooms) et zones.pmtiles (zones de
 * course et d'essai, dessinees par-dessus), servis par la console. Sans eux : un fond
 * uni, le bateau et sa trace. Aucune requete hors de la console.
 */
import * as maplibregl from "./lib/maplibre-gl.mjs";

const FICHIERS = ["monde", "zones"];          // dans cet ordre : zones par-dessus monde
const VUE_INITIALE = { center: [7.4246, 43.7384], zoom: 11 };   // Monaco
const ZOOM_BATEAU = 15;
const FOND_UNI = "#dfe8ef";
const ATTRIBUTION = '© <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a>';

const SVG_BATEAU = '<svg viewBox="0 0 30 30" aria-hidden="true">' +
  '<path d="M15 2 L23 26 L15 21 L7 26 Z" fill="#d6336c" stroke="#fff" stroke-width="2" stroke-linejoin="round"/></svg>';

function chargerScript(src) {
  return new Promise((ok, ko) => {
    const s = document.createElement("script");
    s.src = src;
    s.onload = ok;
    s.onerror = () => ko(new Error("script introuvable : " + src));
    document.head.append(s);
  });
}

/* GET d'un octet : HEAD n'est pas un GET, la garde d'origine de la console le refuse */
async function existe(url) {
  try {
    const r = await fetch(url, { headers: { Range: "bytes=0-0" }, cache: "no-store" });
    if (r.body) await r.body.cancel();
    return r.ok;
  } catch {
    return false;
  }
}

/* Style : un fond, puis les couches Protomaps de chaque fichier present (memes couches,
 * prefixees par la source ; le fond de chaque fichier est remplace par le notre) */
async function creerStyle() {
  const origine = location.origin;   // MapLibre veut des adresses completes
  const style = {
    version: 8,
    glyphs: origine + "/lib/fonts/{fontstack}/{range}.pbf",
    sprite: origine + "/lib/sprites/light",
    sources: {},
    layers: [{ id: "fond", type: "background", paint: { "background-color": FOND_UNI } }],
  };
  const presents = [];
  for (const nom of FICHIERS) {
    if (await existe(`/carte/${nom}.pmtiles`)) presents.push(nom);
  }
  if (!presents.length) return style;
  await Promise.all([chargerScript("lib/pmtiles.js"), chargerScript("lib/basemaps.js")]);
  maplibregl.addProtocol("pmtiles", new window.pmtiles.Protocol().tile);
  const saveur = window.basemaps.namedFlavor("light");
  style.layers[0].paint["background-color"] = saveur.background;
  for (const nom of presents) {
    style.sources[nom] = { type: "vector", url: `pmtiles://${origine}/carte/${nom}.pmtiles`,
      attribution: ATTRIBUTION };
    for (const couche of window.basemaps.layers(nom, saveur, { lang: "fr" })) {
      if (couche.type !== "background") style.layers.push({ ...couche, id: nom + "-" + couche.id });
    }
  }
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

/* Bouton "Centrer" : remet la carte sur le bateau et la fait suivre */
class ControleCentrer {
  constructor(surClic) { this.surClic = surClic; }
  onAdd() {
    this.div = document.createElement("div");
    this.div.className = "maplibregl-ctrl maplibregl-ctrl-group";
    const b = document.createElement("button");
    b.type = "button";
    b.className = "bouton-centrer";
    b.textContent = "Centrer";
    b.title = "Centrer la carte sur le bateau et le suivre";
    b.addEventListener("click", this.surClic);
    this.div.append(b);
    return this.div;
  }
  onRemove() { this.div.remove(); }
}

export function creerCarte(conteneur) {
  let carte = null;
  let prete = false;
  let suivre = true;          // la carte suit le bateau tant qu'on ne la deplace pas
  let cadree = false;         // premier cadrage sur le bateau fait
  let position = null, cap = null, points = [], complete = [];   // cap seul : vue de dessus
  let traceAJour = true, completeAJour = true;
  let aCadrer = null;         // points a montrer des que la carte est prete

  const element = document.createElement("div");
  element.className = "bateau-marque";
  element.innerHTML = SVG_BATEAU;
  const marqueur = new maplibregl.Marker({ element, rotationAlignment: "map", pitchAlignment: "map" });
  let marqueurPose = false;

  function messageCarte(texte) {
    const m = document.createElement("div");
    m.className = "carte-message";
    m.textContent = texte;
    conteneur.append(m);
  }

  function appliquer() {
    if (!prete) return;
    if (position) {
      marqueur.setLngLat([position.lon, position.lat]).setRotation(cap ?? 0);
      element.classList.toggle("perdu", false);
      if (!marqueurPose) { marqueur.addTo(carte); marqueurPose = true; }
      if (!cadree) {
        carte.jumpTo({ center: [position.lon, position.lat], zoom: Math.max(carte.getZoom(), ZOOM_BATEAU) });
        cadree = true;
      } else if (suivre) {
        carte.jumpTo({ center: [position.lon, position.lat] });
      }
    } else {
      element.classList.toggle("perdu", true);
    }
    if (!traceAJour) {
      carte.getSource("trace").setData(geojson(points));
      traceAJour = true;
    }
    if (!completeAJour) {
      carte.getSource("trace-complete").setData(geojson(complete));
      completeAJour = true;
    }
    if (aCadrer) {
      const b = new maplibregl.LngLatBounds();
      for (const p of aCadrer) if (p) b.extend(p);
      aCadrer = null;
      carte.fitBounds(b, { padding: 40, maxZoom: 17, duration: 0 });
    }
  }

  (async () => {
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
        attributionControl: { compact: true },
        dragRotate: false, pitchWithRotate: false, touchPitch: false, maxPitch: 0,
      });
    } catch (e) {
      console.warn("carte : MapLibre indisponible", e);
      messageCarte("Carte indisponible sur cet appareil (WebGL).");
      return;
    }
    carte.touchZoomRotate.disableRotation();
    carte.keyboard.disableRotation();
    carte.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");
    carte.addControl(new ControleCentrer(() => centrer()), "top-left");
    carte.on("dragstart", () => { suivre = false; });
    new ResizeObserver(() => carte.resize()).observe(conteneur);
    carte.on("load", () => {
      carte.addSource("trace-complete", { type: "geojson", data: geojson([]) });
      carte.addLayer({ id: "trace-complete", type: "line", source: "trace-complete",
        layout: { "line-join": "round", "line-cap": "round" },
        paint: { "line-color": "#d6336c", "line-width": 3, "line-opacity": 0.3 } });
      carte.addSource("trace", { type: "geojson", data: geojson([]) });
      carte.addLayer({ id: "trace", type: "line", source: "trace",
        layout: { "line-join": "round", "line-cap": "round" },
        paint: { "line-color": "#d6336c", "line-width": 3, "line-opacity": 0.85 } });
      prete = true;
      traceAJour = false;
      completeAJour = false;
      appliquer();
    });
  })();

  function centrer() {
    suivre = true;
    if (prete && position) carte.easeTo({ center: [position.lon, position.lat], duration: 400 });
  }

  return {
    bateau(nouvelle, attitude) {
      position = nouvelle;
      cap = attitude ? attitude.cap ?? null : null;   // roulis et tangage : ignores en 2D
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
      suivre = false;
      appliquer();
    },
    centrer,
  };
}
