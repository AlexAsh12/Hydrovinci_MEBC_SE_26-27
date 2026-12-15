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
  taille.addEventListener("change", () => { tailleDePage = Number(taille.value); curseurs = [null]; charger(); });
  racine.append(
    el("div", { classe: "ligne" },
      el("div", { classe: "ligne" }, taille,
        el("button", { type: "button", texte: "Actualiser", surClic: () => { curseurs = [null]; charger(); } })),
      el("div", { classe: "ligne" },
        el("button", { type: "button", id: "journal-recent", texte: "← Plus récent", surClic: () => { curseurs.pop(); charger(); } }),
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
  curseurs.push(lignesPage[lignesPage.length - 1].id);
  charger();
}

async function charger() {
  const g = vie.generation;
  const etat = document.getElementById("etat-journal");
  const avant = curseurs[curseurs.length - 1];
  const url = "/api/journal?n=" + tailleDePage + (avant === null ? "" : "&avant=" + avant);
  try {
    const lignes = await api(url, { signal: vie.signal });
    if (!vie.actuel(g)) return;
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
    document.getElementById("journal-recent").disabled = curseurs.length <= 1;
    document.getElementById("journal-ancien").disabled = derniere;
    document.getElementById("page-journal").textContent = "page " + curseurs.length;
  } catch (e) {
    if (e.name === "AbortError" || !vie.actuel(g) || erreurSession(e)) return;
    dire(etat, "Journal indisponible : " + messageErreur(e), true);
  }
}

export function demarrerJournal() {
  if (!racine) creer();
  arreterJournal();
  curseurs = [null];
  charger();
}

export function arreterJournal() {
  vie.arreter();
}
