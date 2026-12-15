/*
 * Outils communs des sections d'administration : construction du DOM (toujours par
 * textContent, jamais d'innerHTML avec une donnee), formats, dialogue de confirmation,
 * messages d'etat, et le cycle "chargement + minuterie" d'une section.
 */
import { ErreurApi } from "./api.js";

/* Element avec attributs et enfants (texte ou noeuds). `classe`, `texte`, `surClic` sont
 * des raccourcis ; le reste va dans les attributs. */
export function el(balise, options = {}, ...enfants) {
  const e = document.createElement(balise);
  for (const [cle, valeur] of Object.entries(options)) {
    if (valeur === undefined || valeur === null || valeur === false) continue;
    if (cle === "classe") e.className = valeur;
    else if (cle === "texte") e.textContent = valeur;
    else if (cle === "surClic") e.addEventListener("click", valeur);
    else if (valeur === true) e.setAttribute(cle, "");
    else e.setAttribute(cle, valeur);
  }
  for (const enfant of enfants) {
    if (enfant === null || enfant === undefined) continue;
    e.append(enfant);   // une chaine devient un noeud texte : aucun HTML interprete
  }
  return e;
}

export function vider(e) { e.replaceChildren(); }

/* --- formats (heure du navigateur, comme le reste de la console) ------------------------ */

export function date(ms) {
  if (!Number.isFinite(ms)) return "—";
  return new Date(ms).toLocaleString("fr-FR", { day: "2-digit", month: "2-digit", year: "numeric",
    hour: "2-digit", minute: "2-digit" });
}
export function dateSecondes(ms) {
  if (!Number.isFinite(ms)) return "—";
  return new Date(ms).toLocaleString("fr-FR", { day: "2-digit", month: "2-digit", year: "numeric",
    hour: "2-digit", minute: "2-digit", second: "2-digit" });
}
export function duree(ms) {
  const s = Math.max(0, Math.round(ms / 1000));
  if (s < 60) return s + " s";
  if (s < 3600) return Math.floor(s / 60) + " min " + String(s % 60).padStart(2, "0") + " s";
  return Math.floor(s / 3600) + " h " + String(Math.floor((s % 3600) / 60)).padStart(2, "0");
}
export function octets(n) {
  if (!Number.isFinite(n)) return "—";
  if (n < 1024) return n + " o";
  if (n < 1024 * 1024) return (n / 1024).toFixed(1) + " Ko";
  if (n < 1024 * 1024 * 1024) return (n / 1024 / 1024).toFixed(1) + " Mo";
  return (n / 1024 / 1024 / 1024).toFixed(2) + " Go";
}
export function mo(valeur) {
  if (!Number.isFinite(valeur)) return "—";
  if (valeur >= 1024) return (valeur / 1024).toFixed(1) + " Go";
  return Math.round(valeur * 10) / 10 + " Mo";
}

/* valeur d'un <input type="datetime-local" step="1"> (heure du navigateur), et retour */
export function pourChamp(ms) {
  const d = new Date(ms);
  const n = (v) => String(v).padStart(2, "0");
  return `${d.getFullYear()}-${n(d.getMonth() + 1)}-${n(d.getDate())}`
    + `T${n(d.getHours())}:${n(d.getMinutes())}:${n(d.getSeconds())}`;
}
export function depuisChamp(valeur) {
  const ms = new Date(valeur).getTime();
  return Number.isFinite(ms) ? ms : null;
}

/* --- messages d'etat -------------------------------------------------------------------- */

export function messageErreur(e) {
  if (e instanceof ErreurApi) return e.statut === 503 ? "Le collecteur est injoignable : réessayer dans un instant." : e.message;
  return String(e && e.message || e);
}

/* Ecrit un texte d'etat dans un element (classe "erreur" pour une erreur) */
export function dire(cible, texte, erreur = false) {
  cible.textContent = texte;
  cible.classList.toggle("erreur", erreur);
}

export function erreurSession(e) { return e instanceof ErreurApi && e.statut === 401; }

/* Session perdue (401) ou deconnexion : aucun dialogue ne reste ouvert sur l'ecran de
 * connexion (leur evenement "close" efface ce qu'ils montraient, un code par exemple). */
function fermerDialogues() {
  for (const d of document.querySelectorAll("dialog.confirmation")) d.close("non");
}
window.addEventListener("session-perdue", fermerDialogues);
window.addEventListener("jeton-oublie", fermerDialogues);

/* --- dialogue de confirmation ----------------------------------------------------------- */

/* Demande une confirmation ; rend true si la personne confirme. `corps` : texte ou noeud. */
export function confirmer({ titre, corps, bouton, danger = false }) {
  return new Promise((resolve) => {
    const dialogue = el("dialog", { classe: "confirmation" });
    const confirme = el("button", { type: "submit", value: "oui", classe: danger ? "principal danger" : "principal", texte: bouton });
    const annule = el("button", { type: "submit", value: "non", texte: "Annuler" });
    const formulaire = el("form", { method: "dialog" },
      el("h2", { texte: titre }),
      el("p", {}, corps),
      el("div", { classe: "ligne" }, annule, confirme));
    dialogue.append(formulaire);
    dialogue.addEventListener("close", () => {
      const oui = dialogue.returnValue === "oui";
      dialogue.remove();
      resolve(oui);
    });
    document.body.append(dialogue);
    dialogue.showModal();
    annule.focus();
  });
}

/* --- cycle d'une section ---------------------------------------------------------------- */

/* Etat d'une section : une generation qui change a chaque arret, pour qu'une reponse
 * arrivee apres avoir quitte la section ne dessine rien. `annuler` coupe les demandes. */
export function cycle() {
  let controle = new AbortController();
  let generation = 0;
  const minuteries = new Set();
  return {
    get signal() { return controle.signal; },
    get generation() { return generation; },
    actuel(g) { return g === generation; },
    minuterie(fn, ms) {
      const id = setInterval(fn, ms);
      minuteries.add(id);
      return id;
    },
    arreter() {
      generation++;
      controle.abort();
      controle = new AbortController();
      for (const id of minuteries) clearInterval(id);
      minuteries.clear();
    },
  };
}
