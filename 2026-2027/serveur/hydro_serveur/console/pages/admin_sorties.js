/*
 * Section Sorties : publier / retirer, renommer, corriger le debut et la fin.
 * Tout passe par le collecteur (503 "injoignable" montre un message, la page reste).
 */
import { api } from "./api.js";
import { el, vider, date, duree, pourChamp, depuisChamp, confirmer, dire, messageErreur,
  erreurSession, cycle } from "./admin_outils.js";

const vie = cycle();
let racine = null;
let sorties = [];
let enEdition = null;   // id de la sortie dont le formulaire est ouvert

function creer() {
  racine = document.getElementById("contenu-sorties");
  racine.append(
    el("div", { classe: "ligne" },
      el("p", { classe: "doux", texte: "Une sortie publiée devient visible par tout le monde sur le site public." }),
      el("button", { type: "button", id: "recharger-admin-sorties", texte: "Actualiser", surClic: () => charger() })),
    el("p", { id: "etat-admin-sorties", classe: "etat-commande", role: "status" }),
    el("div", { classe: "liste-admin" },
      el("table", { id: "table-admin-sorties", hidden: true },
        el("thead", {}, el("tr", {}, ...["Début", "Nom", "Durée", "Distance", "Vitesse max", "Public", "Actions"]
          .map((t) => el("th", { texte: t })))),
        el("tbody", { id: "corps-admin-sorties" }))));
}

const etat = () => document.getElementById("etat-admin-sorties");

async function charger(message = "") {
  const g = vie.generation;
  try {
    const r = await api("/api/sorties", { signal: vie.signal });
    if (!vie.actuel(g)) return;
    sorties = (r.sorties || []).slice().sort((a, b) => b.debut_ms - a.debut_ms);
    dire(etat(), message || (sorties.length ? "" : "Aucune sortie pour le moment (une sortie apparaît environ 3 minutes après le départ)."));
    dessiner();
  } catch (e) {
    if (e.name === "AbortError" || !vie.actuel(g) || erreurSession(e)) return;
    dire(etat(), "Liste des sorties indisponible : " + messageErreur(e), true);
  }
}

function bouton(texte, surClic, classe) {
  return el("button", { type: "button", texte, classe, surClic });
}

function dessiner() {
  const corps = document.getElementById("corps-admin-sorties");
  vider(corps);
  document.getElementById("table-admin-sorties").hidden = sorties.length === 0;
  for (const s of sorties) {
    const publiee = !!s.publiee;
    corps.append(el("tr", { classe: enEdition === s.id ? "choisie" : null },
      el("td", { texte: date(s.debut_ms) }),
      el("td", { texte: s.nom }),
      el("td", { classe: "nombre", texte: duree(s.fin_ms - s.debut_ms) }),
      el("td", { classe: "nombre", texte: Number.isFinite(s.distance_m) ? (s.distance_m / 1000).toFixed(2) + " km" : "—" }),
      el("td", { classe: "nombre", texte: Number.isFinite(s.vmax_ms) ? (s.vmax_ms / 0.514444).toFixed(1) + " nd" : "—" }),
      el("td", { classe: publiee ? "publiee" : "doux", texte: publiee ? "publiée" : "non" }),
      el("td", { classe: "actions" },
        bouton(publiee ? "Retirer du public" : "Publier", () => (publiee ? retirer(s) : publier(s))),
        bouton("Modifier", () => ouvrirEdition(s)))));
    if (enEdition === s.id) corps.append(ligneEdition(s));
  }
}

async function envoyer(chemin, corps) {
  const g = vie.generation;
  dire(etat(), "Envoi…");
  try {
    await api(chemin, { corps, signal: vie.signal });
    return vie.actuel(g);
  } catch (e) {
    if (e.name === "AbortError" || !vie.actuel(g) || erreurSession(e)) return false;
    dire(etat(), "Échec : " + messageErreur(e), true);
    return false;
  }
}

async function publier(s) {
  const ok = await confirmer({
    titre: "Publier la sortie ?",
    corps: `« ${s.nom} » (${date(s.debut_ms)}) deviendra visible par tout le monde sur le site public, `
      + "avec sa trace complète.",
    bouton: "Publier",
    danger: true,
  });
  if (!ok) return;
  if (await envoyer("/api/sorties/publier", { id: s.id, publiee: true })) await charger(`« ${s.nom} » est publiée.`);
}

async function retirer(s) {
  if (await envoyer("/api/sorties/publier", { id: s.id, publiee: false })) await charger(`« ${s.nom} » n'est plus publique.`);
}

function ouvrirEdition(s) {
  enEdition = enEdition === s.id ? null : s.id;
  dessiner();
}

function ligneEdition(s) {
  const nom = el("input", { type: "text", value: s.nom, maxlength: "100", "aria-label": "Nom de la sortie" });
  const departOrigine = pourChamp(s.debut_ms);
  const finOrigine = pourChamp(s.fin_ms);
  const debut = el("input", { type: "datetime-local", step: "1", value: departOrigine, "aria-label": "Début" });
  const fin = el("input", { type: "datetime-local", step: "1", value: finOrigine, "aria-label": "Fin" });
  const message = el("span", { classe: "etat-commande erreur", role: "status" });
  const formulaire = el("form", { classe: "edition" },
    el("label", {}, "Nom", nom),
    el("label", {}, "Début (heure locale)", debut),
    el("label", {}, "Fin (heure locale)", fin),
    el("div", { classe: "ligne" },
      message,
      el("div", { classe: "ligne" },
        bouton("Annuler", () => { enEdition = null; dessiner(); }),
        el("button", { type: "submit", classe: "principal", texte: "Enregistrer" }))));
  formulaire.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const corps = { id: s.id };
    const nomNet = nom.value.trim();
    if (!nomNet) { dire(message, "Le nom ne peut pas être vide.", true); return; }
    if (nomNet !== s.nom) corps.nom = nomNet;
    // une borne n'est envoyee que si la personne l'a changee (le champ n'a pas les millisecondes)
    const bornes = [];
    // valeurs comparees une fois lues : le navigateur ecrit "10:00" pour "10:00:00"
    if (depuisChamp(debut.value) !== depuisChamp(departOrigine)) {
      const ms = depuisChamp(debut.value);
      if (ms === null) { dire(message, "Début invalide.", true); return; }
      corps.debut_ms = ms;
      bornes.push("début");
    }
    if (depuisChamp(fin.value) !== depuisChamp(finOrigine)) {
      const ms = depuisChamp(fin.value);
      if (ms === null) { dire(message, "Fin invalide.", true); return; }
      corps.fin_ms = ms;
      bornes.push("fin");
    }
    if (Object.keys(corps).length === 1) { dire(message, "Rien n'a changé."); return; }
    if ((corps.debut_ms ?? s.debut_ms) >= (corps.fin_ms ?? s.fin_ms)) {
      dire(message, "La fin doit être après le début.", true);
      return;
    }
    if (bornes.length) {
      const ok = await confirmer({
        titre: "Corriger la sortie ?",
        corps: `Le ${bornes.join(" et la ")} de « ${s.nom} » ${bornes.length > 1 ? "vont" : "va"} changer. `
          + "La distance et la vitesse maximale seront recalculées, et la sortie ne sera plus redécoupée "
          + "automatiquement." + (s.publiee ? " Elle est publique : le site public sera mis à jour." : ""),
        bouton: "Corriger",
        danger: true,
      });
      if (!ok) return;
    }
    if (await envoyer("/api/sorties/modifier", corps)) {
      enEdition = null;
      await charger(`« ${nomNet} » est à jour.`);
    } else {
      dire(message, "Échec : voir le message en haut de la page.", true);
    }
  });
  return el("tr", { classe: "ligne-edition" }, el("td", { colspan: "7" }, formulaire));
}

export function demarrerSorties() {
  if (!racine) creer();
  arreterSorties();
  charger();
}

export function arreterSorties() {
  vie.arreter();
}
