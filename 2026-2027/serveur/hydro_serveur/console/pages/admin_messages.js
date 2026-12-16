/*
 * Section Messages : envoi d'un message au pilote, et historique (qui, quand, ce que le
 * bateau a repondu).
 */
import { api } from "./api.js";
import { el, vider, dateSecondes, dire, messageErreur, erreurSession, cycle } from "./admin_outils.js";
import { creerMessagePilote } from "./message_pilote.js";

const vie = cycle();
let racine = null;
let envoi = null;

function creer() {
  racine = document.getElementById("contenu-messages");
  const panneau = el("div", { classe: "panneau pilote" });
  envoi = creerMessagePilote(panneau, charger);
  racine.append(
    panneau,
    el("div", { classe: "ligne" },
      el("p", { classe: "doux", texte: "Les 100 derniers messages envoyés." }),
      el("button", { type: "button", texte: "Actualiser", surClic: () => charger() })),
    el("p", { id: "etat-historique-messages", classe: "etat-commande", role: "status" }),
    el("div", { classe: "liste-admin" },
      el("table", { id: "table-messages", hidden: true },
        el("thead", {}, el("tr", {}, ...["Quand", "Qui", "Message", "Bateau"].map((t) => el("th", { texte: t })))),
        el("tbody", { id: "corps-messages" }))));
}

/* statut stocke : code HTTP du bateau ("200") ou "injoignable" ; erreur : texte du serveur */
function statutBateau(m) {
  if (m.statut === "200") return { texte: "Affiché au pilote", classe: "ok" };
  if (m.statut === "injoignable") return { texte: "Bateau injoignable : non reçu", classe: "mauvais" };
  return { texte: "Refusé par le bateau (" + m.statut + ")", classe: "mauvais" };
}

async function charger() {
  const g = vie.generation;
  const etat = document.getElementById("etat-historique-messages");
  try {
    const lignes = await api("/api/messages", { signal: vie.signal });
    if (!vie.actuel(g)) return;
    dire(etat, lignes.length ? "" : "Aucun message envoyé.");
    const corps = document.getElementById("corps-messages");
    vider(corps);
    document.getElementById("table-messages").hidden = lignes.length === 0;
    for (const m of lignes) {
      const s = statutBateau(m);
      corps.append(el("tr", {},
        el("td", { texte: dateSecondes(m.ts) }),
        el("td", { texte: m.membre }),
        el("td", { classe: "texte-long", texte: m.texte }),
        el("td", { classe: s.classe, texte: s.texte, title: m.erreur || null })));
    }
  } catch (e) {
    if (e.name === "AbortError" || !vie.actuel(g) || erreurSession(e)) return;
    dire(etat, "Historique indisponible : " + messageErreur(e), true);
  }
}

export function demarrerMessages() {
  if (!racine) creer();
  arreterMessages();
  envoi.chargerPrets();
  charger();
}

export function arreterMessages() {
  vie.arreter();
}
