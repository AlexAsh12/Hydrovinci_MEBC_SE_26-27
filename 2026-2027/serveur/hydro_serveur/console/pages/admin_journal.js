/*
 * Section Journal : actions des membres, de la plus recente a la plus ancienne, page par
 * page (curseur "avant" = id de la derniere ligne de la page).
 */
import { api } from "./api.js";
import { el, vider, dateSecondes, dire, messageErreur, erreurSession, cycle } from "./admin_outils.js";

const vie = cycle();
let racine = null;
let curseurs = [null];   // curseurs "avant" des pages deja vues ; le dernier est la page affichee
let tailleDePage = 50;
let derniere = false;

function creer() {
  racine = document.getElementById("contenu-journal");
  const taille = el("select", { id: "taille-journal", "aria-label": "Lignes par page" },
    ...[25, 50, 100, 200, 500].map((n) => el("option", { value: String(n), texte: n + " par page", selected: n === tailleDePage })));
  taille.addEventListener("change", () => { tailleDePage = Number(taille.value); charger([null]); });
  racine.append(
    el("div", { classe: "ligne" },
      el("div", { classe: "ligne" }, taille,
        el("button", { type: "button", texte: "Actualiser", surClic: () => charger([null]) })),
      el("div", { classe: "ligne" },
        el("button", { type: "button", id: "journal-recent", texte: "← Plus récent", surClic: () => charger(curseurs.slice(0, -1)) }),
        el("span", { id: "page-journal", classe: "doux" }),
        el("button", { type: "button", id: "journal-ancien", texte: "Plus ancien →", surClic: plusAncien }))),
    el("p", { id: "etat-journal", classe: "etat-commande", role: "status" }),
    el("div", { classe: "liste-admin" },
      el("table", { id: "table-journal", hidden: true },
        el("thead", {}, el("tr", {}, ...["Quand", "Membre", "Accès (Tailscale)", "Action", "Détail"].map((t) => el("th", { texte: t })))),
        el("tbody", { id: "corps-journal" }))));
}

let lignesPage = [];

function plusAncien() {
  if (!lignesPage.length) return;
  charger([...curseurs, lignesPage[lignesPage.length - 1].id]);
}

function boutons(actif) {
  document.getElementById("journal-recent").disabled = !actif || curseurs.length <= 1;
  document.getElementById("journal-ancien").disabled = !actif || derniere;
}

/* `cible` : la pile de curseurs a adopter ; elle ne remplace `curseurs` qu'apres la reponse
 * (un echec laisse la page affichee et son curseur) */
async function charger(cible = curseurs) {
  const g = vie.generation;
  const etat = document.getElementById("etat-journal");
  const avant = cible[cible.length - 1];
  boutons(false);
  const url = "/api/journal?n=" + tailleDePage + (avant === null ? "" : "&avant=" + avant);
  try {
    const lignes = await api(url, { signal: vie.signal });
    if (!vie.actuel(g)) return;
    curseurs = cible;
    lignesPage = lignes;
    derniere = lignes.length < tailleDePage;
    dire(etat, lignes.length ? "" : curseurs.length > 1 ? "Plus aucune action avant celle-ci." : "Le journal est vide.");
    const corps = document.getElementById("corps-journal");
    vider(corps);
    document.getElementById("table-journal").hidden = lignes.length === 0;
    for (const l of lignes) {
      corps.append(el("tr", {},
        el("td", { texte: dateSecondes(l.ts) }),
        el("td", { texte: l.membre || "—" }),
        el("td", { classe: "doux", texte: l.tailscale || "—" }),
        el("td", { texte: l.action }),
        el("td", { classe: "texte-long", texte: JSON.stringify(l.detail) })));
    }
    boutons(true);
    document.getElementById("page-journal").textContent = "page " + curseurs.length;
  } catch (e) {
    if (e.name === "AbortError" || !vie.actuel(g) || erreurSession(e)) return;
    boutons(true);
    dire(etat, "Journal indisponible : " + messageErreur(e), true);
  }
}

export function demarrerJournal() {
  if (!racine) creer();
  arreterJournal();
  charger([null]);
}

export function arreterJournal() {
  vie.arreter();
}
