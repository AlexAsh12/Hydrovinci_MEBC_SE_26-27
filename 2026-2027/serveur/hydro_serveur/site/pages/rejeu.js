/*
 * Rejeu d'une sortie publiee : liste, puis lecture sur une seule horloge (horloge.js) que
 * suivent la carte et les instruments. Les mesures arrivent par tranches de quelques minutes,
 * chargees un peu d'avance ; seules les tranches autour de l'instant sont gardees. En
 * attendant une tranche, le bateau avance sur la trace.
 */
import { Horloge, VITESSES, indice, interpoler, interpolerCap } from "./horloge.js";
import { T, chrono, date, duree, nombre } from "./textes.js";
import { batteries, etat, instruments, texte } from "./tableau.js";

const $ = (id) => document.getElementById(id);

const NOEUDS = 1.943844;
const ECART_MS = 5000;           // trou de mesures : pas d'interpolation au-dela
const PERDU_MS = 15000;          // plus de position depuis : bateau montre perdu
const BATTERIES_MS = 30000;
const REPRISE_MS = 4000;
const PERIODE_TRACE_MS = 250;

let carte = null;
let generation = 0;              // chaque changement de vue rend caduques les demandes d'avant
let sortie = null, horloge = null;
let tranches = new Map();        // n -> mesures, ou null pendant la demande
let fenetre = null;              // { n, mesures } : tranches voisines mises bout a bout
let trace = null;                // { ts, lat, lon, rang, points }
let image = 0, derniereTrace = 0, reprise = 0, curseurTenu = false;

async function lire(url) {
  const r = await fetch(url, { cache: "no-store" });
  if (!r.ok) throw Object.assign(new Error(url + " : " + r.status), { statut: r.status });
  return r.json();
}

/* --- liste ---------------------------------------------------------------------------------- */

function ligneSortie(s) {
  const li = document.createElement("li"), a = document.createElement("a");
  const nom = document.createElement("strong"), infos = document.createElement("span");
  a.href = "#sortie-" + s.id;
  nom.textContent = s.nom;
  infos.className = "doux";
  infos.textContent = [
    date(s.debut_ms), s.lieu, duree(s.fin_ms - s.debut_ms),
    typeof s.distance_m === "number" ? nombre(s.distance_m / 1000, 1) + " km" : null,
    typeof s.vmax_ms === "number" ? `${nombre(s.vmax_ms * NOEUDS, 1)} ${T.noeuds} ${T.max}` : null,
  ].filter(Boolean).join(" · ");
  a.append(nom, infos);
  li.append(a);
  return li;
}

export async function montrerListe(message = "") {
  arreterRejeu();
  const gen = generation;
  $("volet-sorties").hidden = false;
  $("liste-sorties").replaceChildren();
  texte($("message-sorties"), message || T.chargement);
  let liste;
  try {
    liste = await lire("/api/sorties");
  } catch {
    if (gen !== generation) return;
    texte($("message-sorties"), T.listeIndisponible);
    reprise = setTimeout(() => montrerListe(message), REPRISE_MS);
    return;
  }
  if (gen !== generation) return;
  texte($("message-sorties"), message || (liste.length ? "" : T.aucuneSortie));
  $("liste-sorties").replaceChildren(...liste.map(ligneSortie));
}

/* --- ouverture d'une sortie ------------------------------------------------------------------ */

export async function ouvrirSortie(laCarte, id) {
  arreterRejeu();
  carte = laCarte;
  const gen = generation;
  etat(T.chargement, "rejeu");
  let s;
  try {
    s = await lire("/api/sorties/" + id);
  } catch (e) {
    if (gen !== generation) return;
    if (e.statut === 404) retiree();
    else reprise = setTimeout(() => ouvrirSortie(laCarte, id), REPRISE_MS);
    return;
  }
  if (gen !== generation) return;
  sortie = s;
  preparerTrace(s.trace);
  etat(s.nom, "rejeu");
  const temps = $("temps");
  temps.min = 0;
  temps.max = s.fin_ms - s.debut_ms;
  $("lecteur").hidden = $("tableau").hidden = false;
  horloge = new Horloge(s.debut_ms, s.fin_ms, performance.now());
  horloge.choisirVitesse(Number($("vitesse-lecture").value), performance.now());
  horloge.lire(performance.now());
  carte.traceComplete(trace.points);
  majLecture();
  planifier();
}

function retiree() {
  history.replaceState(null, "", "#rejeu");
  montrerListe(T.sortieRetiree);
}

function preparerTrace(brute) {
  trace = { ts: [], lat: [], lon: [], rang: [], points: [] };
  for (const p of brute) {
    if (p) {
      trace.ts.push(p[0]);
      trace.lat.push(p[1]);
      trace.lon.push(p[2]);
      trace.rang.push(trace.points.length);
    }
    trace.points.push(p && [p[2], p[1]]);
  }
}

/* --- tranches de mesures ---------------------------------------------------------------------- */

function demanderTranches(t) {
  const n = Math.floor((t - sortie.debut_ms) / sortie.tranche_ms);
  const derniere = Math.floor((sortie.fin_ms - sortie.debut_ms) / sortie.tranche_ms);
  const avance = horloge.vitesse >= 30 ? 2 : 1;
  for (const k of tranches.keys()) {
    if (k < n - 1 || k > n + avance) tranches.delete(k);
  }
  for (let k = n; k <= Math.min(n + avance, derniere); k++) if (!tranches.has(k)) charger(k);
  if (!fenetre || fenetre.n !== n) assembler(n);
}

async function charger(k) {
  const gen = generation;
  tranches.set(k, null);
  try {
    const m = await lire(`/api/sorties/${sortie.id}/tranches/${k}`);
    if (gen !== generation || !tranches.has(k)) return;
    tranches.set(k, m);
    fenetre = null;
    planifier();
  } catch (e) {
    if (gen !== generation) return;
    if (e.statut === 404) { retiree(); return; }
    // gardee "en demande" pendant l'attente, pour ne pas insister a chaque image
    setTimeout(() => { if (gen === generation) { tranches.delete(k); planifier(); } }, REPRISE_MS);
  }
}

function assembler(n) {
  const mesures = {};
  if (tranches.get(n)) {
    for (const k of [n - 1, n, n + 1]) {
      const m = tranches.get(k);
      if (!m) continue;
      for (const table in m) {
        mesures[table] ??= {};
        for (const c in m[table]) mesures[table][c] = (mesures[table][c] ?? []).concat(m[table][c]);
      }
    }
  }
  fenetre = { n, mesures };
}

/* --- etat a l'instant t ------------------------------------------------------------------------- */

function etatA(t) {
  const { gps, vitesse, imu, batteries: temperatures } = fenetre.mesures;
  const age = (s) => {
    const i = s ? indice(s.ts, t) : -1;
    return i < 0 ? Infinity : t - s.ts[i];
  };
  const e = { position: null, vitesse: null, cap: null, roulis: null, tangage: null, batteries: null };
  const source = gps ?? trace;
  if (age(source) < PERDU_MS) {
    const ecart = gps ? ECART_MS : PERDU_MS;
    e.position = { lat: interpoler(source.ts, source.lat, t, ecart),
      lon: interpoler(source.ts, source.lon, t, ecart) };
    if (gps) e.cap = interpolerCap(gps.ts, gps.cap, t, ecart);
  }
  if (age(vitesse) < ECART_MS) e.vitesse = interpoler(vitesse.ts, vitesse.ms, t, ECART_MS);
  if (age(imu) < ECART_MS) {
    const angle = (v) => (typeof v === "number" ? v / 100 : null);
    e.cap = angle(interpolerCap(imu.ts, imu.cap, t, ECART_MS, 36000)) ?? e.cap;
    e.roulis = angle(interpoler(imu.ts, imu.roulis, t, ECART_MS));
    e.tangage = angle(interpoler(imu.ts, imu.tangage, t, ECART_MS));
  }
  if (age(temperatures) < BATTERIES_MS) {
    const i = indice(temperatures.ts, t);
    e.batteries = { liste: temperatures.liste[i], max: temperatures.max[i] };
  }
  return e;
}

/* --- dessin -------------------------------------------------------------------------------------- */

export function planifier() {
  if (horloge && !image) image = requestAnimationFrame(dessiner);
}

function dessiner() {
  image = 0;
  if (!horloge) return;
  const mur = performance.now();
  const t = horloge.instant(mur);
  demanderTranches(t);
  const e = etatA(t);
  carte.bateau(e.position, e);
  instruments(e);
  batteries(e.batteries?.liste, e.batteries?.max);
  if (!horloge.enLecture || mur - derniereTrace > PERIODE_TRACE_MS) {
    derniereTrace = mur;
    const i = indice(trace.ts, t);
    const faite = i < 0 ? [] : trace.points.slice(0, trace.rang[i] + 1);
    if (e.position && faite.length) faite.push([e.position.lon, e.position.lat]);
    carte.trace(faite);
  }
  const ecoule = t - sortie.debut_ms;
  if (!curseurTenu) $("temps").value = ecoule;
  const instant = `${chrono(ecoule)} / ${chrono(sortie.fin_ms - sortie.debut_ms)}`;
  texte($("instant"), instant);
  if (horloge.enLecture) {
    if (horloge.finie(mur)) { horloge.pause(mur); majLecture(); } else planifier();
  }
}

/* --- commandes ------------------------------------------------------------------------------------- */

function majLecture() {
  texte($("lecture"), horloge?.enLecture ? T.pause : T.lire);
}

export function preparerLecteur() {
  $("vitesse-lecture").append(...VITESSES.map((v) => new Option("×" + v, v)));
  $("vitesse-lecture").addEventListener("change", (e) => {
    horloge?.choisirVitesse(Number(e.target.value), performance.now());
    planifier();
  });
  $("lecture").addEventListener("click", () => {
    if (!horloge) return;
    const mur = performance.now();
    if (horloge.enLecture) horloge.pause(mur); else horloge.lire(mur);
    majLecture();
    planifier();
  });
  const temps = $("temps");
  temps.addEventListener("pointerdown", () => { curseurTenu = true; });
  for (const fin of ["pointerup", "pointercancel", "change"]) {
    temps.addEventListener(fin, () => { curseurTenu = false; });
  }
  temps.addEventListener("input", () => {
    horloge?.sauter(sortie.debut_ms + Number(temps.value), performance.now());
    planifier();
  });
}

export function arreterRejeu() {
  generation++;
  clearTimeout(reprise);
  if (image) cancelAnimationFrame(image);
  image = 0;
  if (horloge) {
    carte.retirer();
    instruments({});
    batteries(null);
  }
  sortie = horloge = fenetre = trace = null;
  tranches = new Map();
  curseurTenu = false;
  for (const id of ["volet-sorties", "lecteur", "tableau"]) $(id).hidden = true;
  etat("");
}
