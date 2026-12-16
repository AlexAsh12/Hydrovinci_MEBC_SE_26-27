/*
 * Vue Historique : liste des sorties ou periode libre, puis rejeu sur une seule horloge
 * (lecture, pause, x1 a x60, saut) que suivent la carte, les instruments et le curseur
 * des courbes ; export CSV de la periode.
 *
 * Memoire bornee, quelle que soit la duree de la periode : la page ne charge jamais les
 * mesures brutes d'une sortie entiere.
 * - trace entiere : /api/trace, TRACE_POINTS points au plus ;
 * - courbes : /api/series, un point par pixel, redemandees au zoom (courbes.js) ;
 * - instruments et bateau : une "fenetre" /api/series autour de l'instant (FENETRE_POINTS
 *   par champ, longueur selon la vitesse de lecture), redemandee quand l'horloge avance ;
 *   position et attitude y sont interpolees (horloge.js) ;
 * - "photo" de l'instant : /api/instant (derniere mesure de chaque sorte, 10 s au plus
 *   avant, au format du bateau) pour ce qui ne s'interpole pas (les deux BMS, les sondes,
 *   la source de la vitesse) et en attendant la fenetre apres un saut ; 3 par seconde au
 *   plus en lecture, une a chaque saut (la demande d'avant est annulee).
 * Les caps regroupes par le serveur sont des moyennes circulaires (historique.py).
 * Les instruments sont ceux du direct (instruments.js), nourris d'evenements rebatis au
 * format du bateau : memes unites que le tableau de bord du bateau.
 */
import { api, ErreurApi, heureServeur, obtenir } from "./api.js";
import { creerCarte } from "./carte.js";
import { creerCourbesHistorique } from "./courbes.js";
import { hauteurs } from "./lissage.js";
import { Horloge, VITESSES, indice, interpoler, interpolerCap } from "./horloge.js";
import { creerInstruments, NOEUDS } from "./instruments.js";

const $ = (id) => document.getElementById(id);

const TRACE_POINTS = 2000;
const FENETRE_POINTS = 800;
const FENETRE_MIN_MS = 60000;
const FENETRE_PAR_VITESSE_MS = 40000;   // une fenetre dure ~40 s de lecture
const ECART_MS = 5000;                  // trou de mesures : pas d'interpolation au-dela
const IMU_FRAIS_MS = 3000;              // comme le direct : cap de l'IMU s'il est frais
const PAS_HAUTEUR_MS = 250;
const ATTENTE_ERREUR_MS = 3000;
const PERIODE_PHOTO_MS = 333;           // en lecture : 3 par seconde au plus
const PERIODE_SAUT_MS = 100;            // curseur tire : une demande par 100 ms au plus
const PERIODE_PARCOURS_MS = 200;
const PERIODE_LIBRE_MS = 3 * 3600000;
const CHAMPS_FENETRE = ["imu.cap", "imu.roulis", "imu.tangage", "imu.incertitude", "mouv.acc_vertical",
  "gps.fix", "gps.lat", "gps.lon", "gps.vit", "gps.cap",
  "vitesse.ms", "vitesse.sigma", "power.mv", "power.ma", "power.mw"];

let vue = null;               // carte, instruments, courbes : crees une fois
let generation = 0;           // vue quittee ou periode changee : les reponses d'avant sont jetees
let genVue = 0;               // vue quittee : la liste des sorties d'avant est jetee
let image = 0;
let reveil = 0;               // minuterie qui relance le dessin (essai suivant)
let reveilA = Infinity;
let horloge = null;
let vitesse = 1;
let periode = null;           // { debut, fin, titre }
let traceP = null;            // reponse de /api/trace
let pointsTrace = [];         // [[lon, lat], ...] coupes par null aux trous de positions
let rangTrace = [];           // point i de traceP -> son rang dans pointsTrace
let capsTrace = [];           // route GPS, null si inconnue
let ecartTrace = ECART_MS;    // trou de la trace : au-dela, position inconnue
let fenetre = null;           // { debut, fin, longueur, pas, s: { champ: { ts, v } } }
let fenetreDemandee = null;   // { debut, fin, controle }
let fenetreRepos = 0;         // apres une erreur, pas de nouvelle demande avant (mur)
let photo = null;             // { instant, evs : reponse de /api/instant }
let photoDemandee = null;     // { instant, controle }
let photoUrgente = false;     // saut : la photo d'avant ne sert plus
let dernierePhoto = -Infinity;
let dernierParcours = -Infinity;
let curseurTenu = false;
let sortieChoisie = null;
let periodeTouchee = false;   // dates de la periode libre changees a la main

function texte(el, v) { if (el.textContent !== v) el.textContent = v; }
function erreurSession(e) { return e instanceof ErreurApi && e.statut === 401; }

/* --- formats ---------------------------------------------------------------------------- */

function duree(ms) {
  const s = Math.max(0, Math.round(ms / 1000));
  if (s < 60) return s + " s";
  if (s < 3600) return Math.floor(s / 60) + " min " + String(s % 60).padStart(2, "0") + " s";
  return Math.floor(s / 3600) + " h " + String(Math.floor((s % 3600) / 60)).padStart(2, "0");
}
function date(ms) {
  return new Date(ms).toLocaleString("fr-FR", { day: "2-digit", month: "2-digit", year: "numeric",
    hour: "2-digit", minute: "2-digit" });
}
function heure(ms) {
  return new Date(ms).toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}
/* valeur d'un <input type="datetime-local"> (heure du navigateur) */
function pourChamp(ms) {
  const d = new Date(ms);
  const n = (v) => String(v).padStart(2, "0");
  return `${d.getFullYear()}-${n(d.getMonth() + 1)}-${n(d.getDate())}T${n(d.getHours())}:${n(d.getMinutes())}`;
}

/* --- liste des sorties ------------------------------------------------------------------ */

function cellule(ligne, contenu, classe) {
  const td = document.createElement("td");
  if (classe) td.className = classe;
  if (contenu instanceof Node) td.append(contenu); else td.textContent = contenu;
  ligne.append(td);
  return td;
}

function montrerSorties(sorties) {
  const corps = $("corps-sorties");
  corps.replaceChildren();
  for (const s of sorties.slice().reverse()) {   // la plus recente en haut
    const tr = document.createElement("tr");
    tr.dataset.id = s.id;
    tr.classList.toggle("choisie", s.id === sortieChoisie);
    const b = document.createElement("button");
    b.type = "button";
    b.className = "lien";
    b.textContent = s.nom;
    b.title = "Rejouer cette sortie";
    const choisir = () => {
      sortieChoisie = s.id;
      for (const l of corps.children) l.classList.toggle("choisie", l === tr);
      choisirPeriode(s.debut_ms, s.fin_ms, s.nom + (s.publiee ? " · publiée" : ""));
    };
    b.addEventListener("click", choisir);
    tr.addEventListener("click", (e) => { if (e.target === tr || e.target.tagName === "TD") choisir(); });
    cellule(tr, date(s.debut_ms));
    cellule(tr, b);
    cellule(tr, duree(s.fin_ms - s.debut_ms), "nombre");
    cellule(tr, typeof s.distance_m === "number" ? (s.distance_m / 1000).toFixed(2) + " km" : "—", "nombre");
    cellule(tr, typeof s.vmax_ms === "number" ? (s.vmax_ms * NOEUDS).toFixed(1) + " nd" : "—", "nombre");
    cellule(tr, s.publiee ? "publiée" : "non", s.publiee ? "publiee" : "doux");
    corps.append(tr);
  }
  $("table-sorties").hidden = !sorties.length;
}

async function chargerSorties(gen) {
  const etat = $("etat-sorties");
  etat.classList.remove("erreur");
  texte(etat, "Chargement des sorties…");
  $("recharger-sorties").hidden = true;
  let r;
  try {
    r = await api("/api/sorties");
  } catch (e) {
    if (gen !== genVue || erreurSession(e)) return;
    etat.classList.add("erreur");
    texte(etat, "Liste des sorties indisponible (" + e.message + ") : la période libre reste utilisable.");
    $("recharger-sorties").hidden = false;
    return;
  }
  if (gen !== genVue) return;
  const sorties = Array.isArray(r && r.sorties) ? r.sorties : [];
  texte(etat, sorties.length ? "" : "Aucune sortie détectée pour l'instant.");
  montrerSorties(sorties);
}

/* --- choix de la periode ---------------------------------------------------------------- */

function couper() {
  if (fenetreDemandee) fenetreDemandee.controle.abort();
  fenetreDemandee = null;
  if (photoDemandee) photoDemandee.controle.abort();
  photoDemandee = null;
  clearTimeout(reveil);
  reveil = 0;
  reveilA = Infinity;
}

/* Redessine dans ms (garde la relance la plus proche) */
function reveiller(ms) {
  const a = performance.now() + ms;
  if (reveil && reveilA <= a) return;
  clearTimeout(reveil);
  reveilA = a;
  reveil = setTimeout(() => { reveil = 0; reveilA = Infinity; planifier(); }, ms);
}

async function choisirPeriode(debut, fin, titre) {
  couper();
  const gen = ++generation;
  periode = { debut, fin, titre };
  horloge = new Horloge(debut, fin, performance.now());
  horloge.choisirVitesse(vitesse, performance.now());
  traceP = null;
  pointsTrace = [];
  rangTrace = [];
  capsTrace = [];
  ecartTrace = ECART_MS;
  fenetre = null;
  fenetreRepos = 0;
  photo = null;
  photoUrgente = false;
  dernierePhoto = -Infinity;
  dernierParcours = -Infinity;

  $("rejeu").hidden = false;
  texte($("titre-periode"), titre);
  texte($("detail-periode"), date(debut) + " → " + date(fin) + " · " + duree(fin - debut));
  const curseur = $("curseur-temps");
  curseur.min = String(debut);
  curseur.max = String(fin);
  curseur.value = String(debut);
  texte($("etat-rejeu"), "");
  texte($("etat-export"), "");
  majBoutons();
  vue.carte.trace([]);
  vue.carte.traceComplete([]);
  vue.carte.bateau(null, { cap: null, roulis: null, tangage: null });
  vue.courbes.periode(debut, fin);
  planifier();
  chargerTrace(gen);
}

async function chargerTrace(gen) {
  const { debut, fin } = periode;
  let d;
  try {
    d = await api(`/api/trace?debut=${Math.floor(debut)}&fin=${Math.ceil(fin)}&points=${TRACE_POINTS}`);
  } catch (e) {
    if (gen !== generation || erreurSession(e)) return;
    texte($("etat-rejeu"), "Trace indisponible : " + e.message);
    return;
  }
  if (gen !== generation || !d || !Array.isArray(d.ts)) return;
  traceP = d;
  // trou : plus de 3 pas habituels (la trace est decimee) et jamais moins de ECART_MS
  ecartTrace = Math.max(ECART_MS, 3 * pasMedian(d.ts));
  pointsTrace = [];
  rangTrace = [];
  d.ts.forEach((ts, i) => {
    if (i && ts - d.ts[i - 1] > ecartTrace) pointsTrace.push(null);
    rangTrace.push(pointsTrace.length);
    pointsTrace.push([d.lon[i], d.lat[i]]);
  });
  capsTrace = d.cap.map((c) => (typeof c === "number" && c >= 0 ? c : null));
  vue.carte.traceComplete(pointsTrace);
  vue.carte.cadrer(pointsTrace);
  if (!pointsTrace.length) texte($("etat-rejeu"), "Aucune position GPS sur cette période.");
  // l'horloge, pas encore touchee, part de la premiere position
  const mur = performance.now();
  if (d.ts.length && !horloge.enLecture && horloge.instant(mur) === periode.debut) {
    horloge.sauter(d.ts[0], mur);
  }
  dernierParcours = -Infinity;
  planifier();
}

/* Periode libre par defaut : les 3 dernieres heures, fin arrondie a la minute suivante */
function periodeParDefaut() {
  if (periodeTouchee) return;
  const fin = Math.ceil(heureServeur() / 60000) * 60000;
  $("periode-fin").value = pourChamp(fin);
  $("periode-debut").value = pourChamp(fin - PERIODE_LIBRE_MS);
}

function periodeLibre(e) {
  e.preventDefault();
  const debut = new Date($("periode-debut").value).getTime();
  const fin = new Date($("periode-fin").value).getTime();
  const etat = $("etat-periode");
  if (!Number.isFinite(debut) || !Number.isFinite(fin)) { texte(etat, "Dates incomplètes."); return; }
  if (fin <= debut) { texte(etat, "La fin doit venir après le début."); return; }
  texte(etat, "");
  sortieChoisie = null;
  for (const l of $("corps-sorties").children) l.classList.remove("choisie");
  choisirPeriode(debut, fin, "Période du " + date(debut));
}

/* --- fenetre de mesures autour de l'instant --------------------------------------------- */

function longueurFenetre() {
  return Math.max(FENETRE_MIN_MS, vitesse * FENETRE_PAR_VITESSE_MS);
}

function bornesFenetre(t) {
  const longueur = longueurFenetre();
  let debut = Math.max(periode.debut, t - longueur / 4);
  const fin = Math.min(periode.fin, debut + longueur);
  debut = Math.max(periode.debut, Math.min(debut, fin - longueur));
  return { debut: Math.floor(debut), fin: Math.ceil(fin), longueur };
}

function couvre(f, t) { return f && t >= f.debut && t <= f.fin; }

function fenetreUtile(t) {
  if (!couvre(fenetre, t)) return false;
  const l = longueurFenetre();
  if (fenetre.longueur < l / 2 || fenetre.longueur > l * 2) return false;   // vitesse changee
  // en lecture, la suivante est demandee avant d'arriver au bout
  return !(horloge.enLecture && fenetre.fin < periode.fin &&
           t > fenetre.debut + 0.6 * (fenetre.fin - fenetre.debut));
}

function demanderFenetre(t, mur) {
  if (fenetreUtile(t) || mur < fenetreRepos) return;
  if (fenetreDemandee && couvre(fenetreDemandee, t)) return;    // elle arrive
  if (fenetreDemandee) fenetreDemandee.controle.abort();
  const b = bornesFenetre(t);
  if (b.fin <= b.debut) return;
  const controle = new AbortController();
  const demande = { ...b, controle };
  fenetreDemandee = demande;
  const gen = generation;
  api(`/api/series?debut=${b.debut}&fin=${b.fin}&champs=${encodeURIComponent(CHAMPS_FENETRE.join(","))}` +
      `&points=${FENETRE_POINTS}`, { signal: controle.signal })
    .then((r) => {
      if (gen !== generation || fenetreDemandee !== demande) return;
      fenetreDemandee = null;
      const s = {};
      for (const champ of CHAMPS_FENETRE) {
        const d = r && r[champ];
        if (!d) { s[champ] = { ts: [], v: [] }; continue; }
        // route GPS invalide (-1) : un trou, ni interpolee ni tenue
        s[champ] = { ts: d.ts, v: champ === "gps.cap" ? d.moy.map((c) => (c >= 0 ? c : null)) : d.moy };
      }
      const pas = Math.ceil((b.fin - b.debut + 1) / FENETRE_POINTS), acc = s["mouv.acc_vertical"];
      // lecture acceleree : mesures trop espacees pour en tirer une hauteur
      s.hauteur = pas <= PAS_HAUTEUR_MS ? hauteurs(acc.ts, acc.v.map((a) => a / 100)) : { ts: [], v: [] };
      fenetre = { debut: b.debut, fin: b.fin, longueur: b.longueur, pas, s };
      planifier();
    })
    .catch((e) => {
      if (e.name === "AbortError" || gen !== generation || fenetreDemandee !== demande) return;
      fenetreDemandee = null;
      if (erreurSession(e)) return;
      texte($("etat-rejeu"), "Mesures indisponibles : " + e.message + " (nouvel essai…)");
      fenetreRepos = performance.now() + ATTENTE_ERREUR_MS;
      reveiller(ATTENTE_ERREUR_MS);
    });
}

/* --- photo : etat a l'instant, /api/instant ------------------------------------------- */

function demanderPhoto(t, mur) {
  if (photo && photo.instant === t) return;
  if (photoDemandee) {
    if (photoDemandee.instant === t || !photoUrgente) return;   // elle arrive, ou en lecture
    photoDemandee.controle.abort();                              // saut : elle ne sert plus
    photoDemandee = null;
  }
  const intervalle = photoUrgente ? PERIODE_SAUT_MS : horloge.enLecture ? PERIODE_PHOTO_MS : 0;
  const attente = intervalle - (mur - dernierePhoto);
  if (attente > 0) { reveiller(attente); return; }
  photoUrgente = false;
  dernierePhoto = mur;
  const demande = { instant: t, controle: new AbortController() };
  photoDemandee = demande;
  const gen = generation;
  api(`/api/instant?t=${Math.floor(t)}`, { signal: demande.controle.signal })
    .then((evs) => {
      if (gen !== generation || photoDemandee !== demande) return;
      photoDemandee = null;
      photo = { instant: t, evs: evs || {} };
      planifier();
    })
    .catch((e) => {
      if (photoDemandee === demande) photoDemandee = null;
      if (e.name === "AbortError" || gen !== generation || erreurSession(e)) return;
      dernierePhoto = performance.now() + ATTENTE_ERREUR_MS;   // pas de nouvel essai avant 3 s
      reveiller(ATTENTE_ERREUR_MS + PERIODE_PHOTO_MS);
    });
}

/* --- etat a l'instant t, au format des evenements du bateau ----------------------------- */

function etatA(t) {
  const d = new Map();
  if (couvre(fenetre, t)) {
    const s = fenetre.s;
    const ecart = Math.max(ECART_MS, 3 * fenetre.pas);
    const tsAvant = (champ) => {
      const i = indice(s[champ].ts, t);
      return i < 0 ? null : s[champ].ts[i];
    };
    const val = (champ) => interpoler(s[champ].ts, s[champ].v, t, ecart);
    const tenue = (champ) => interpoler(s[champ].ts, s[champ].v, t, 0);   // valeur d'avant

    const tsImu = tsAvant("imu.roulis");
    if (tsImu !== null) {
      d.set("imu", { t: "imu", ts: tsImu, roulis: val("imu.roulis"), tangage: val("imu.tangage"),
        cap: interpolerCap(s["imu.cap"].ts, s["imu.cap"].v, t, ecart, 36000),
        incertitude: tenue("imu.incertitude") ?? -1 });
    }
    const tsHauteur = tsAvant("hauteur");
    if (tsHauteur !== null && t - tsHauteur < IMU_FRAIS_MS) {
      d.set("hauteur", { t: "hauteur", ts: tsHauteur, m: val("hauteur") });
    }
    const tsGps = tsAvant("gps.lat");
    if (tsGps !== null) {
      // route : null si la mesure d'avant est invalide ; tenue si celle d'apres l'est
      const route = interpolerCap(s["gps.cap"].ts, s["gps.cap"].v, t, ecart);
      d.set("gps", { t: "gps", ts: tsGps, fix: (tenue("gps.fix") ?? 0) >= 0.5 ? 1 : 0,
        lat: val("gps.lat"), lon: val("gps.lon"), vit: val("gps.vit") ?? 0, cap: route ?? -1 });
    }
    const tsVit = tsAvant("vitesse.ms");
    if (tsVit !== null) {
      const src = photo && photo.evs.vitesse && photo.evs.vitesse.src;
      d.set("vitesse", { t: "vitesse", ts: tsVit, ms: val("vitesse.ms"), sigma: tenue("vitesse.sigma") ?? -1,
        src: src || "historique" });
    }
    const tsPower = tsAvant("power.mw");
    if (tsPower !== null) {
      d.set("power", { t: "power", ts: tsPower, mv: val("power.mv"), ma: val("power.ma"), mw: val("power.mw") });
    }
  }
  // photo : seulement si elle a ete prise pres de t ; son age est celui vu a sa prise.
  // Elle complete la fenetre (BMS, sondes) et la remplace tant qu'elle n'est pas arrivee.
  if (photo && Math.abs(t - photo.instant) <= ECART_MS + 2 * vitesse * PERIODE_PHOTO_MS) {
    for (const [cle, ev] of Object.entries(photo.evs)) {
      if (!d.has(cle) && ev && typeof ev.ts === "number") {
        d.set(cle, { ...ev, ts: t - (photo.instant - ev.ts) });
      }
    }
  }
  return d;
}

function pasMedian(ts) {
  if (ts.length < 2) return 0;
  const pas = [];
  for (let i = 1; i < ts.length; i++) pas.push(ts[i] - ts[i - 1]);
  pas.sort((a, b) => a - b);
  return pas[pas.length >> 1];
}

/* Trou de mesures de la fenetre : au-dela, la derniere position n'est plus celle du bateau */
function ecartFenetre() {
  return fenetre ? Math.max(ECART_MS, 3 * fenetre.pas) : ECART_MS;
}

/* Position et attitude du bateau (degres, cf. carte.js) : mesures fines, sinon la trace
 * entiere. Dans un trou de positions (fix perdu, ou plus de mesure depuis plus que l'ecart
 * permis), position null : la carte montre le bateau perdu a sa derniere position, comme
 * le direct. Roulis et tangage : ceux de l'IMU s'ils sont frais, sinon null. */
function bateauA(t, etat) {
  const g = etat.get("gps"), imu = etat.get("imu");
  let position = null, cap = null;
  if (g) {
    if (g.fix && typeof g.lat === "number" && typeof g.lon === "number" && t - g.ts <= ecartFenetre()) {
      position = { lat: g.lat, lon: g.lon };
      if (g.cap >= 0) cap = g.cap;
    }
  } else if (traceP) {
    const ts = traceP.ts;
    const i = indice(ts, t);
    const suite = i >= 0 && i + 1 < ts.length && ts[i + 1] - ts[i] <= ecartTrace;
    if (i >= 0 && (suite || t - ts[i] <= ecartTrace)) {
      position = { lat: interpoler(ts, traceP.lat, t, ecartTrace), lon: interpoler(ts, traceP.lon, t, ecartTrace) };
      cap = interpolerCap(ts, capsTrace, t, ecartTrace);
    }
  }
  let roulis = null, tangage = null;
  if (imu && t - imu.ts < IMU_FRAIS_MS) {
    if (typeof imu.cap === "number") cap = imu.cap / 100;
    if (typeof imu.roulis === "number") roulis = imu.roulis / 100;
    if (typeof imu.tangage === "number") tangage = imu.tangage / 100;
  }
  return { position, attitude: { cap, roulis, tangage, hauteur: etat.get("hauteur")?.m ?? null } };
}

/* --- dessin : une fois par image en lecture, a chaque changement sinon ------------------ */

function planifier() {
  if (!image && vue && horloge) image = requestAnimationFrame(dessiner);
}

function dessiner() {
  image = 0;
  if (!horloge) return;
  const mur = performance.now();
  const t = horloge.instant(mur);
  try {
    demanderFenetre(t, mur);
    demanderPhoto(t, mur);
    const etat = etatA(t);
    vue.instruments.maj(etat, t);
    const { position, attitude } = bateauA(t, etat);
    vue.carte.bateau(position, attitude);
    if (traceP && (!horloge.enLecture || mur - dernierParcours >= PERIODE_PARCOURS_MS)) {
      dernierParcours = mur;
      const i = indice(traceP.ts, t);
      const fait = i < 0 ? [] : pointsTrace.slice(0, rangTrace[i] + 1);
      if (position && fait.length) fait.push([position.lon, position.lat]);
      vue.carte.trace(fait);
    }
    vue.courbes.curseur(t);
    if (!curseurTenu) {
      const c = $("curseur-temps");
      const v = String(Math.round(t));
      if (c.value !== v) c.value = v;
    }
    texte($("instant-rejeu"), heure(t) + " · " + duree(t - periode.debut) + " / " + duree(periode.fin - periode.debut));
    if (fenetre && !fenetreDemandee && mur >= fenetreRepos && $("etat-rejeu").textContent.startsWith("Mesures")) {
      texte($("etat-rejeu"), "");
    }
  } catch (e) {
    console.error("rejeu : dessin", e);
  }
  if (horloge.enLecture) {
    if (horloge.finie(mur)) {
      horloge.pause(mur);
      majBoutons();
    } else {
      planifier();
    }
  }
}

/* --- commandes du lecteur ---------------------------------------------------------------- */

function majBoutons() {
  const b = $("bouton-lecture");
  const lecture = horloge && horloge.enLecture;
  texte(b, lecture ? "❚❚ Pause" : "▶ Lecture");
  b.setAttribute("aria-pressed", String(!!lecture));
  for (const v of document.querySelectorAll("#vitesses button")) {
    const choisi = Number(v.dataset.vitesse) === vitesse;
    v.classList.toggle("choisi", choisi);
    v.setAttribute("aria-pressed", String(choisi));
  }
}

function basculerLecture() {
  if (!horloge) return;
  const mur = performance.now();
  if (horloge.enLecture) horloge.pause(mur); else horloge.lire(mur);
  majBoutons();
  planifier();
}

function choisirVitesse(v) {
  vitesse = v;
  if (horloge) horloge.choisirVitesse(v, performance.now());
  majBoutons();
  planifier();
}

function sauter(t) {
  if (!horloge) return;
  horloge.sauter(t, performance.now());
  photoUrgente = true;
  planifier();
}

async function exporter() {
  if (!periode) return;
  const sorte = $("sorte-export").value;
  const { debut, fin } = periode;
  const nom = `${sorte}_${Math.floor(debut)}_${Math.ceil(fin)}.csv`;
  const etat = $("etat-export");
  const bouton = $("bouton-export");
  etat.classList.remove("erreur");
  texte(etat, "Export en cours…");
  bouton.disabled = true;
  try {
    const r = await obtenir(`/api/export.csv?sorte=${sorte}&debut=${Math.floor(debut)}&fin=${Math.ceil(fin)}`);
    const lien = document.createElement("a");
    lien.href = URL.createObjectURL(await r.blob());
    lien.download = nom;
    document.body.append(lien);
    lien.click();
    lien.remove();
    setTimeout(() => URL.revokeObjectURL(lien.href), 60000);
    texte(etat, "Exporté : " + nom);
  } catch (e) {
    if (!erreurSession(e)) {
      etat.classList.add("erreur");
      texte(etat, "Échec de l'export : " + e.message);
    }
  } finally {
    bouton.disabled = false;
  }
}

/* --- demarrage et arret ------------------------------------------------------------------ */

function creerVue() {
  vue = {
    carte: creerCarte($("carte-historique"), { cle: "mode-carte", surMode: () => planifier() }),
    instruments: creerInstruments($("instruments-historique")),
    courbes: creerCourbesHistorique($("courbes-historique"), { surSaut: sauter }),
  };
  const zone = $("vitesses");
  for (const v of VITESSES) {
    const b = document.createElement("button");
    b.type = "button";
    b.dataset.vitesse = String(v);
    b.textContent = "×" + v;
    b.title = "Vitesse de lecture ×" + v;
    b.addEventListener("click", () => choisirVitesse(v));
    zone.append(b);
  }
  $("bouton-lecture").addEventListener("click", basculerLecture);
  const curseur = $("curseur-temps");
  curseur.addEventListener("pointerdown", () => { curseurTenu = true; });
  curseur.addEventListener("pointerup", () => { curseurTenu = false; });
  curseur.addEventListener("input", () => sauter(Number(curseur.value)));
  curseur.addEventListener("change", () => { curseurTenu = false; });
  $("bouton-export").addEventListener("click", exporter);
  $("formulaire-periode").addEventListener("submit", periodeLibre);
  $("recharger-sorties").addEventListener("click", () => chargerSorties(genVue));
  for (const id of ["periode-debut", "periode-fin"]) {
    $(id).addEventListener("input", () => { periodeTouchee = true; });
  }
  api("/api/champs").then((l) => vue.courbes.champs(l)).catch(() => { /* liste par defaut */ });
  majBoutons();
}

export function demarrerHistorique() {
  if (!vue) creerVue();
  arreterHistorique();
  chargerSorties(genVue);
  api("/api/balises").then((r) => vue.carte.balises(r.balises)).catch(() => { /* carte sans balises */ });
  periodeParDefaut();
  if (periode && !traceP) chargerTrace(generation);   // coupee en quittant la vue
  vue.courbes.reprendre();
  majBoutons();
  planifier();
}

/* Quitte la vue : plus aucune demande, minuterie ni image ; la periode et l'instant sont
 * gardes (en pause) pour le retour. */
export function arreterHistorique() {
  generation++;
  genVue++;
  couper();
  if (image) cancelAnimationFrame(image);
  image = 0;
  if (horloge && horloge.enLecture) horloge.pause(performance.now());
  if (vue) vue.courbes.arreter();
  if (vue) majBoutons();
}
