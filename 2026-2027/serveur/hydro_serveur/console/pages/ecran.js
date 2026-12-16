/*
 * Onglet Ecran : copie de ce que la Pi Zero du bateau affiche en HDMI. Ce n'est pas une
 * capture : c'est la meme page, a la taille de l'ecran, nourrie par les memes evenements.
 * La page est dans un cadre (/ecran/) ; pont.js, dans ce cadre, appelle window.hydroEcran.
 */
import { api, demander } from "./api.js";
import { cycle, el } from "./admin_outils.js";
import { SORTES_SERVEUR, suivreDirect } from "./flux_direct.js";

const TAILLES = ["1920x1080", "1280x720", "1024x600", "800x480"];
const CLE = "taille-ecran";
const DEMANDES = /^(trace|tuiles\/\d{1,2}\/\d{1,7}\/\d{1,7}\.png)$/;   // ce que la page peut demander

const vie = cycle();
const derniers = new Map();
let e = null;
let arreterFlux = null;
let page = null;                 // { recevoir, couper } : donnes par la page du cadre
let version = null;
let enLigne = null;
let choix = localStorage.getItem(CLE) || "auto";

window.hydroEcran = {
  brancher(recevoir, couper) {
    page = { recevoir, couper };
    for (const ev of derniers.values()) recevoir(ev);
    if (enLigne === false) couper();
  },
  demander(adresse) {
    return DEMANDES.test(adresse) ? demander("/api/ecran/" + adresse) : Promise.reject(new Error("demande refusée"));
  },
};

function taille() {
  const etat = derniers.get("etat");
  const voulue = choix === "auto" ? (etat && etat.ecran) || TAILLES[0] : choix;
  const m = /^(\d{3,4})x(\d{3,4})/.exec(voulue);
  return m ? [Number(m[1]), Number(m[2])] : [1920, 1080];
}

/* Le cadre a la vraie taille de l'ecran, reduit pour tenir dans la page */
function ajuster() {
  const [l, h] = taille();
  const place = Math.min(e.zone.clientWidth, ((window.innerHeight - 160) * l) / h);
  const k = Math.max(0.1, place / l);
  Object.assign(e.cadre.style, { width: l + "px", height: h + "px", transform: `scale(${k})` });
  Object.assign(e.boite.style, { width: l * k + "px", height: h * k + "px" });
}

function creer() {
  e = {
    branche: el("span", { classe: "pastille" }), affichage: el("span", { classe: "pastille" }),
    avis: el("p", { classe: "alerte", hidden: true }), zone: el("div", { classe: "zone-ecran" }),
    boite: el("div", { classe: "boite-ecran" }), cadre: el("iframe", { title: "Copie de l'écran du bateau" }),
  };
  const liste = el("select", { "aria-label": "Taille de l'écran" },
    el("option", { value: "auto", texte: "Taille : celle de l'écran du bateau" }),
    ...TAILLES.map((t) => el("option", { value: t, texte: t.replace("x", " × ") })));
  liste.value = choix;
  liste.addEventListener("change", () => { choix = liste.value; localStorage.setItem(CLE, choix); ajuster(); });
  e.zone.append(e.boite);
  e.boite.append(e.cadre);
  document.getElementById("contenu-ecran").append(
    el("div", { classe: "ligne" }, el("div", { classe: "bandeau" }, e.branche, e.affichage),
      el("div", { classe: "choix-taille" }, liste)),
    e.avis, e.zone);
  new ResizeObserver(ajuster).observe(e.zone);
  window.addEventListener("resize", () => { if (arreterFlux) ajuster(); });
}

function pastille(noeud, texte, classe) { noeud.textContent = texte; noeud.className = "pastille " + classe; }

function montrerEtat() {
  const etat = derniers.get("etat"), v = derniers.get("version");
  if (!etat || etat.ecran === undefined || enLigne === false) pastille(e.branche, "Écran HDMI : inconnu", "");
  else if (etat.ecran) pastille(e.branche, "Écran HDMI branché (" + etat.ecran.replace("x", " × ") + ")", "ok");
  else pastille(e.branche, "Aucun écran HDMI branché", "attention");
  if (!etat || etat.affichage === undefined || enLigne === false) pastille(e.affichage, "Affichage : inconnu", "");
  else pastille(e.affichage, etat.affichage ? "Affichage lancé" : "Affichage arrêté", etat.affichage ? "ok" : "mauvais");
  const avis = enLigne === false ? "Bateau hors ligne : dernière image reçue."
    : version && v && v.web !== version ? "Le bateau n'a pas la même version de la page que le serveur : cette copie peut différer de son écran."
    : "";
  e.avis.textContent = avis;
  e.avis.hidden = !avis;
}

function surEvenement(ev) {
  if (typeof ev.t !== "string") return;
  if (ev.t === "presence" || (ev.t === "liaison" && !ev.connecte)) {
    if (ev.t === "presence") enLigne = ev.en_ligne;
    if (page && (ev.t === "liaison" || ev.en_ligne === false)) page.couper();
    montrerEtat();
  }
  if (SORTES_SERVEUR.has(ev.t)) return;
  const nouvelle = ev.t === "etat" && ev.ecran !== derniers.get("etat")?.ecran;
  derniers.set(ev.t === "bms" ? "bms" + ev.id : ev.t, ev);
  if (page) page.recevoir(ev);
  if (ev.t === "etat" || ev.t === "version") montrerEtat();
  if (nouvelle) ajuster();
}

export function demarrerEcran() {
  if (!e) creer();
  arreterEcran();
  enLigne = null;
  e.cadre.src = "ecran/?kiosque";
  ajuster();
  montrerEtat();
  arreterFlux = suivreDirect(surEvenement, (etat) => { if (etat === "perdue" && page) page.couper(); });
  if (!version) {
    api("/api/ecran", { signal: vie.signal }).then((r) => { version = r.version; montrerEtat(); }).catch(() => {});
  }
}

export function arreterEcran() {
  vie.arreter();
  if (arreterFlux) arreterFlux();
  arreterFlux = null;
  page = null;
  derniers.clear();
  if (e) e.cadre.src = "about:blank";     // la page du cadre s'arrete vraiment
}
