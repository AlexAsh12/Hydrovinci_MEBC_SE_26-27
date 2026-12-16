/*
 * Section Balises : points du parcours places par leurs coordonnees GPS (une ou plusieurs
 * lignes collees, ou un clic sur la carte), montres sur les cartes de la console et, si
 * l'equipe le demande, sur le site public.
 */
import { api } from "./api.js";
import { COULEURS_BALISE, creerCarte } from "./carte.js";
import { ecrire, lireLigne, lireLignes, montrer } from "./coordonnees.js";
import { el, vider, confirmer, dire, messageErreur, erreurSession, cycle } from "./admin_outils.js";

const vie = cycle();
let racine = null;
let carte = null;
let champ, couleur, etat, corps, table, bascule, texteBascule, boutonVider;
let balises = [];
let publiques = false;
let enEdition = null;   // id de la balise en cours de modification
let cadrees = false;    // la carte a deja ete amenee sur les balises

function choixCouleur(valeur) {
  return el("select", { "aria-label": "Couleur" },
    ...Object.keys(COULEURS_BALISE).map((c) => el("option", { value: c, texte: c, selected: c === valeur })));
}

function bouton(texte, surClic, classe) {
  return el("button", { type: "button", texte, classe, surClic });
}

function creer() {
  racine = document.getElementById("contenu-balises");
  champ = el("textarea", { rows: "4", spellcheck: "false", id: "champ-balises",
    placeholder: "Bouée 1 ; 43.7350 ; 7.4250\nBouée 2 ; 43°44.100'N 7°25.500'E" });
  couleur = choixCouleur("jaune");
  etat = el("p", { classe: "etat-commande", role: "status" });
  bascule = el("button", { type: "button", role: "switch", "aria-checked": "false", classe: "bascule",
    "aria-label": "Montrer les balises sur le site public", surClic: changerPublic }, el("span"));
  texteBascule = el("small");
  boutonVider = bouton("Tout supprimer", toutSupprimer);
  corps = el("tbody");
  table = el("table", { hidden: true },
    el("thead", {}, el("tr", {}, ...["Nom", "Position", "Couleur", "Actions"].map((t) => el("th", { texte: t })))), corps);
  const zoneCarte = el("div", { classe: "carte" });
  const formulaire = el("form", { classe: "panneau edition" },
    el("label", {}, "Une balise par ligne : nom, latitude, longitude", champ),
    el("small", { classe: "doux", texte: "Un clic sur la carte écrit la position ici. Sans nom, la balise est numérotée." }),
    el("div", { classe: "ligne" }, el("label", {}, "Couleur", couleur),
      el("button", { type: "submit", classe: "principal", texte: "Ajouter" })));
  formulaire.addEventListener("submit", (e) => { e.preventDefault(); ajouter(); });
  racine.append(
    el("div", { classe: "interrupteur" }, bascule,
      el("div", {}, el("strong", { texte: "Montrer les balises sur le site public" }), texteBascule)),
    etat,
    el("div", { classe: "grille-balises" }, formulaire, el("div", { classe: "panneau panneau-carte" }, zoneCarte)),
    el("div", { classe: "liste-admin" }, table),
    el("div", { classe: "ligne" }, el("span"), boutonVider));
  carte = creerCarte(zoneCarte, { surPointer: pointer });
}

function pointer({ lat, lon }) {
  const avant = champ.value.trimEnd();
  champ.value = (avant ? avant + "\n" : "") + ecrire(lat, lon);
  champ.focus();
}

/* "Balise 4" : premier numero libre */
function nommer(nouvelles) {
  const pris = new Set([...balises, ...nouvelles].map((b) => b.nom));
  let n = 1;
  for (const b of nouvelles) {
    if (b.nom) continue;
    while (pris.has("Balise " + n)) n++;
    b.nom = "Balise " + n;
    pris.add(b.nom);
  }
}

/* Envoie une demande, puis montre la liste que rend le collecteur */
async function demander(chemin, envoi, message) {
  const g = vie.generation;
  if (envoi) dire(etat, "Envoi…");
  try {
    const r = await api(chemin, { corps: envoi, signal: vie.signal });
    if (!vie.actuel(g)) return false;
    ({ balises, publiques } = r);
    dire(etat, message);
    dessiner();
    return true;
  } catch (e) {
    if (e.name !== "AbortError" && vie.actuel(g) && !erreurSession(e)) {
      dire(etat, "Échec : " + messageErreur(e), true);
    }
    return false;
  }
}

async function ajouter() {
  const lues = lireLignes(champ.value);
  if (lues.erreurs.length) { dire(etat, "Rien n'est ajouté. " + lues.erreurs.join(" ; "), true); return; }
  if (!lues.balises.length) { dire(etat, "Écrire au moins une position.", true); return; }
  nommer(lues.balises);
  const nouvelles = lues.balises.map((b) => ({ ...b, couleur: couleur.value }));
  const n = nouvelles.length;
  cadrees = false;
  if (await demander("/api/balises/ajouter", { balises: nouvelles },
    n === 1 ? `« ${nouvelles[0].nom} » est ajoutée.` : `${n} balises ajoutées.`)) champ.value = "";
}

async function supprimer(b) {
  if (!await confirmer({ titre: "Supprimer la balise ?", corps: `« ${b.nom} » disparaîtra de toutes les cartes.`,
    bouton: "Supprimer", danger: true })) return;
  demander("/api/balises/supprimer", { id: b.id }, `« ${b.nom} » est supprimée.`);
}

async function toutSupprimer() {
  if (!await confirmer({ titre: "Supprimer toutes les balises ?", danger: true, bouton: "Tout supprimer",
    corps: `${balises.length} balise(s) disparaîtront de toutes les cartes.` })) return;
  demander("/api/balises/vider", {}, "Toutes les balises sont supprimées.");
}

async function changerPublic() {
  if (!publiques && !await confirmer({ titre: "Montrer les balises au public ?",
    corps: "Le nom et la position de toutes les balises deviendront visibles par tout le monde sur le site public.",
    bouton: "Montrer", danger: true })) return;
  demander("/api/balises/publiques", { publiques: !publiques },
    publiques ? "Les balises ne sont plus publiques." : "Les balises sont visibles sur le site public.");
}

function dessiner() {
  bascule.setAttribute("aria-checked", String(publiques));
  texteBascule.textContent = publiques ? "visibles par tout le monde" : "éteint : seule l'équipe les voit";
  table.hidden = boutonVider.hidden = balises.length === 0;
  vider(corps);
  for (const b of balises) {
    corps.append(enEdition === b.id ? ligneEdition(b) : el("tr", {},
      el("td", { texte: b.nom }),
      el("td", { texte: montrer(b.lat, b.lon) }),
      el("td", {}, el("span", { classe: "pastille-balise balise-" + b.couleur }), " " + b.couleur),
      el("td", { classe: "actions" },
        bouton("Voir", () => carte.cadrer([[b.lon, b.lat]])),
        bouton("Modifier", () => { enEdition = b.id; dessiner(); }),
        bouton("Supprimer", () => supprimer(b)))));
  }
  carte.balises(balises);
  if (!cadrees && balises.length) { carte.cadrer(balises.map((b) => [b.lon, b.lat])); cadrees = true; }
}

function ligneEdition(b) {
  const nom = el("input", { type: "text", value: b.nom, maxlength: "40", required: true, "aria-label": "Nom" });
  const position = el("input", { type: "text", value: ecrire(b.lat, b.lon), required: true, "aria-label": "Position" });
  const teinte = choixCouleur(b.couleur);
  const fermer = () => { enEdition = null; dessiner(); };
  const enregistrer = async () => {
    const p = lireLigne(position.value);
    if (p.erreur) { dire(etat, "Position : " + p.erreur, true); return; }
    const voulu = enEdition;
    enEdition = null;
    const envoi = { id: b.id, nom: nom.value.trim(), lat: p.lat, lon: p.lon, couleur: teinte.value };
    if (!await demander("/api/balises/modifier", envoi, `« ${envoi.nom} » est à jour.`)) enEdition = voulu;
  };
  for (const c of [nom, position]) {
    c.addEventListener("keydown", (e) => { if (e.key === "Enter") enregistrer(); else if (e.key === "Escape") fermer(); });
  }
  return el("tr", { classe: "ligne-edition" }, el("td", {}, nom), el("td", {}, position), el("td", {}, teinte),
    el("td", { classe: "actions" }, bouton("Annuler", fermer), bouton("Enregistrer", enregistrer, "principal")));
}

export function demarrerBalises() {
  if (!racine) creer();
  arreterBalises();
  demander("/api/balises", undefined, "");
}

export function arreterBalises() {
  vie.arreter();
}
