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
