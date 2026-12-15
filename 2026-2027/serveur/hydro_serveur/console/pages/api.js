/*
 * Appels a l'API de la console : jeton de session dans sessionStorage, envoye dans
 * l'en-tete Authorization (pas de cookie). Un 401 n'importe ou efface le jeton et
 * previent la page (evenement "session-perdue" sur window) : retour a la connexion.
 */
const CLE_JETON = "jeton";
const SILENCE_FLUX_MS = 40000;   // battement du serveur toutes les 15 s
const LIGNE_MAX = 1000000;

export class ErreurApi extends Error {
  constructor(message, statut) {
    super(message);
    this.statut = statut;
  }
}

/* dev.py donne http://localhost:8081/#jeton=... : on range le jeton et on l'efface de
 * l'adresse (ni historique, ni marque-page, ni capture d'ecran) */
export function lireJetonAdresse() {
  const m = /(?:^#|&)jeton=([^&]+)/.exec(location.hash);
  if (!m) return;
  sessionStorage.setItem(CLE_JETON, decodeURIComponent(m[1]));
  history.replaceState(null, "", location.pathname + location.search);
}

export function jeton() { return sessionStorage.getItem(CLE_JETON); }
export function garderJeton(valeur) { sessionStorage.setItem(CLE_JETON, valeur); }
export function oublierJeton() { sessionStorage.removeItem(CLE_JETON); }

function sessionPerdue() {
  oublierJeton();
  window.dispatchEvent(new Event("session-perdue"));
}

function entetes(autres = {}) {
  const h = { ...autres };
  const j = jeton();
  if (j) h.Authorization = "Bearer " + j;
  return h;
}

/* Heure du serveur, tiree de l'en-tete Date des reponses (le PC et la Pi peuvent ne
 * pas avoir la meme heure) */
let repereServeur = null;
function noterDate(reponse) {
  const d = Date.parse(reponse.headers.get("date") || "");
  if (Number.isFinite(d)) repereServeur = { serveur: d, local: performance.now() };
}
export function heureServeur() {
  return repereServeur ? repereServeur.serveur + (performance.now() - repereServeur.local) : Date.now();
}

/* Appel JSON : GET sans corps, POST avec. Rend le JSON ; leve ErreurApi sinon. */
export async function api(chemin, { corps, methode, signal } = {}) {
  const options = {
    method: methode || (corps === undefined ? "GET" : "POST"),
    headers: entetes(corps === undefined ? {} : { "Content-Type": "application/json" }),
    cache: "no-store",
    signal,
  };
  if (corps !== undefined) options.body = JSON.stringify(corps);
  let r;
  try {
    r = await fetch(chemin, options);
  } catch (e) {
    if (e.name === "AbortError") throw e;
    throw new ErreurApi("console injoignable", 0);
  }
  noterDate(r);
  if (r.status === 401) {
    sessionPerdue();
    throw new ErreurApi("session expirée", 401);
  }
  let donnees = null;
  if ((r.headers.get("content-type") || "").includes("json")) {
    try { donnees = await r.json(); } catch { donnees = null; }
  }
  if (!r.ok) throw new ErreurApi((donnees && donnees.erreur) || "erreur " + r.status, r.status);
  return donnees;
}

/* GET d'un contenu qui n'est pas du JSON (CSV) : rend la Response, corps non lu.
 * Memes regles qu'api() : jeton dans l'en-tete, 401 -> connexion, ErreurApi sinon. */
export async function obtenir(chemin, { signal } = {}) {
  let r;
  try {
    r = await fetch(chemin, { headers: entetes(), cache: "no-store", signal });
  } catch (e) {
    if (e.name === "AbortError") throw e;
    throw new ErreurApi("console injoignable", 0);
  }
  noterDate(r);
  if (r.status === 401) {
    sessionPerdue();
    throw new ErreurApi("session expirée", 401);
  }
  if (!r.ok) {
    let message = "erreur " + r.status;
    try { message = (await r.json()).erreur || message; } catch { /* corps illisible */ }
    throw new ErreurApi(message, r.status);
  }
  return r;
}

/* Lit un flux text/event-stream par fetch (EventSource ne sait pas envoyer l'en-tete
 * Authorization). surEvenement(objet) pour chaque bloc "data:" JSON ; surOuvert() une
 * fois la reponse acceptee. Rend la main a la fin du flux ; leve une erreur sinon
 * (coupure, flux muet plus de 40 s, 401). */
export async function lireFlux(chemin, surEvenement, { signal, surOuvert } = {}) {
  const controle = new AbortController();
  const arreter = () => controle.abort();
  if (signal) {
    if (signal.aborted) arreter();
    signal.addEventListener("abort", arreter, { once: true });
  }
  let muet = 0;
  const veiller = () => {
    clearTimeout(muet);
    muet = setTimeout(arreter, SILENCE_FLUX_MS);
  };
  try {
    veiller();
    const r = await fetch(chemin, {
      headers: entetes({ Accept: "text/event-stream" }), cache: "no-store", signal: controle.signal,
    });
    noterDate(r);
    if (r.status === 401) {
      sessionPerdue();
      throw new ErreurApi("session expirée", 401);
    }
    if (!r.ok || !r.body) throw new ErreurApi("flux : erreur " + r.status, r.status);
    if (surOuvert) surOuvert();
    const lecteur = r.body.pipeThrough(new TextDecoderStream()).getReader();
    let reste = "";
    let donnees = [];
    for (;;) {
      const { value, done } = await lecteur.read();
      if (done) return;
      veiller();
      reste += value;
      let fin;
      while ((fin = reste.indexOf("\n")) >= 0) {
        let ligne = reste.slice(0, fin);
        reste = reste.slice(fin + 1);
        if (ligne.endsWith("\r")) ligne = ligne.slice(0, -1);
        if (ligne === "") {
          if (!donnees.length) continue;
          const texte = donnees.join("\n");
          donnees = [];
          let ev;
          try { ev = JSON.parse(texte); } catch { continue; }
          if (ev && typeof ev === "object") surEvenement(ev);
        } else if (ligne.startsWith("data:")) {
          donnees.push(ligne.slice(ligne[5] === " " ? 6 : 5));
        }
        // ": battement" et autres champs : ignores
      }
      if (reste.length > LIGNE_MAX) throw new ErreurApi("flux : ligne trop longue", 0);
    }
  } finally {
    clearTimeout(muet);
    if (signal) signal.removeEventListener("abort", arreter);
  }
}
