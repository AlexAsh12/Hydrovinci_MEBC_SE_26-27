/*
 * Position simulee : sur l'ecran de ce membre seulement, la position GPS est remplacee par un
 * point choisi. Le cap, le roulis, le tangage, la hauteur et la vitesse restent les vraies
 * mesures, et le point avance a la vitesse mesuree. Rien n'est envoye : ni l'enregistrement,
 * ni le site public, ni le bateau ne changent. Le choix dure autant que l'onglet.
 */
import { el } from "./admin_outils.js";
import { lireLigne, montrer } from "./coordonnees.js";

export const LIEUX = [
  { nom: "Seine à Nanterre", lat: 48.9171, lon: 2.2152 },
  { nom: "Lac de Côme", lat: 45.8357, lon: 9.0868 },
  { nom: "Mer devant Monaco", lat: 43.7360, lon: 7.4330 },
];
const CLE = "position-simulee";
const VITESSE_MIN_MS = 0.3;          // a quai, la vitesse mesuree n'est jamais tout a fait nulle
const PAS_TRACE_M = 2;

/* surChange() : activee, deplacee ou arretee */
export function creerSimulation(racine, bandeau, surChange) {
  let point = null;                  // { nom, lat, lon }, ou null : vraie position
  let trace = [];
  let choisit = false;               // le prochain clic sur la carte place le bateau
  let dernier = 0;
  let montres = 0;

  try { point = JSON.parse(sessionStorage.getItem(CLE)); } catch { /* stockage refuse */ }

  const bascule = el("button", { type: "button", role: "switch", classe: "bascule",
    "aria-label": "Position simulée", surClic: () => placer(point ? null : LIEUX[0]) }, el("span"));
  const texte = el("small");
  const champ = el("input", { type: "text", placeholder: "43.7350 ; 7.4250", "aria-label": "Autre position" });
  const pointer = el("button", { type: "button", texte: "Choisir sur la carte",
    surClic: () => { choisit = !choisit; dessiner(); } });
  const boutons = LIEUX.map((l) => el("button", { type: "button", texte: l.nom, surClic: () => placer(l) }));
  const erreur = el("small", { classe: "erreur", role: "status" });
  const formulaire = el("form", { classe: "choix choix-simulation" }, ...boutons, pointer, champ,
    el("button", { type: "submit", texte: "Placer" }), erreur);
  formulaire.addEventListener("submit", (e) => {
    e.preventDefault();
    const r = lireLigne(champ.value);
    if (r.erreur) { erreur.textContent = r.erreur; return; }
    placer({ nom: r.nom || montrer(r.lat, r.lon), lat: r.lat, lon: r.lon });
  });
  racine.append(el("div", { classe: "interrupteur" }, bascule,
    el("div", {}, el("strong", { texte: "Position simulée" }), texte)), formulaire);

  function placer(nouveau) {
    point = nouveau && { ...nouveau };
    trace = point ? [[point.lon, point.lat]] : [];
    choisit = false;
    dernier = montres = 0;
    try {
      if (point) sessionStorage.setItem(CLE, JSON.stringify(point)); else sessionStorage.removeItem(CLE);
    } catch { /* idem */ }
    dessiner();
    surChange();
  }

  function dessiner() {
    erreur.textContent = "";
    bascule.setAttribute("aria-checked", String(!!point));
    texte.textContent = point ? "sur votre écran seulement ; inclinaison et vitesse réelles"
      : "place le bateau ailleurs, sur votre écran seulement";
    formulaire.hidden = !point;
    pointer.textContent = choisit ? "Cliquez sur la carte…" : "Choisir sur la carte";
    pointer.classList.toggle("choisi", choisit);
    boutons.forEach((b, i) => b.classList.toggle("choisi", point?.nom === LIEUX[i].nom));
    bandeau.hidden = !point;
    bandeau.textContent = point ? "Position simulée : " + point.nom : "";
  }

  if (point) trace = [[point.lon, point.lat]];
  dessiner();

  return {
    get active() { return !!point; },
    get trace() { return trace; },
    allonge() {                      // vrai une fois apres chaque nouveau point de la trace
      const oui = trace.length !== montres;
      montres = trace.length;
      return oui;
    },
    /* clic sur la carte */
    pointer({ lat, lon }) { if (choisit) placer({ nom: montrer(lat, lon), lat, lon }); },
    /* Avance le point et rend sa position ; vitesse en m/s et cap en degres, ou null */
    position(vitesse, cap) {
      const maintenant = performance.now(), dt = dernier ? Math.min((maintenant - dernier) / 1000, 2) : 0;
      dernier = maintenant;
      if (vitesse >= VITESSE_MIN_MS && typeof cap === "number") {
        const a = (cap * Math.PI) / 180, m = (vitesse * dt) / 111320, k = Math.cos((point.lat * Math.PI) / 180);
        point.lat += m * Math.cos(a);
        point.lon += (m * Math.sin(a)) / k;
        const [lon, lat] = trace[trace.length - 1];
        if (Math.hypot(point.lat - lat, (point.lon - lon) * k) * 111320 > PAS_TRACE_M) trace.push([point.lon, point.lat]);
        if (trace.length > 4000) trace = trace.slice(2000);
      }
      return { lat: point.lat, lon: point.lon };
    },
  };
}
