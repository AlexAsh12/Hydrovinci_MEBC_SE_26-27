/*
 * Vue Direct : flux /api/direct (format dans site/direct.py). Les messages ne font que noter
 * l'etat ; le dessin se fait au plus une fois par image. Quand l'equipe eteint le direct, tout
 * est efface : bateau, trace, instruments.
 */
import { Lissage } from "./lissage.js";
import { T, duree } from "./textes.js";
import { batteries, etat, instruments } from "./tableau.js";

const $ = (id) => document.getElementById(id);

const RETARD_MS = 1500;             // une periode du GPS, plus le regroupement du serveur
const PERIME_MS = 5000;             // au-dela, un instrument n'affiche plus sa valeur
const MUET_MS = 15000;              // au-dela, la liaison est dite perdue
const ECART_TRACE_MS = 15000;       // trou plus long : la ligne est coupee
const TRACE_MAX = 4000;
const PAS_TRACE_M = 2;
const FERMETURE_CACHEE_MS = 60000;  // page cachee : le flux est ferme, puis rouvert au retour
const REPRISE_MS = 10000;           // flux refuse (trop de monde) : nouvel essai, au hasard
const REPRISE_TRACE_MS = 3000;
const ESSAIS_TRACE = 6;
const SAUT_HORLOGE_MS = 5000;       // l'heure de l'appareil a ete changee

let carte = null;
let actif = false;
let flux = null, reprise = 0, fermeture = 0, horloge = 0, image = 0;
let ouvert = false;                 // le flux repond
let direct = null;                  // null : pas encore su ; false : eteint ; true : allume
let recu = {};                      // dernieres valeurs : gps, vitesse, imu, batteries, liaison
let decalage = null;                // heure du serveur - heure de l'appareil
let demandeTrace = 0;               // seule la derniere demande de trace compte
let points = [], premierVif = null; // trace : [lon, lat, ts] ou null (trou)
const lissage = new Lissage(RETARD_MS);

function maintenant() { return Date.now() + (decalage ?? 0); }

/* --- messages ---------------------------------------------------------------------------- */

function surMessage(m, premier) {
  ouvert = true;
  if (!m.direct) {
    if (direct !== false) effacer(false);
    majEtat();
    return;
  }
  // page ouverte, flux rouvert, ou direct revenu apres une panne du collecteur
  const debut = premier || direct !== true;
  direct = true;
  // le message le moins retarde donne l'heure la plus juste ; -1 : suit une derive lente
  const d = m.maintenant - Date.now();
  decalage = premier || decalage === null || Math.abs(d - decalage) > SAUT_HORLOGE_MS
    ? d : Math.max(d, decalage - 1);
  if (debut) chargerTrace();
  for (const nom of ["gps", "vitesse", "imu", "batteries", "liaison"]) if (m[nom]) recu[nom] = m[nom];
  if (m.gps) {
    lissage.position(m.gps.ts, m.gps.lat, m.gps.lon, m.gps.cap ?? null);
    ajouterPoint(m.gps);
  }
  if (m.imu) lissage.attitude(m.imu.ts, centiemes(m.imu.cap), centiemes(m.imu.roulis), centiemes(m.imu.tangage));
  majEtat();
  planifier();
}

function centiemes(v) { return typeof v === "number" ? v / 100 : null; }

/* suite : valeur de `direct` apres l'effacement */
function effacer(suite) {
  direct = suite;
  recu = {};
  demandeTrace++;
  points = [];
  premierVif = null;
  lissage.vider();
  carte.retirer();
  instruments({});
  batteries(null);
}

/* --- trace --------------------------------------------------------------------------------- */

function distanceM(a, b) {
  const kx = 111320 * Math.cos((a[1] * Math.PI) / 180);
  return Math.hypot((b[0] - a[0]) * kx, (b[1] - a[1]) * 111320);
}

function ajouterPoint(g) {
  const p = [g.lon, g.lat, g.ts];
  const dernier = points[points.length - 1];
  if (dernier) {
    if (g.ts <= dernier[2]) return;
    if (g.ts - dernier[2] > ECART_TRACE_MS) points.push(null);
    else if (distanceM(dernier, p) < PAS_TRACE_M) { dernier[2] = g.ts; return; }
  }
  premierVif ??= g.ts;
  points.push(p);
  if (points.length > TRACE_MAX) points = points.filter((q, i) => !q || i % 2 || i > TRACE_MAX / 2);
  carte.trace(points);
}

/* Debut de la sortie, d'avant l'ouverture de la page (ou d'une coupure) */
async function chargerTrace() {
  const demande = ++demandeTrace;
  points = [];
  premierVif = null;
  for (let essai = 1; essai <= ESSAIS_TRACE && demande === demandeTrace; essai++) {
    const avant = await lireTrace();
    if (demande !== demandeTrace) return;           // eteint, ferme ou redemandee entre-temps
    if (avant) {
      const fin = premierVif ?? Infinity;
      points = avant.filter((p) => !p || p[0] < fin).map((p) => p && [p[2], p[1], p[0]]).concat(points);
      carte.trace(points);
      return;
    }
    // au hasard : apres une coupure, tous les spectateurs redemandent en meme temps
    await new Promise((ok) => setTimeout(ok, essai * REPRISE_TRACE_MS * (0.5 + Math.random())));
  }
}

async function lireTrace() {
  try {
    const r = await fetch("/api/trace", { cache: "no-store" });
    return r.ok ? await r.json() : null;
  } catch { return null; }
}

/* --- etat ------------------------------------------------------------------------------------ */

function dernierTs() {
  return Math.max(0, ...["gps", "vitesse", "imu", "batteries"].map((n) => recu[n]?.ts ?? 0));
}

function muetDepuis() {
  const dernier = dernierTs() || recu.liaison?.dernier_ms || 0;
  const age = maintenant() - dernier;
  return recu.liaison?.connecte === false || age > MUET_MS ? (dernier ? Math.max(age, 0) : Infinity) : null;
}

function majEtat() {
  $("attente").hidden = direct !== false;
  $("tableau").hidden = direct !== true;
  if (direct === null) etat(ouvert || !flux ? "" : T.connexion);
  else if (!ouvert) etat(T.siteInjoignable, "perdu");
  else if (!direct) etat("");
  else {
    const muet = muetDepuis();
    if (muet !== null && muet !== Infinity) etat(T.liaisonPerdue(duree(muet)), "perdu");
    else if (!recu.gps) etat(T.attentePosition, "direct");
    else etat(T.enDirect, "direct");
  }
}

/* --- dessin -------------------------------------------------------------------------------- */

export function planifier() {
  if (actif && !image) image = requestAnimationFrame(dessiner);
}

function dessiner() {
  image = 0;
  if (!actif || direct !== true) return;
  const t = maintenant();
  const frais = (n) => recu[n] && t - recu[n].ts < PERIME_MS;
  const { position, attitude } = lissage.etat(t);
  carte.bateau(recu.gps && ouvert && muetDepuis() === null ? position : null, attitude);
  instruments({
    vitesse: frais("vitesse") ? recu.vitesse.ms : frais("gps") ? recu.gps.vit ?? null : null,
    cap: frais("imu") || frais("gps") ? attitude.cap : null,
    roulis: attitude.roulis, tangage: attitude.tangage,
  });
  batteries(recu.batteries?.liste, recu.batteries?.max);
  // 3D ou suivi : mouvement continu ; sinon un dessin par message suffit, et menage l'appareil
  if ((carte.mode() === "3d" || carte.suivi()) && lissage.anime(t)) planifier();
}

/* --- flux ------------------------------------------------------------------------------------ */

function ouvrir() {
  fermer();
  const f = flux = new EventSource("/api/direct");
  let premier = true;
  f.onopen = () => { premier = true; };
  f.onmessage = (e) => {
    if (f !== flux) return;
    surMessage(JSON.parse(e.data), premier);
    premier = false;
  };
  f.onerror = () => {
    if (f !== flux) return;
    ouvert = false;
    if (f.readyState === EventSource.CLOSED) {       // refus du serveur : a nous de reessayer
      reprise = setTimeout(ouvrir, REPRISE_MS * (1 + Math.random()));
    }
    majEtat();
    planifier();
  };
  majEtat();
}

function fermer() {
  clearTimeout(reprise);
  demandeTrace++;
  flux?.close();
  flux = null;
  ouvert = false;
}

document.addEventListener("visibilitychange", () => {
  clearTimeout(fermeture);
  if (!actif) return;
  if (document.hidden) fermeture = setTimeout(fermer, FERMETURE_CACHEE_MS);
  else if (!flux) ouvrir();
  else planifier();
});

export function demarrerDirect(laCarte) {
  carte = laCarte;
  actif = true;
  effacer(null);
  ouvrir();
  horloge = setInterval(() => { majEtat(); planifier(); }, 1000);
}

export function arreterDirect() {
  if (!actif) return;
  actif = false;
  clearInterval(horloge);
  clearTimeout(fermeture);
  fermer();
  effacer(null);
  $("attente").hidden = true;
  $("tableau").hidden = true;
  etat("");
}
