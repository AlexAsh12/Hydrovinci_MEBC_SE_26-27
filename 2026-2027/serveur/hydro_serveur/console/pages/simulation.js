/*
 * Position simulee : sur l'ecran de ce membre seulement, la position GPS est remplacee par un
 * point choisi. Le cap, le roulis, le tangage, la hauteur et la vitesse restent les vraies
 * mesures, et le point avance a la vitesse mesuree. Sans GPS elle est nulle : le point peut
 * aussi faire des allers-retours tout seul, a vitesse et cap inventes. Rien n'est envoye : ni l'enregistrement,
 * ni le site public, ni le bateau ne changent. Le choix dure autant que l'onglet.
 */
import { el } from "./admin_outils.js";
import { lireLigne, montrer } from "./coordonnees.js";

/* cap : sens du parcours simule (le fleuve) ; sinon celui du bateau */
export const LIEUX = [
  { nom: "Seine à Nanterre", lat: 48.9171, lon: 2.2152, cap: 45 },
  { nom: "Lac de Côme", lat: 45.8357, lon: 9.0868 },
  { nom: "Mer devant Monaco", lat: 43.7360, lon: 7.4330 },
];
const CLE = "position-simulee";
const VITESSE_MIN_MS = 0.3;          // a quai, la vitesse mesuree n'est jamais tout a fait nulle
const PAS_TRACE_M = 2;
const ALLURES = [0, 10, 30];         // km/h ; 0 : vitesse et cap mesures
const DROIT_S = 25, DEMI_TOUR_S = 12;

/* Aller-retour, t en secondes : tout droit, demi-tour, tout droit, demi-tour. Rend le cap */
export function capParcours(depart, t) {
  const moitie = DROIT_S + DEMI_TOUR_S, reste = t % moitie;
  const demis = Math.floor(t / moitie) + Math.max(0, reste - DROIT_S) / DEMI_TOUR_S;
  return (((depart + 180 * demis) % 360) + 360) % 360;
}

/* surChange(deplace) : activee, deplacee ou arretee (vrai), ou autre allure (faux) */
export function creerSimulation(racine, bandeau, surChange) {
  let point = null;                  // { nom, lat, lon }, ou null : vraie position
  let trace = [];
  let choisit = false;               // le prochain clic sur la carte place le bateau
  let dernier = 0;
  let montres = 0;
  let parcouru = 0;                  // temps du parcours simule, en secondes

  try { point = JSON.parse(sessionStorage.getItem(CLE)); } catch { /* stockage refuse */ }

  const bascule = el("button", { type: "button", role: "switch", classe: "bascule",
    "aria-label": "Position simulée", surClic: () => placer(point ? null : LIEUX[0]) }, el("span"));
  const texte = el("small");
  const champ = el("input", { type: "text", placeholder: "43.7350 ; 7.4250", "aria-label": "Autre position" });
  const pointer = el("button", { type: "button", texte: "Choisir sur la carte",
    surClic: () => { choisit = !choisit; dessiner(); } });
  const boutons = LIEUX.map((l) => el("button", { type: "button", texte: l.nom, surClic: () => placer(l) }));
  const allures = ALLURES.map((kmh) => el("button", { type: "button", texte: kmh ? kmh + " km/h" : "vraie vitesse",
    surClic: () => { point.kmh = kmh; garder(); dessiner(); surChange(false); } }));
  const erreur = el("small", { classe: "erreur", role: "status" });
  const formulaire = el("form", { classe: "choix choix-simulation" }, ...boutons, pointer, champ,
    el("button", { type: "submit", texte: "Placer" }),
    el("span", { classe: "choix allures" }, el("small", { texte: "Avancer à" }), ...allures), erreur);
  formulaire.addEventListener("submit", (e) => {
    e.preventDefault();
    const r = lireLigne(champ.value);
    if (r.erreur) { erreur.textContent = r.erreur; return; }
    placer({ nom: r.nom || montrer(r.lat, r.lon), lat: r.lat, lon: r.lon });
  });
  racine.append(el("div", { classe: "interrupteur" }, bascule,
    el("div", {}, el("strong", { texte: "Position simulée" }), texte)), formulaire);

  function placer(nouveau) {
    point = nouveau && { cap: null, ...nouveau, kmh: point?.kmh ?? 0 };
    trace = point ? [[point.lon, point.lat]] : [];
    choisit = false;
    dernier = montres = parcouru = 0;
    garder();
    dessiner();
    surChange(true);
  }

  function garder() {
    try {
      if (point) sessionStorage.setItem(CLE, JSON.stringify(point)); else sessionStorage.removeItem(CLE);
    } catch { /* idem */ }
  }

  function dessiner() {
    erreur.textContent = "";
    bascule.setAttribute("aria-checked", String(!!point));
    texte.textContent = point?.kmh ? "sur votre écran seulement ; route inventée, instruments réels"
      : point ? "sur votre écran seulement ; inclinaison et vitesse réelles"
      : "place le bateau ailleurs, sur votre écran seulement";
    formulaire.hidden = !point;
    pointer.textContent = choisit ? "Cliquez sur la carte…" : "Choisir sur la carte";
    pointer.classList.toggle("choisi", choisit);
    boutons.forEach((b, i) => b.classList.toggle("choisi", point?.nom === LIEUX[i].nom));
    allures.forEach((b, i) => b.classList.toggle("choisi", (point?.kmh ?? 0) === ALLURES[i]));
    bandeau.hidden = !point;
    bandeau.textContent = point ? "Position simulée : " + point.nom + (point.kmh ? `, ${point.kmh} km/h` : "") : "";
  }

  if (point) trace = [[point.lon, point.lat]];
  dessiner();

  return {
    get active() { return !!point; },
    get mobile() { return !!point?.kmh; },       // avance tout seul : redessiner sans attendre le bateau
    get trace() { return trace; },
    allonge() {                      // vrai une fois apres chaque nouveau point de la trace
      const oui = trace.length !== montres;
      montres = trace.length;
      return oui;
    },
    /* clic sur la carte */
    pointer({ lat, lon }) { if (choisit) placer({ nom: montrer(lat, lon), lat, lon }); },
    /* Avance le point, rend { position, cap } ; vitesse en m/s et cap en degres mesures, ou null */
    avancer(vitesse, cap) {
      const maintenant = performance.now(), dt = dernier ? Math.min((maintenant - dernier) / 1000, 2) : 0;
      dernier = maintenant;
      if (point.kmh) {
        point.cap ??= cap ?? 0;
        parcouru += dt;
        vitesse = point.kmh / 3.6;
        cap = capParcours(point.cap, parcouru);
      }
      if (vitesse >= VITESSE_MIN_MS && typeof cap === "number") {
        const a = (cap * Math.PI) / 180, m = (vitesse * dt) / 111320, k = Math.cos((point.lat * Math.PI) / 180);
        point.lat += m * Math.cos(a);
        point.lon += (m * Math.sin(a)) / k;
        const [lon, lat] = trace[trace.length - 1];
        if (Math.hypot(point.lat - lat, (point.lon - lon) * k) * 111320 > PAS_TRACE_M) trace.push([point.lon, point.lat]);
        if (trace.length > 4000) trace = trace.slice(2000);
      }
      return { position: { lat: point.lat, lon: point.lon }, cap };
    },
  };
}
