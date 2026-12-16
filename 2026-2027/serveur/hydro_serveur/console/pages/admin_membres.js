/*
 * Section Membres : liste, invitation (code montre une seule fois), retrait.
 * Le code d'invitation n'est ni garde en memoire ni stocke : il vit dans le texte du
 * dialogue, qui est vide et retire a sa fermeture.
 */
import { api } from "./api.js";
import { el, vider, date, dire, messageErreur, erreurSession, confirmer, cycle } from "./admin_outils.js";

const vie = cycle();
let racine = null;

/* l'API repond avec des codes courts : on les traduit */
const ERREURS = {
  "nom": "Nom invalide (1 à 40 signes imprimables).",
  "nom deja pris": "Ce nom est déjà celui d'un membre (actif ou retiré).",
  "soi": "Vous ne pouvez pas vous retirer vous-même.",
  "membre": "Membre inconnu.",
  "requete": "Requête invalide.",
};
const texteErreur = (e) => ERREURS[e.message] || messageErreur(e);

function creer() {
  racine = document.getElementById("contenu-membres");
  const nom = el("input", { type: "text", id: "nom-invitation", maxlength: "40", required: true, autocomplete: "off",
    placeholder: "Prénom ou nom du nouveau membre" });
  const formulaire = el("form", { id: "formulaire-invitation", classe: "ligne" },
    el("label", { classe: "grand" }, "Inviter un membre", nom),
    el("button", { type: "submit", classe: "principal", texte: "Créer l'invitation" }));
  formulaire.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    await inviter(nom.value.trim(), nom);
  });
  racine.append(
    el("div", { classe: "panneau" }, formulaire,
      el("p", { classe: "doux", texte: "Le code est valable 24 h, ne s'utilise qu'une fois et n'est montré qu'une seule fois." })),
    el("p", { id: "etat-membres", classe: "etat-commande", role: "status" }),
    el("div", { classe: "liste-admin" },
      el("table", { id: "table-membres", hidden: true },
        el("thead", {}, el("tr", {}, ...["Nom", "Passkeys", "Dernière connexion", "Arrivé le", "État", ""].map((t) => el("th", { texte: t })))),
        el("tbody", { id: "corps-membres" }))));
}

const etat = () => document.getElementById("etat-membres");

async function charger() {
  const g = vie.generation;
  try {
    const r = await api("/api/membres", { signal: vie.signal });
    if (!vie.actuel(g)) return;
    const corps = document.getElementById("corps-membres");
    vider(corps);
    document.getElementById("table-membres").hidden = false;
    for (const m of r.membres || []) {
      corps.append(el("tr", {},
        el("td", { texte: m.nom }),
        el("td", { classe: "nombre", texte: String(m.passkeys) }),
        el("td", { texte: m.derniere_connexion_ms ? date(m.derniere_connexion_ms) : "jamais" }),
        el("td", { texte: date(m.cree_ms) }),
        el("td", { classe: m.actif ? "publiee" : "doux", texte: m.actif ? "actif" : "retiré" }),
        el("td", { classe: "actions" }, m.actif
          ? el("button", { type: "button", texte: "Retirer", surClic: () => retirer(m) })
          : null)));
    }
  } catch (e) {
    if (e.name === "AbortError" || !vie.actuel(g) || erreurSession(e)) return;
    dire(etat(), "Liste des membres indisponible : " + messageErreur(e), true);
  }
}

async function retirer(m) {
  const ok = await confirmer({
    titre: "Retirer ce membre ?",
    corps: `${m.nom} ne pourra plus se connecter : ses sessions sont fermées tout de suite et `
      + "ses invitations en attente annulées. Seule une commande sur la Pi permet de le reprendre.",
    bouton: "Retirer",
    danger: true,
  });
  if (!ok) return;
  const g = vie.generation;
  try {
    await api("/api/membres/retirer", { corps: { id: m.id }, signal: vie.signal });
    if (!vie.actuel(g)) return;
    dire(etat(), `${m.nom} est retiré.`);
    await charger();
  } catch (e) {
    if (e.name === "AbortError" || !vie.actuel(g) || erreurSession(e)) return;
    dire(etat(), "Échec : " + texteErreur(e), true);
  }
}

async function inviter(nom, champ) {
  if (!nom) return;
  const g = vie.generation;
  try {
    // pas de signal de section : une fois la demande partie, le serveur cree l'invitation
    // et le code doit etre montre meme si l'on a quitte la section entre-temps
    const r = await api("/api/membres/invitation", { corps: { nom } });
    champ.value = "";
    if (vie.actuel(g)) {
      dire(etat(), `Invitation créée pour ${nom}.` + (r.remplace ? " Elle remplace celle en attente : l'ancien code ne vaut plus rien." : ""));
    }
    montrerCode(nom, r.code);
  } catch (e) {
    if (!vie.actuel(g) || erreurSession(e)) return;
    dire(etat(), "Échec : " + texteErreur(e), true);
  }
}

/* Dialogue du code : affiche, permet de copier, et efface tout a la fermeture. */
function montrerCode(nom, code) {
  const zone = el("code", { classe: "code-invitation", texte: code });
  const retour = el("span", { classe: "etat-commande", role: "status" });
  const copier = el("button", { type: "button", texte: "Copier" });
  copier.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(zone.textContent);
      dire(retour, "Copié.");
    } catch {
      // presse-papiers refuse : on selectionne le code pour un Ctrl+C
      const plage = document.createRange();
      plage.selectNodeContents(zone);
      const sel = getSelection();
      sel.removeAllRanges();
      sel.addRange(plage);
      dire(retour, "Copie impossible ici : le code est sélectionné, faire Ctrl+C.", true);
    }
  });
  const dialogue = el("dialog", { classe: "confirmation" },
    el("form", { method: "dialog" },
      el("h2", { texte: "Invitation pour " + nom }),
      el("p", { texte: "Voici le code, à transmettre à cette personne. Il ne sera plus jamais affiché : "
        + "le noter ou le copier maintenant." }),
      el("p", {}, zone),
      el("div", { classe: "ligne" }, el("div", { classe: "ligne" }, copier, retour),
        el("button", { type: "submit", classe: "principal", texte: "J'ai noté le code, fermer" }))));
  dialogue.addEventListener("close", () => {
    zone.textContent = "";
    retour.textContent = "";
    getSelection().removeAllRanges();
    dialogue.remove();
  });
  document.body.append(dialogue);
  dialogue.showModal();
}

export function demarrerMembres() {
  if (!racine) creer();
  arreterMembres();
  dire(etat(), "");
  charger();
}

export function arreterMembres() {
  vie.arreter();
}
