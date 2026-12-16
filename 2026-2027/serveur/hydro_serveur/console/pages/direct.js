/*
 * Vue Direct : flux /api/direct (photo puis direct), bandeau de liaison, interrupteurs
 * Direct public et Suivi permanent, carte, instruments, courbes, message au pilote et
 * priorite Wi-Fi / 4G. Les evenements ne font que noter l'etat ; le dessin se fait au
 * plus une fois par image (requestAnimationFrame), quel que soit le debit du flux.
 */
import { api, ErreurApi, heureServeur, lireFlux } from "./api.js";
import { creerCarte } from "./carte.js";
import { creerCourbes } from "./courbes.js";
import { creerInstruments } from "./instruments.js";
import { Lissage } from "./lissage.js";
import { creerSimulation } from "./simulation.js";

const $ = (id) => document.getElementById(id);

const MESSAGE_MAX_OCTETS = 300;
const PERIODE_ETAT_MS = 30000;      // relecture de /api/etat (Suivi permanent, liaison)
                                    // R20 : seulement page visible ; le flux, lui, ne
                                    // prolonge pas la session (onglet oublie : fin en 1 h)
const PERIODE_HORLOGE_MS = 1000;    // age du dernier evenement, glissement des courbes
const ATTENTE_MIN_MS = 1000, ATTENTE_MAX_MS = 30000;
const TRACE_MAX = 4000;             // au-dela, la moitie ancienne est decimee
const PAS_TRACE_M = 2;
const ECART_SORTIE_MS = 15 * 60000; // un trou plus long : nouvelle sortie
const HISTOIRE_TRACE_MS = 3 * 3600000;
const DUREE_ALERTE_MS = 15000;
const SORTES_SERVEUR = new Set(["liaison", "direct", "console"]);
const NOMS_LIEN = { wifi: "Wi-Fi", "4g": "4G", filaire: "Ethernet", autre: "autre lien" };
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
let controle = null;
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
          position = vue.simulation.position(v && t - v.ts < 3000 ? v.ms : null, attitude.cap);
          if (sale.trace || vue.simulation.allonge()) vue.carte.trace(vue.simulation.trace);
        } else if (!g || !g.fix) position = null;
        vue.carte.bateau(position, attitude);
      };
      if (vue.carte.mode() === "3d") {
        // mouvement continu : redessine a chaque image tant que le bateau bouge
        const { position, attitude } = lissage.etat(t);
        placer(position, attitude);
        suite = lissage.anime(t);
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

function duree(ms) {
  const s = Math.max(0, Math.round(ms / 1000));
  if (s < 60) return s + " s";
  if (s < 3600) return Math.floor(s / 60) + " min " + String(s % 60).padStart(2, "0");
  if (s < 86400) return Math.floor(s / 3600) + " h " + String(Math.floor((s % 3600) / 60)).padStart(2, "0");
  return Math.floor(s / 86400) + " j";
}

function barres(rssi) {
  if (typeof rssi !== "number" || rssi < 0 || rssi === 99) return "?";
  const n = rssi >= 20 ? 4 : rssi >= 15 ? 3 : rssi >= 10 ? 2 : rssi >= 2 ? 1 : 0;
  return "▂▄▆█".slice(0, n) + "·".repeat(4 - n);
}

function majBandeau(t) {
  const elConsole = $("etat-console");
  if (etatConsole === "perdue") { texte(elConsole, "Console injoignable : nouvel essai…"); classes(elConsole, "mauvais"); }
  else if (!collecteur) { texte(elConsole, "Collecteur arrêté"); classes(elConsole, "mauvais"); }
  else if (etatConsole === "connexion") { texte(elConsole, "Console : connexion…"); classes(elConsole, "attention"); }
  else { texte(elConsole, "Console ok"); classes(elConsole, "ok"); }

  const liaison = derniers.get("liaison");
  const enLigne = collecteur && etatConsole === "ok" && liaison && liaison.connecte;
  const elBateau = $("etat-bateau");
  texte(elBateau, enLigne ? "Bateau en ligne" : "Bateau hors ligne");
  classes(elBateau, enLigne ? "ok" : "mauvais");
  texte($("etat-age"), dernierBateauMs === null ? "aucun événement reçu"
    : "dernier événement il y a " + duree(t - dernierBateauMs));

  const r = derniers.get("reseau");
  const elReseau = $("etat-reseau");
  if (!r) { texte(elReseau, "Internet : —"); classes(elReseau, ""); }
  else {
    const nom = NOMS_LIEN[r.actif];
    let txt = nom ? "Internet : " + nom : "Internet : aucun";
    const secours = nom && (r.actif === "wifi" || r.actif === "4g") && r.actif !== r.priorite;
    if (secours) txt += " (secours)";
    texte(elReseau, txt);
    classes(elReseau, !nom ? "mauvais" : secours ? "attention" : "ok");
    for (const b of document.querySelectorAll("#choix-reseau button")) {
      b.classList.toggle("choisi", b.dataset.priorite === r.priorite);
    }
  }

  const s = derniers.get("sim");
  const elSim = $("etat-sim");
  if (!s) { texte(elSim, "4G : —"); classes(elSim, ""); }
  else if (!s.actif) { texte(elSim, "4G désactivée"); classes(elSim, ""); }
  else if (!s.present) { texte(elSim, "4G absente"); classes(elSim, "attention"); }
  else if (s.carte !== "prete") { texte(elSim, "SIM : " + s.carte); classes(elSim, "attention"); }
  else if (!s.reseau) { texte(elSim, "4G : pas de réseau " + barres(s.signal)); classes(elSim, "attention"); }
  else {
    texte(elSim, (s.techno || "4G") + " " + barres(s.signal) + (s.operateur ? " " + s.operateur : ""));
    classes(elSim, "ok");
  }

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
    case "reseau":
    case "sim":
      planifier("bandeau");
      return;
    case "alerte":
      montrerAlerte(ev);
      return;
    case "gps":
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

/* --- flux ----------------------------------------------------------------------------- */

function attendre(ms) { return new Promise((ok) => setTimeout(ok, ms)); }

async function suivreFlux(gen) {
  let attente = ATTENTE_MIN_MS;
  while (gen === generation) {
    controle = new AbortController();
    etatConsole = "connexion";
    planifier("bandeau");
    try {
      await lireFlux("/api/direct", surEvenement, {
        signal: controle.signal,
        surOuvert: () => { attente = ATTENTE_MIN_MS; etatConsole = "ok"; planifier("bandeau"); },
      });
    } catch (e) {
      if (e instanceof ErreurApi && e.statut === 401) return;   // retour a la connexion
    }
    if (gen !== generation) return;
    etatConsole = "perdue";
    planifier("bandeau");
    await attendre(attente);
    attente = Math.min(attente * 2, ATTENTE_MAX_MS);
  }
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

const encodeur = new TextEncoder();
function majCompteur() {
  const texteMessage = $("texte-message").value;
  const n = encodeur.encode(texteMessage).length;
  const el = $("compteur-message");
  texte(el, n + " / " + MESSAGE_MAX_OCTETS + " octets");
  el.classList.toggle("trop", n > MESSAGE_MAX_OCTETS);
  $("envoyer-message").disabled = n > MESSAGE_MAX_OCTETS || !texteMessage.trim();
}

async function envoyerMessage(e) {
  e.preventDefault();
  const champ = $("texte-message");
  const texteMessage = champ.value;
  if (!texteMessage.trim() || encodeur.encode(texteMessage).length > MESSAGE_MAX_OCTETS) return;
  $("envoyer-message").disabled = true;
  const r = await commande("/api/message", { texte: texteMessage }, $("etat-message"), "Envoi…");
  if (r) {
    if (champ.value === texteMessage) champ.value = "";
    messageCommande($("etat-message"), "Affiché au pilote (" + new Date().toLocaleTimeString("fr-FR") + ").");
  }
  majCompteur();
}

async function chargerMessagesPrets() {
  let prets;
  try { prets = await api("/api/messages/prets"); } catch { return; }
  const zone = $("messages-prets");
  zone.replaceChildren();
  for (const m of prets || []) {
    const b = document.createElement("button");
    b.type = "button";
    b.textContent = m;
    b.title = "Mettre ce texte dans le message";
    b.addEventListener("click", () => { $("texte-message").value = m; majCompteur(); $("texte-message").focus(); });
    zone.append(b);
  }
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
  };
  vue.simulation = creerSimulation($("simulation"), $("bandeau-simulation"), () => {
    vue.carte.retirer();             // la carte se recadre sur le nouvel endroit
    planifier("carte", "trace");
  });
  $("bascule-direct").addEventListener("click", basculerDirect);
  $("bascule-suivi").addEventListener("click", basculerSuivi);
  $("texte-message").addEventListener("input", majCompteur);
  $("formulaire-message").addEventListener("submit", envoyerMessage);
  for (const b of document.querySelectorAll("#choix-reseau button")) {
    b.addEventListener("click", () => choisirReseau(b.dataset.priorite));
  }
  majCompteur();
}

export function demarrerDirect() {
  if (!vue) creerVue();
  arreterDirect();
  const gen = ++generation;
  etatConsole = "connexion";
  tracePrechargee = false;
  lireEtat();
  lireBalises();
  chargerMessagesPrets();
  suivreFlux(gen);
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
  if (controle) controle.abort();
  controle = null;
  minuteries.forEach(clearInterval);
  minuteries = [];
  if (surVisibilite) document.removeEventListener("visibilitychange", surVisibilite);
  surVisibilite = null;
}
