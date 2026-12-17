/*
 * Recharge la page quand le serveur en a une version plus recente (empreinte donnee avec
 * chaque reponse, voir api.js). Le direct et l'etat du bateau se rechargent tout seuls ;
 * ailleurs, ou s'il y a une saisie, une question ou un envoi en cours, un bandeau le propose.
 */
import { envoiEnCours, versionPerimee } from "./api.js";

const CLE_VUE = "vue-apres-mise-a-jour";
const VUES_SURES = new Set(["direct", "bateau", "ecran"]);
const SANS_TEXTE = new Set(["checkbox", "radio", "range", "button", "submit"]);

const touches = new Set();      // champs ou l'on a ecrit

function saisieEnCours() {
  for (const c of touches) if (!c.isConnected || !c.value) touches.delete(c);
  return touches.size > 0;
}

function recharger(vue) {
  sessionStorage.setItem(CLE_VUE, vue);
  location.reload();
}

/* Vue ouverte avant le rechargement, une seule fois ; null sinon */
export function vueAvantRechargement() {
  const vue = sessionStorage.getItem(CLE_VUE);
  sessionStorage.removeItem(CLE_VUE);
  return vue;
}

/* vueActive() : nom de la vue montree, null si la session n'est pas ouverte.
 * Rend la fonction a appeler quand on change de vue. */
export function surveillerVersion(vueActive) {
  const bandeau = document.getElementById("nouvelle-version");
  let lance = false;
  const verifier = () => {
    const vue = vueActive();
    if (lance || vue === null || !versionPerimee()) return;
    if (VUES_SURES.has(vue) && !saisieEnCours() && !envoiEnCours() && !document.querySelector("dialog[open]")) {
      lance = true;
      recharger(vue);
      return;
    }
    bandeau.hidden = false;
  };
  document.addEventListener("input", (e) => {
    if (e.target.matches("input, textarea") && !SANS_TEXTE.has(e.target.type)) touches.add(e.target);
  });
  document.getElementById("bouton-recharger").addEventListener("click", () => recharger(vueActive() ?? "direct"));
  window.addEventListener("version-perimee", verifier);
  return verifier;
}
