/*
 * Vue Direct : flux /api/direct (photo puis direct), bandeau de liaison, interrupteurs
 * Direct public et Suivi permanent, carte, instruments, courbes, message au pilote et
 * priorite Wi-Fi / 4G. Les evenements ne font que noter l'etat ; le dessin se fait au
 * plus une fois par image (requestAnimationFrame), quel que soit le debit du flux.
 */
import { api, ErreurApi, heureServeur } from "./api.js";
import { creerCarte } from "./carte.js";
import { creerCourbes } from "./courbes.js";
import { CadenceGps, duree, etat4g, etatBateau, etatEsp, etatGps, etatInternet, forceGps, NOMS_LIEN, texteCadence } from "./etat_bateau.js";
import { SORTES_SERVEUR, suivreDirect } from "./flux_direct.js";
import { creerInstruments } from "./instruments.js";
import { Lissage } from "./lissage.js";
import { creerMessagePilote } from "./message_pilote.js";
import { creerSimulation } from "./simulation.js";

const $ = (id) => document.getElementById(id);

const PERIODE_ETAT_MS = 30000;      // relecture de /api/etat (Suivi permanent, liaison)
                                    // R20 : seulement page visible ; le flux, lui, ne
                                    // prolonge pas la session (onglet oublie : fin en 1 h)
const PERIODE_HORLOGE_MS = 1000;    // age du dernier evenement, glissement des courbes
const TRACE_MAX = 4000;             // au-dela, la moitie ancienne est decimee
const PAS_TRACE_M = 2;
const ECART_SORTIE_MS = 15 * 60000; // un trou plus long : nouvelle sortie
const HISTOIRE_TRACE_MS = 3 * 3600000;
const DUREE_ALERTE_MS = 15000;
const ALERTES = {
  1: (v) => "Température haute : " + (v / 100).toFixed(1) + " °C",
  2: (v) => "Cellule basse : " + (v / 1000).toFixed(3) + " V",
  3: (v) => "Déséquilibre des cellules : " + v + " mV",
  4: () => "BMS perdu",
  5: () => "Bus CAN perdu",
};

let vue = null;          // carte, instruments, courbes : crees une fois
const derniers = new Map();
let generation = 0;      // chaque demarrage incremente : les boucles d'avant s'arretent
let arreterFlux = null;
let minuteries = [];
let surVisibilite = null;
let image = 0;
const sale = { instruments: false, carte: false, trace: false, courbes: false, bandeau: false };

let etatConsole = "connexion";   // connexion | ok | perdue
let collecteur = true;
let dernierBateauMs = null;      // heure (serveur) du dernier evenement du bateau
let decalageHorloge = 0;         // ajoute a heureServeur() pour ne jamais etre avant un evenement
let etat = { direct_public: null, suivi_permanent: null };
let trace = [];
const cadence = new CadenceGps();
const lissage = new Lissage();       // 3D : mouvement continu entre deux mesures
let tracePrechargee = false;
let finAlerte = 0;

function texte(el, v) { if (el.textContent !== v) el.textContent = v; }
function classes(el, nom) {
  for (const n of ["ok", "attention", "mauvais"]) el.classList.toggle(n, n === nom);
}
function maintenant() { return heureServeur() + decalageHorloge; }
function cle(ev) { return ev.t === "bms" ? "bms" + ev.id : ev.t; }

function planifier(...quoi) {
  for (const q of quoi) sale[q] = true;
  if (!image) image = requestAnimationFrame(dessiner);
}

function dessiner() {
  image = 0;
  const t = maintenant();
  let suite = false;
  try {
    if (sale.instruments) vue.instruments.maj(derniers, t);
    if (sale.carte) {
      const g = derniers.get("gps");
      const placer = (position, attitude) => {
        if (vue.simulation.active) {
          const v = derniers.get("vitesse");
          ({ position, cap: attitude.cap } = vue.simulation.avancer(v && t - v.ts < 3000 ? v.ms : null, attitude.cap));
          if (sale.trace || vue.simulation.allonge()) vue.carte.trace(vue.simulation.trace);
        } else if (!g || !g.fix) position = null;
        vue.carte.bateau(position, attitude);
      };
      if (vue.carte.mode() === "3d" || vue.carte.suivi() || vue.simulation.mobile) {
        // mouvement continu : redessine a chaque image tant que le bateau bouge
        const { position, attitude } = lissage.etat(t);
        placer(position, attitude);
        suite = lissage.anime(t) || vue.simulation.mobile;
      } else {
        const imu = derniers.get("imu");
        const imuFrais = imu && typeof imu.ts === "number" && t - imu.ts < 3000;
        placer(g && { lat: g.lat, lon: g.lon }, {
          cap: imuFrais ? imu.cap / 100 : g && g.fix && g.cap >= 0 ? g.cap : null,
          roulis: imuFrais ? imu.roulis / 100 : null,
          tangage: imuFrais ? imu.tangage / 100 : null,
        });
      }
    }
    if (sale.trace && !vue.simulation.active) vue.carte.trace(trace.map((p) => [p[0], p[1]]));
    if (sale.courbes) vue.courbes.dessiner(t);
    if (sale.bandeau) majBandeau(t);
  } catch (e) {
    console.error("direct : dessin", e);
  }
  for (const q in sale) sale[q] = false;
  if (suite) planifier("carte");
}

/* --- bandeau de liaison ------------------------------------------------------------- */

function pastille(id, { texte: v, classe }) { const e = $(id); texte(e, v); classes(e, classe); }

function majBandeau(t) {
  const elConsole = $("etat-console");
  if (etatConsole === "perdue") { texte(elConsole, "Console injoignable : nouvel essai…"); classes(elConsole, "mauvais"); }
  else if (!collecteur) { texte(elConsole, "Collecteur arrêté"); classes(elConsole, "mauvais"); }
  else if (etatConsole === "connexion") { texte(elConsole, "Console : connexion…"); classes(elConsole, "attention"); }
  else { texte(elConsole, "Console ok"); classes(elConsole, "ok"); }

  const bateau = collecteur && etatConsole === "ok" ? etatBateau(derniers, t)
    : { texte: "Bateau : —", classe: "", enLigne: false };
  pastille("etat-bateau", bateau);
  texte($("etat-age"), dernierBateauMs === null ? "aucun événement reçu"
    : "dernier événement il y a " + duree(t - dernierBateauMs));
  pastille("etat-esp", etatEsp(derniers, t, bateau.enLigne));

  const r = derniers.get("reseau");
  pastille("etat-reseau", etatInternet(r));
  for (const b of document.querySelectorAll("#choix-reseau button")) {
    b.classList.toggle("choisi", !!r && b.dataset.priorite === r.priorite);
  }
  pastille("etat-sim", etat4g(derniers.get("sim")));
  const gps = etatGps(derniers, t, bateau.enLigne), n = gps.satellites, hz = cadence.hz(t);
  const force = forceGps(derniers, t, bateau.enLigne);
  pastille("etat-gps", { classe: gps.classe, texte: gps.texte + (gps.classe === "ok" ? (hz !== null ? ", " + texteCadence(hz) : "")
    : n === null ? "" : n === 0 ? ", aucun satellite" : ", " + n + (n > 1 ? " satellites captés" : " satellite capté") + (force ? ", " + force.mot : "")) });

  if (finAlerte && performance.now() > finAlerte) { $("alerte").hidden = true; finAlerte = 0; }
}

/* --- trace de la sortie en cours ------------------------------------------------------ */

function distanceM(a, b) {
  const kx = 111320 * Math.cos((a[1] * Math.PI) / 180);
  return Math.hypot((b[0] - a[0]) * kx, (b[1] - a[1]) * 111320);
}

function decimer(points) {
  const moitie = points.length >> 1;
  return points.filter((_, i) => i >= moitie || i % 2 === 0);
}

function ajouterPoint(ev) {
  const p = [ev.lon, ev.lat, ev.ts];
  const dernier = trace[trace.length - 1];
  if (dernier) {
    if (typeof ev.ts === "number" && typeof dernier[2] === "number") {
      if (ev.ts <= dernier[2]) return;                         // photo deja vue
      if (ev.ts - dernier[2] > ECART_SORTIE_MS) trace = [];    // nouvelle sortie
    }
    if (trace.length && distanceM(dernier, p) < PAS_TRACE_M) return;
  }
  trace.push(p);
  if (trace.length > TRACE_MAX) trace = decimer(trace);
  planifier("trace");
}

/* Debut de la sortie en cours, lu dans l'historique (positions d'avant l'ouverture) */
async function prechargerTrace(fin, gen) {
  tracePrechargee = true;
  let d;
  try {
    d = await api(`/api/trace?debut=${Math.round(fin - HISTOIRE_TRACE_MS)}&fin=${Math.round(fin)}&points=2000`);
  } catch (e) {
    if (!(e instanceof ErreurApi && e.statut === 401)) console.warn("trace :", e.message);
    return;
  }
  if (gen !== generation || !d || !Array.isArray(d.ts)) return;
  let debut = 0;
  for (let i = 1; i < d.ts.length; i++) if (d.ts[i] - d.ts[i - 1] > ECART_SORTIE_MS) debut = i;
  const premier = trace.length ? trace[0][2] : Infinity;
  const avant = [];
  for (let i = debut; i < d.ts.length; i++) {
    if (d.ts[i] < premier) avant.push([d.lon[i], d.lat[i], d.ts[i]]);
  }
  if (avant.length && trace.length && premier - avant[avant.length - 1][2] > ECART_SORTIE_MS) return;
  trace = avant.concat(trace);
  while (trace.length > TRACE_MAX) trace = decimer(trace);
  planifier("trace");
}

/* --- evenements ----------------------------------------------------------------------- */

function surEvenement(ev) {
  if (typeof ev.t !== "string") return;
  if (ev.t === "console") {
    collecteur = !!ev.collecteur;
    planifier("bandeau");
    return;
  }
  if (typeof ev.ts === "number") {
    // l'horloge de la page ne passe jamais derriere un evenement recu
    const ecart = ev.ts - maintenant();
    if (ecart > 0) decalageHorloge += ecart;
    if (!SORTES_SERVEUR.has(ev.t)) {
      dernierBateauMs = Math.max(dernierBateauMs ?? 0, ev.ts);
    }
  }
  derniers.set(cle(ev), ev);
  switch (ev.t) {
    case "direct":
      montrerDirectPublic(!!ev.allume);
      return;
    case "liaison":
    case "presence":
    case "etat":
    case "reseau":
    case "sim":
      planifier("bandeau");
      return;
    case "alerte":
      montrerAlerte(ev);
      return;
    case "gps":
      cadence.ajouter(ev);
      if (ev.fix) {
        ajouterPoint(ev);
        if (typeof ev.ts === "number") lissage.position(ev.ts, ev.lat, ev.lon, ev.cap >= 0 ? ev.cap : null);
        if (!tracePrechargee && typeof ev.ts === "number") prechargerTrace(ev.ts, generation);
      }
      planifier("carte", "instruments", "bandeau");
      break;
    case "imu":
      if (typeof ev.ts === "number") lissage.attitude(ev.ts, ev.cap / 100, ev.roulis / 100, ev.tangage / 100);
      planifier("carte", "instruments", "bandeau");
      break;
    case "mouv":
      if (typeof ev.ts === "number" && typeof ev.acc_vertical === "number") {
        derniers.set("hauteur", { t: "hauteur", ts: ev.ts, m: lissage.mouvement(ev.ts, ev.acc_vertical / 100) });
      }
      planifier("carte", "instruments", "bandeau");
      break;
    default:
      planifier("instruments", "bandeau");
  }
  if (vue.courbes.ajouter(ev)) planifier("courbes");
}

function montrerAlerte(m) {
  const f = ALERTES[m.code];
  const source = m.source === 1 || m.source === 2 ? "BMS " + m.source
    : m.source >= 0x10 ? "sonde " + (m.source - 0x10 + 1) : "";
  const el = $("alerte");
  el.textContent = (f ? f(m.valeur) : "Alerte " + m.code) + (source ? " (" + source + ")" : "");
  el.classList.toggle("critique", m.niveau >= 3);
  el.hidden = false;
  finAlerte = performance.now() + DUREE_ALERTE_MS;
}

/* --- commandes ------------------------------------------------------------------------ */

function messageCommande(el, txt, erreur = false) {
  el.textContent = txt;
  el.classList.toggle("erreur", erreur);
}

function montrerDirectPublic(allume) {
  etat.direct_public = allume;
  const b = $("bascule-direct");
  b.setAttribute("aria-checked", String(allume));
  texte($("texte-direct"), allume ? "ALLUMÉ : les données sont publiques sur le site"
    : "éteint : rien n'est montré sur le site public");
}

function montrerSuivi(allume) {
  etat.suivi_permanent = allume;
  $("bascule-suivi").setAttribute("aria-checked", String(allume));
  texte($("texte-suivi"), allume
    ? "ALLUMÉ : liaison ouverte même en 4G, consomme des données mobiles"
    : "garde la liaison ouverte même en 4G : consomme des données mobiles");
}

async function lireEtat() {
  try {
    const e = await api("/api/etat");
    montrerDirectPublic(e.direct_public);
    montrerSuivi(e.suivi_permanent);
    messageCommande($("etat-commandes"), "");
  } catch (e) {
    if (e instanceof ErreurApi && e.statut === 401) return;
    messageCommande($("etat-commandes"), "État des interrupteurs inconnu : " + e.message, true);
  }
  planifier("bandeau");
}

async function commande(chemin, corps, el, enCours) {
  messageCommande(el, enCours);
  try {
    const r = await api(chemin, { corps });
    messageCommande(el, "");
    return r;
  } catch (e) {
    if (!(e instanceof ErreurApi && e.statut === 401)) messageCommande(el, "Échec : " + e.message, true);
    return null;
  }
}

async function basculerDirect() {
  const allumer = etat.direct_public !== true;
  if (allumer) {
    const dialogue = $("confirmer-direct");
    dialogue.returnValue = "";
    dialogue.showModal();
    await new Promise((ok) => dialogue.addEventListener("close", ok, { once: true }));
    if (dialogue.returnValue !== "oui") return;
  }
  const r = await commande("/api/direct_public", { allume: allumer }, $("etat-commandes"),
    allumer ? "Allumage du Direct public…" : "Arrêt du Direct public…");
  if (r) montrerDirectPublic(r.direct_public);
  if (r && r.sortie) messageCommande($("etat-commandes"), "Direct éteint : sortie n° " + r.sortie + " créée.");
}

async function basculerSuivi() {
  const allumer = etat.suivi_permanent !== true;
  const r = await commande("/api/suivi_permanent", { allume: allumer }, $("etat-commandes"),
    allumer ? "Allumage du Suivi permanent…" : "Arrêt du Suivi permanent…");
  if (r) montrerSuivi(r.suivi_permanent);
}

/* Balises du parcours : relues a l'ouverture de la vue et avec l'etat */
async function lireBalises() {
  try { vue.carte.balises((await api("/api/balises")).balises); } catch { /* gardees telles quelles */ }
}

async function choisirReseau(priorite) {
  const r = await commande("/api/reseau", { priorite }, $("etat-priorite"), "Changement de priorité…");
  if (r) messageCommande($("etat-priorite"), "Priorité " + NOMS_LIEN[priorite] + " demandée au bateau.");
}

/* --- demarrage et arret --------------------------------------------------------------- */

function creerVue() {
  vue = {
    carte: creerCarte($("carte"), { cle: "mode-carte", surMode: () => planifier("carte"),
      surPointer: (p) => vue.simulation.pointer(p) }),
    instruments: creerInstruments($("instruments")),
    courbes: creerCourbes($("courbes")),
    messages: creerMessagePilote($("envoi-direct")),
  };
  vue.simulation = creerSimulation($("simulation"), $("bandeau-simulation"), (deplace) => {
    if (deplace) vue.carte.retirer();             // la carte se recadre sur le nouvel endroit
    planifier("carte", "trace");
  });
  $("bascule-direct").addEventListener("click", basculerDirect);
  $("bascule-suivi").addEventListener("click", basculerSuivi);
  for (const b of document.querySelectorAll("#choix-reseau button")) {
    b.addEventListener("click", () => choisirReseau(b.dataset.priorite));
  }
}

export function demarrerDirect() {
  if (!vue) creerVue();
  arreterDirect();
  const gen = ++generation;
  etatConsole = "connexion";
  tracePrechargee = false;
  lireEtat();
  lireBalises();
  vue.messages.chargerPrets();
  arreterFlux = suivreDirect(surEvenement, (e) => {
    if (gen !== generation) return;
    etatConsole = e;
    planifier("bandeau");
  });
  minuteries = [
    setInterval(() => { if (!document.hidden) { lireEtat(); lireBalises(); } }, PERIODE_ETAT_MS),
    setInterval(() => planifier("bandeau", "courbes", "instruments"), PERIODE_HORLOGE_MS),
  ];
  // retour sur l'onglet : relecture tout de suite ; un 401 ramene a la connexion
  surVisibilite = () => { if (!document.hidden) lireEtat(); };
  document.addEventListener("visibilitychange", surVisibilite);
}

export function arreterDirect() {
  generation++;
  if (image) cancelAnimationFrame(image);   // les zones sales seront dessinees au retour
  image = 0;
  if (arreterFlux) arreterFlux();
  arreterFlux = null;
  minuteries.forEach(clearInterval);
  minuteries = [];
  if (surVisibilite) document.removeEventListener("visibilitychange", surVisibilite);
  surVisibilite = null;
}
