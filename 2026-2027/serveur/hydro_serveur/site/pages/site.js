/*
 * Site public : une seule carte, et trois vues choisies par l'adresse (elles se partagent) :
 *   #direct (par defaut), #rejeu (liste des sorties), #sortie-<id> (lecture).
 */
import { creerCarte } from "./carte.js";
import * as direct from "./direct.js";
import * as rejeu from "./rejeu.js";
import { preparerTableau } from "./tableau.js";
import { traduirePage } from "./textes.js";

traduirePage();
preparerTableau();
rejeu.preparerLecteur();

const carte = creerCarte(document.getElementById("carte"), {
  defaut: "3d", cle: "vue-carte",
  surMode: () => { direct.planifier(); rejeu.planifier(); },
});

/* Balises du parcours, si l'equipe les montre au public */
const PERIODE_BALISES_MS = 60000;
async function lireBalises() {
  if (document.hidden) return;
  try {
    const r = await fetch("/api/balises", { cache: "no-store" });
    if (r.ok) carte.balises(await r.json());
  } catch { /* site injoignable : dit par la vue en cours */ }
}
lireBalises();
setInterval(lireBalises, PERIODE_BALISES_MS);

function choisirVue() {
  const sortie = /^#sortie-(\d{1,9})$/.exec(location.hash);
  const enRejeu = sortie || location.hash === "#rejeu";
  direct.arreterDirect();
  rejeu.arreterRejeu();
  document.getElementById("lien-direct").toggleAttribute("aria-current", !enRejeu);
  document.getElementById("lien-rejeu").toggleAttribute("aria-current", !!enRejeu);
  if (sortie) rejeu.ouvrirSortie(carte, sortie[1]);
  else if (enRejeu) rejeu.montrerListe();
  else direct.demarrerDirect(carte);
}

window.addEventListener("hashchange", choisirVue);
choisirVue();
