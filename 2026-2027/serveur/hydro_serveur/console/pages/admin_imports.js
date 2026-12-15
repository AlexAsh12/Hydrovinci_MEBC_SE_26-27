/*
 * Section Imports : envoi de fichiers de la boite noire (un par un, avec progression),
 * liste des archives, datation d'un fichier "a dater".
 */
import { api, televerser } from "./api.js";
import { el, vider, date, dateSecondes, octets, pourChamp, depuisChamp, dire, messageErreur,
  erreurSession, cycle } from "./admin_outils.js";

/* meme regle que le serveur (evenements.NOM_VALIDE) : on ne propose pas un envoi refuse */
const NOM_VALIDE = /^boite_(\d{6})_[0-9-]+\.jsonl(\.gz)?$/;
const LIMITE = 500 * 1024 * 1024;

const STATUTS = {
  importe: "importé",
  deja_la: "déjà présent",
  remplace: "remplacé (version plus complète)",
  a_dater: "importé, à dater",
  refuse: "refusé",
};

const vie = cycle();
let racine = null;
let envoiEnCours = false;
let envoi = null;             // AbortController de l'envoi en cours (independant de la section)
let sectionOuverte = false;
let ligneEnDatation = null;   // id du fichier dont le formulaire de datation est ouvert
let fichiers = [];
let lignesActives = [];       // lignes du dernier envoi, { barre, etat, fini }

function creer() {
  racine = document.getElementById("contenu-imports");
  const champ = el("input", { type: "file", id: "champ-fichiers", multiple: true, accept: ".jsonl,.gz" });
  racine.append(
    el("div", { classe: "panneau" },
      el("h2", { texte: "Envoyer des fichiers de la boîte noire" }),
      el("p", { classe: "doux", texte: "Fichiers boite_NNNNNN_….jsonl ou .jsonl.gz, 500 Mo au plus chacun, envoyés l'un après l'autre. "
        + "Un envoi continue si l'on change de section ; fermer ou recharger la page l'interrompt." }),
      el("form", { id: "formulaire-import", classe: "ligne" },
        champ,
        el("button", { type: "submit", classe: "principal", id: "bouton-envoyer-import", texte: "Envoyer" })),
      el("ul", { id: "liste-envois", classe: "envois" })),
    el("div", { classe: "panneau" },
      el("div", { classe: "ligne" },
        el("h2", { texte: "Archives" }),
        el("button", { type: "button", texte: "Actualiser", surClic: () => chargerFichiers() })),
      el("p", { id: "etat-fichiers", classe: "etat-commande", role: "status" }),
      el("div", { classe: "liste-admin" },
        el("table", { id: "table-fichiers", hidden: true },
          el("thead", {}, el("tr", {}, ...["N°", "Nom", "Début", "Fin", "Date", "Actions"].map((t) => el("th", { texte: t })))),
          el("tbody", { id: "corps-fichiers" })))));
  window.addEventListener("jeton-oublie", jetonPerdu);
  document.getElementById("formulaire-import").addEventListener("submit", (ev) => {
    ev.preventDefault();
    const choisis = [...champ.files];
    if (!choisis.length) return;
    champ.value = "";
    envoyerTous(choisis);
  });
}

/* --- envoi ------------------------------------------------------------------------------ */

function ligneEnvoi(fichier) {
  const barre = el("progress", { max: "100", value: "0", hidden: true });
  const etat = el("span", { classe: "etat-commande", role: "status", texte: "en attente" });
  const li = el("li", {}, el("strong", { texte: fichier.name }), " ", el("small", { classe: "doux", texte: octets(fichier.size) }), " ", barre, " ", etat);
  document.getElementById("liste-envois").append(li);
  return { barre, etat, fini: false };
}

async function envoyerTous(choisis) {
  if (envoiEnCours) return;
  envoiEnCours = true;
  envoi = new AbortController();
  window.addEventListener("beforeunload", avertir);
  document.getElementById("bouton-envoyer-import").disabled = true;
  vider(document.getElementById("liste-envois"));
  const lignes = lignesActives = choisis.map(ligneEnvoi);
  try {
    for (let i = 0; i < choisis.length; i++) {
      if (envoi.signal.aborted) break;
      await envoyerUn(choisis[i], lignes[i], envoi.signal);
      lignes[i].fini = true;
    }
  } finally {
    // un envoi coupe (jeton perdu, erreur) laisse les lignes restantes marquees "interrompu"
    for (const l of lignes) {
      if (l.fini) continue;
      l.barre.hidden = true;
      dire(l.etat, "interrompu : à renvoyer", true);
      l.fini = true;
    }
    envoiEnCours = false;
    envoi = null;
    window.removeEventListener("beforeunload", avertir);
    document.getElementById("bouton-envoyer-import").disabled = false;
  }
  if (sectionOuverte) chargerFichiers();
}

/* fermer ou recharger la page coupe l'envoi : on previent */
function avertir(ev) {
  ev.preventDefault();
  ev.returnValue = "";
}

/* jeton perdu (deconnexion, 401) : plus rien ne peut etre envoye */
function jetonPerdu() {
  if (envoi) envoi.abort();
}

async function envoyerUn(fichier, { barre, etat }, signal) {
  if (!NOM_VALIDE.test(fichier.name)) {
    dire(etat, "refusé : nom invalide (boite_NNNNNN_….jsonl ou .jsonl.gz attendu)", true);
    return;
  }
  if (fichier.size > LIMITE) { dire(etat, "refusé : plus de 500 Mo", true); return; }
  if (fichier.size === 0) { dire(etat, "refusé : fichier vide", true); return; }
  barre.hidden = false;
  dire(etat, "envoi… 0 %");
  try {
    const r = await televerser("/api/imports/" + encodeURIComponent(fichier.name), fichier, {
      signal,
      surProgres: (envoye, total) => {
        const pct = total ? Math.min(100, Math.floor((envoye / total) * 100)) : 0;
        barre.value = pct;
        dire(etat, envoye >= total ? "import en cours côté serveur…" : `envoi… ${pct} %`);
      },
    });
    barre.hidden = true;
    resultatEnvoi(fichier, etat, r);
  } catch (e) {
    barre.hidden = true;
    dire(etat, e.name === "AbortError" ? "interrompu (session perdue) : à renvoyer" : "échec : " + messageErreur(e), true);
  }
}

function resultatEnvoi(fichier, etat, { statut, donnees }) {
  if (statut === 200) {
    const liste = (donnees && donnees.resultats) || [];
    const moi = liste.find((x) => x.nom === fichier.name);
    if (!moi) { dire(etat, "envoyé (le collecteur n'a pas encore traité ce fichier)"); return; }
    const texte = STATUTS[moi.statut] || moi.statut;
    dire(etat, moi.statut === "refuse" ? "refusé : " + (moi.erreur || "fichier illisible") : texte, moi.statut === "refuse");
    return;
  }
  if (statut === 202) {
    dire(etat, "envoyé, en attente : le collecteur est injoignable, il l'importera à son retour");
    return;
  }
  dire(etat, "refusé : " + ((donnees && donnees.erreur) || "erreur " + statut), true);
}

/* --- archives --------------------------------------------------------------------------- */

async function chargerFichiers(message = "") {
  const g = vie.generation;
  const etat = document.getElementById("etat-fichiers");
  try {
    const r = await api("/api/fichiers", { signal: vie.signal });
    if (!vie.actuel(g)) return;
    fichiers = (r.fichiers || []).slice().sort((a, b) => b.numero - a.numero);
    dire(etat, message || (fichiers.length ? "" : "Aucun fichier importé."));
    dessinerFichiers();
  } catch (e) {
    if (e.name === "AbortError" || !vie.actuel(g) || erreurSession(e)) return;
    dire(etat, "Liste des archives indisponible : " + messageErreur(e), true);
  }
}

function dessinerFichiers() {
  const corps = document.getElementById("corps-fichiers");
  vider(corps);
  document.getElementById("table-fichiers").hidden = fichiers.length === 0;
  for (const f of fichiers) {
    const origine = f.a_dater ? "à dater" : f.origine === "main" ? "datée à la main" : "horloge du bateau";
    corps.append(el("tr", { classe: ligneEnDatation === f.id ? "choisie" : null },
      el("td", { classe: "nombre", texte: String(f.numero) }),
      el("td", { texte: f.nom }),
      el("td", { texte: f.a_dater ? "—" : dateSecondes(f.ts_debut) }),
      el("td", { texte: f.a_dater ? "—" : dateSecondes(f.ts_fin) }),
      el("td", { classe: f.a_dater ? "alerte-texte" : "doux", texte: origine }),
      el("td", { classe: "actions" },
        f.a_dater || f.origine === "main"
          ? el("button", { type: "button", texte: f.a_dater ? "Dater" : "Redater", surClic: () => { ligneEnDatation = ligneEnDatation === f.id ? null : f.id; dessinerFichiers(); } })
          : null)));
    if (ligneEnDatation === f.id) corps.append(ligneDatation(f));
  }
}

function ligneDatation(f) {
  const debut = el("input", { type: "datetime-local", step: "1", required: true, "aria-label": "Heure du début du fichier",
    value: f.ts_debut ? pourChamp(f.ts_debut) : pourChamp(Date.now()) });
  const message = el("span", { classe: "etat-commande erreur", role: "status" });
  const formulaire = el("form", { classe: "edition" },
    el("p", { classe: "doux", texte: "Ce fichier n'a pas d'heure fiable. Indiquer l'heure (locale) de sa première mesure : "
      + "toutes les mesures en seront déduites." }),
    el("label", {}, "Heure du début du fichier", debut),
    el("div", { classe: "ligne" }, message,
      el("div", { classe: "ligne" },
        el("button", { type: "button", texte: "Annuler", surClic: () => { ligneEnDatation = null; dessinerFichiers(); } }),
        el("button", { type: "submit", classe: "principal", texte: "Dater le fichier" }))));
  formulaire.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const ms = depuisChamp(debut.value);
    if (ms === null) { dire(message, "Heure invalide.", true); return; }
    const g = vie.generation;
    dire(message, "Envoi…");
    try {
      await api("/api/fichiers/dater", { corps: { fichier: f.id, debut_ms: ms }, signal: vie.signal });
      if (!vie.actuel(g)) return;
      ligneEnDatation = null;
      await chargerFichiers(`« ${f.nom} » est datée : début ${date(ms)}.`);
    } catch (e) {
      if (e.name === "AbortError" || !vie.actuel(g) || erreurSession(e)) return;
      dire(message, "Échec : " + messageErreur(e), true);
    }
  });
  return el("tr", { classe: "ligne-edition" }, el("td", { colspan: "6" }, formulaire));
}

export function demarrerImports() {
  if (!racine) creer();
  arreterImports();
  sectionOuverte = true;
  chargerFichiers();   // un envoi en cours reste affiche, avec sa progression
}

/* Quitter la section coupe la lecture des archives, pas les envois. */
export function arreterImports() {
  sectionOuverte = false;
  vie.arreter();
}
