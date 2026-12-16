/*
 * Section Sante : place libre (alerte sous le seuil), tailles des bases, temperature de la
 * Pi, etat des services. Se rafraichit toutes les 30 s, seulement tant que la page est visible.
 */
import { api } from "./api.js";
import { el, vider, mo, dire, messageErreur, erreurSession, cycle } from "./admin_outils.js";

const PERIODE_MS = 30000;
const TEMP_CHAUDE = 70;     // degres : la Pi ralentit vers 80
const TEMP_CRITIQUE = 80;

const vie = cycle();
let racine = null;
let surVisibilite = null;

function creer() {
  racine = document.getElementById("contenu-sante");
  racine.append(
    el("div", { classe: "ligne" },
      el("span", { id: "maj-sante", classe: "etat-commande", role: "status" }),
      el("button", { type: "button", texte: "Actualiser", surClic: () => charger() })),
    el("div", { id: "alerte-place", classe: "alerte critique", role: "alert", hidden: true }),
    el("div", { id: "cartes-sante", classe: "cartes" }));
}

function carte(titre, ...contenu) {
  return el("div", { classe: "panneau carte-sante" }, el("h2", { texte: titre }), ...contenu);
}
function ligne(nom, valeur, classe) {
  return el("div", { classe: "ligne-sante" }, el("span", { classe: "doux", texte: nom }), el("strong", { classe: classe, texte: valeur }));
}

function dessiner(s) {
  const alerte = document.getElementById("alerte-place");
  alerte.hidden = !s.alerte_place;
  if (s.alerte_place) {
    alerte.textContent = "Place libre sous le seuil d'alerte : les envois de fichiers seront refusés et "
      + "le collecteur risque de ne plus pouvoir écrire. Libérer de la place sur la Pi.";
  }
  const cartes = document.getElementById("cartes-sante");
  vider(cartes);

  // place libre
  const libre = s.place_libre_mo, total = s.place_totale_mo;
  const pctUtilise = Number.isFinite(libre) && Number.isFinite(total) && total > 0 ? Math.round((1 - libre / total) * 100) : null;
  cartes.append(carte("Place libre",
    el("div", { classe: "grand-nombre" + (s.alerte_place ? " mauvais" : ""), texte: mo(libre) }),
    ligne("Disque total", mo(total)),
    pctUtilise === null ? null : el("div", { classe: "barre", role: "img", "aria-label": pctUtilise + " % utilisé" },
      el("span", { classe: s.alerte_place ? "critique" : pctUtilise > 80 ? "bas" : null, style: "width:" + pctUtilise + "%" })),
    pctUtilise === null ? null : el("small", { classe: "doux", texte: pctUtilise + " % utilisé" })));

  // bases
  // null : fichier illisible pour la console (droits), different d'un fichier absent (0)
  const t = s.tailles_mo || {};
  const taille = (nom, v) => v === null ? ligne(nom, "illisible", "doux") : ligne(nom, mo(v));
  cartes.append(carte("Tailles",
    taille("Base complète", t.complet),
    taille("Base publique", t.public),
    taille("Base de la console", t.console),
    taille("Boîtes noires archivées", t.boite_noire)));

  // temperature
  const c = s.temperature_c;
  const classeTemp = c === null || c === undefined ? "doux" : c >= TEMP_CRITIQUE ? "mauvais" : c >= TEMP_CHAUDE ? "attention" : "";
  cartes.append(carte("Température de la Pi",
    el("div", { classe: "grand-nombre " + classeTemp, texte: Number.isFinite(c) ? c.toFixed(1) + " °C" : "—" }),
    el("small", { classe: "doux", texte: Number.isFinite(c) ? "" : "illisible (hors Pi ?)" })));

  // services
  const services = Object.entries(s.services || {});
  cartes.append(carte("Services", ...services.map(([nom, etat]) => {
    const texte = etat === null ? "inconnu" : etat === "active" ? "actif" : etat;
    return ligne(nom, texte, etat === "active" ? "ok" : etat === null ? "doux" : "mauvais");
  })));
}

async function charger() {
  const g = vie.generation;
  const maj = document.getElementById("maj-sante");
  try {
    const s = await api("/api/sante", { signal: vie.signal });
    if (!vie.actuel(g)) return;
    dessiner(s);
    dire(maj, "Mesuré à " + new Date().toLocaleTimeString("fr-FR") + " · se rafraîchit toutes les 30 s");
  } catch (e) {
    if (e.name === "AbortError" || !vie.actuel(g) || erreurSession(e)) return;
    dire(maj, "Mesures indisponibles : " + messageErreur(e), true);
  }
}

export function demarrerSante() {
  if (!racine) creer();
  arreterSante();
  charger();
  vie.minuterie(() => { if (!document.hidden) charger(); }, PERIODE_MS);
  // retour sur l'onglet du navigateur : les mesures sont remises a jour tout de suite
  surVisibilite = () => { if (!document.hidden) charger(); };
  document.addEventListener("visibilitychange", surVisibilite);
}

export function arreterSante() {
  vie.arreter();
  if (surVisibilite) document.removeEventListener("visibilitychange", surVisibilite);
  surVisibilite = null;
}
