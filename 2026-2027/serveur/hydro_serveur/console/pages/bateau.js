/*
 * Onglet Bateau : liaison, ESP32, GPS et sa cadence, 4G et forfait restant, priorite
 * Internet, et quand le bateau etait en ligne et captait le GPS (enregistre par le serveur).
 */
import { api, heureServeur } from "./api.js";
import { cycle, date, dire, el, erreurSession, messageErreur, vider } from "./admin_outils.js";
import { CadenceGps, duree, etat4g, etatBateau, etatEsp, etatGps, etatInternet, etatLien, forceGps, NOMS_LIEN,
  texteCadence, texteSatellites } from "./etat_bateau.js";
import { SORTES_SERVEUR, suivreDirect } from "./flux_direct.js";

const PERIODE_HISTORIQUE_MS = 30000;
const CADENCES = [1, 2, 5, 10];
const PERIODES = [["24 heures", 24 * 3600000], ["7 jours", 7 * 86400000], ["30 jours", 30 * 86400000]];
const LIGNES_MAX = 60;
const GO = 1e9;
const ETATS_LIEN = { true: ["En ligne", "ok"], false: ["Hors ligne", "mauvais"], null: ["Serveur sol arrêté", "doux"] };
const ETATS_GPS = { position: ["Signal GPS bon", "ok"], satellites: ["Satellites captés, pas de position", "mauvais clair"],
  rien: ["Aucun satellite capté", "mauvais"], perdu: ["Pas de position", "mauvais"], null: ["Inconnu (bateau hors ligne)", "doux"] };

const vie = cycle();
const derniers = new Map();
const cadence = new CadenceGps();
let e = null;                    // elements de la page, crees une fois
let arreterFlux = null;
let dernierMs = null;
let periode = PERIODES[0][1];
let forfait = null;
let demandeHz = null;            // cadence demandee, en attente de la reponse du bateau

const maintenant = () => heureServeur();
const go = (n) => (n / GO).toFixed(2).replace(".", ",") + " Go";

function carte(titre, ...contenu) {
  return el("div", { classe: "panneau carte-sante" }, el("h2", { texte: titre }), ...contenu);
}
function ligne(nom) {
  const valeur = el("strong");
  return { noeud: el("div", { classe: "ligne-sante" }, el("span", { classe: "doux", texte: nom }), valeur), valeur };
}
function ecrire(noeud, { texte, classe = "" }) {
  if (noeud.textContent !== texte) noeud.textContent = texte;
  if (noeud.className !== classe) noeud.className = classe;
}
function grand(noeud, { texte, classe = "" }) { ecrire(noeud, { texte, classe: "grand-nombre moyen " + classe }); }

function choix(valeurs, libelle, surChoix, nom) {
  const boutons = valeurs.map((v) => el("button", { type: "button", texte: libelle(v), surClic: () => surChoix(v) }));
  return { noeud: el("div", { classe: "choix", role: "group", "aria-label": nom }, ...boutons),
    montrer: (v) => boutons.forEach((b, i) => b.classList.toggle("choisi", valeurs[i] === v)) };
}

async function commander(chemin, corps, etat, attente, reussite) {
  dire(etat, attente);
  try {
    const r = await api(chemin, { corps });
    dire(etat, reussite);
    return r || true;
  } catch (err) {
    if (!erreurSession(err)) dire(etat, "Échec : " + messageErreur(err), true);
    return null;
  }
}

function creer() {
  const champ = (attributs) => el("input", { type: "number", step: "any", min: "0", ...attributs });
  e = {
    liaison: el("div"), contact: ligne("Dernier contact"), wifi: ligne("Wi-Fi"), mobile: ligne("4G"),
    esp: el("div"), trames: ligne("Messages reçus"), crc: ligne("Erreurs de transmission"),
    gps: el("div"), reglage: ligne("Demandées par seconde"), satellites: ligne("Satellites captés"), force: ligne("Force du signal"), mesuree: ligne("Reçues par seconde"), etatGps: el("p", { classe: "etat-commande", role: "status" }),
    reste: el("div"), barre: el("span"), detail: el("small", { classe: "doux" }), module: ligne("Module"),
    total: champ({ max: "2000", required: true }), jour: champ({ step: "1", min: "1", max: "28", required: true }),
    releve: champ({ placeholder: "facultatif" }), etatForfait: el("p", { classe: "etat-commande", role: "status" }),
    internet: ligne("Passe par"), etatPriorite: el("p", { classe: "etat-commande", role: "status" }),
    historiques: [
      creerHistorique({ titre: "Bateau en ligne", chemin: "/api/presence", champ: "en_ligne", etats: ETATS_LIEN,
        bon: true, bilan: "En ligne", reseau: true }),
      creerHistorique({ titre: "Signal GPS", chemin: "/api/signal_gps", champ: "signal", etats: ETATS_GPS,
        bon: "position", bilan: "Signal bon" }),
    ],
  };
  e.conteneurBarre = el("div", { classe: "barre", hidden: true }, e.barre);
  e.choixGps = choix(CADENCES, (v) => String(v), reglerGps, "Positions GPS par seconde");
  e.choixPriorite = choix(["wifi", "4g"], (v) => NOMS_LIEN[v], reglerPriorite, "Priorité Internet");
  e.choixPeriode = choix(PERIODES.map((p) => p[1]), (v) => PERIODES.find((p) => p[1] === v)[0],
    (v) => { periode = v; chargerHistorique(); }, "Période de l'historique");

  const formulaire = el("form", { classe: "pile" },
    el("label", {}, "Forfait, en Go", e.total),
    el("label", {}, "Jour du mois où il repart (1 à 28)", e.jour),
    el("label", {}, "Reste affiché par l'opérateur, en Go", e.releve),
    el("button", { type: "submit", texte: "Enregistrer" }), e.etatForfait);
  formulaire.addEventListener("submit", enregistrerForfait);
  e.reglages = el("details", {}, el("summary", { texte: "Régler le forfait" }), formulaire);

  document.getElementById("contenu-bateau").append(
    el("div", { classe: "cartes" },
      carte("Liaison", e.liaison, e.contact.noeud, e.internet.noeud, e.wifi.noeud, e.mobile.noeud,
        el("span", { classe: "doux", texte: "Internet en priorité par" }), e.choixPriorite.noeud, e.etatPriorite),
      carte("ESP32", e.esp, e.trames.noeud, e.crc.noeud),
      carte("GPS", e.gps, e.satellites.noeud, e.force.noeud, e.mesuree.noeud, e.reglage.noeud, e.choixGps.noeud, e.etatGps),
      carte("Forfait 4G", e.reste, e.conteneurBarre, e.detail, e.module.noeud, e.reglages)),
    el("div", { classe: "panneau pile" },
      el("div", { classe: "ligne" }, el("h2", { texte: "Historique" }), e.choixPeriode.noeud),
      ...e.historiques.flatMap((h) => h.noeuds)));
}

/* --- dessin de l'etat en direct ----------------------------------------------------------- */

function dessiner() {
  const t = maintenant();
  const b = etatBateau(derniers, t);
  const r = derniers.get("reseau"), s = derniers.get("sim"), etat = derniers.get("etat");
  const absent = { texte: "—", classe: "doux" };
  grand(e.liaison, b);
  ecrire(e.contact.valeur, { texte: dernierMs === null ? "—" : "il y a " + duree(t - dernierMs) });
  ecrire(e.wifi.valeur, r ? etatLien(r.wifi) : absent);
  ecrire(e.mobile.valeur, r ? etatLien(r["4g"]) : absent);

  grand(e.esp, etatEsp(derniers, t, b.enLigne));
  ecrire(e.trames.valeur, etat ? { texte: etat.trames.toLocaleString("fr-FR") } : absent);
  ecrire(e.crc.valeur, etat ? { texte: String(etat.crc) } : absent);

  const hz = cadence.hz(t);
  const gps = etatGps(derniers, t, b.enLigne);
  grand(e.gps, gps);
  ecrire(e.satellites.valeur, gps.classe ? { texte: texteSatellites(gps.satellites) } : absent);
  ecrire(e.force.valeur, forceGps(derniers, t, b.enLigne) || absent);
  ecrire(e.mesuree.valeur, { texte: hz === null ? "—" : texteCadence(hz).replace(" par seconde", "") });
  const regle = s && s.gps_hz;
  if (regle === demandeHz) demandeHz = null;
  ecrire(e.reglage.valeur, regle ? { texte: String(regle) } : absent);
  e.choixGps.montrer(demandeHz ?? regle);

  ecrire(e.module.valeur, b.enLigne ? etat4g(s) : absent);
  const lien = b.enLigne ? etatInternet(r) : absent;
  ecrire(e.internet.valeur, { ...lien, texte: lien.texte.replace("Internet : ", "") });
  e.choixPriorite.montrer(r && r.priorite);
}

function surEvenement(ev) {
  if (typeof ev.t !== "string") return;
  derniers.set(ev.t === "bms" ? "bms" + ev.id : ev.t, ev);
  if (ev.t === "gps") cadence.ajouter(ev);
  if (!SORTES_SERVEUR.has(ev.t) && typeof ev.ts === "number") dernierMs = Math.max(dernierMs ?? 0, ev.ts);
  if (ev.t === "presence" || ev.t === "signal_gps") { dessiner(); chargerHistorique(); }
}

/* --- reglages ----------------------------------------------------------------------------- */

async function reglerGps(hz) {
  demandeHz = hz;
  dessiner();
  const ok = await commander("/api/gps", { hz }, e.etatGps, "Envoi au bateau…",
    "Demandé. Passer de 1 à plus coupe le GPS quelques secondes.");
  if (!ok) { demandeHz = null; dessiner(); }
}

async function reglerPriorite(priorite) {
  await commander("/api/reseau", { priorite }, e.etatPriorite, "Changement de priorité…",
    "Priorité " + NOMS_LIEN[priorite] + " demandée au bateau.");
}

async function enregistrerForfait(ev) {
  ev.preventDefault();
  const corps = { total_go: e.total.valueAsNumber, jour: e.jour.valueAsNumber };
  if (e.releve.value !== "") corps.reste_go = e.releve.valueAsNumber;
  const r = await commander("/api/forfait", corps, e.etatForfait, "Enregistrement…", "Enregistré.");
  if (!r) return;
  e.releve.value = "";
  forfait = r.forfait;
  e.reglages.open = false;
  dessinerForfait();
}

function dessinerForfait() {
  const f = forfait;
  e.conteneurBarre.hidden = !f || f.reste_octets === null;
  if (!f) {
    grand(e.reste, { texte: "à régler", classe: "doux" });
    e.detail.textContent = "Donner la taille du forfait et son jour de renouvellement.";
    e.reglages.open = true;
    return;
  }
  if (document.activeElement !== e.total) e.total.value = f.total_octets / GO;
  if (document.activeElement !== e.jour) e.jour.value = f.jour;
  if (f.reste_octets === null) {
    grand(e.reste, { texte: "—", classe: "doux" });
    e.detail.textContent = "Le bateau n'a pas encore envoyé son compteur 4G.";
    return;
  }
  const part = f.reste_octets / f.total_octets;
  grand(e.reste, { texte: "reste " + go(f.reste_octets), classe: part < 0.1 ? "mauvais" : part < 0.25 ? "attention" : "" });
  e.barre.style.width = Math.min(100, part * 100) + "%";
  e.barre.className = part < 0.1 ? "critique" : part < 0.25 ? "bas" : "";
  e.detail.textContent = "sur " + go(f.total_octets) + " · repart le "
    + new Date(f.renouvellement_ms).toLocaleDateString("fr-FR", { day: "numeric", month: "long" })
    + (f.releve_ms ? " · recalé le " + date(f.releve_ms) : " · estimé d'après le compteur du bateau");
}

async function chargerForfait() {
  const g = vie.generation;
  try {
    const r = await api("/api/forfait", { signal: vie.signal });
    if (!vie.actuel(g)) return;
    forfait = r.forfait;
    dessinerForfait();
  } catch (err) {
    if (err.name === "AbortError" || !vie.actuel(g) || erreurSession(err)) return;
    dire(e.etatForfait, "Forfait indisponible : " + messageErreur(err), true);
  }
}

/* --- historiques --------------------------------------------------------------------------- */

/* Une barre du temps, son bilan et la liste des periodes. champ : nom de l'etat dans chaque
 * periode ; etats : etat -> [texte, classe] ; bon : l'etat a compter dans le bilan */
function creerHistorique({ titre, chemin, champ, etats, bon, bilan, reseau = false }) {
  const frise = el("div", { classe: "frise", role: "img" }), resume = el("p", { classe: "doux" });
  const lignes = el("tbody"), etat = el("p", { classe: "etat-commande", role: "status" });
  const colonnes = ["État", "Début", "Fin", "Durée", ...(reseau ? ["Réseau"] : [])];

  function dessiner(periodes, debut, fin) {
    vider(frise);
    vider(lignes);
    let bonne = 0, connu = 0;
    for (const p of periodes) {
      const [texte, classe] = etats[p[champ]];
      const d = p.fin_ms - p.debut_ms;
      if (p[champ] !== null) connu += d;
      if (p[champ] === bon) bonne += d;
      frise.append(el("span", { classe, title: `${texte} : ${date(p.debut_ms)} → ${date(p.fin_ms)} (${duree(d)})`,
        style: `left:${((p.debut_ms - debut) / (fin - debut)) * 100}%;width:${(d / (fin - debut)) * 100}%` }));
    }
    resume.textContent = connu ? `${bilan} ${duree(bonne)}, soit ${Math.round((bonne / connu) * 100)} % du temps suivi.` : "";
    frise.setAttribute("aria-label", resume.textContent || "Aucune donnée");
    periodes.slice(-LIGNES_MAX).reverse().forEach((p, i) => {
      const [texte, classe] = etats[p[champ]];
      lignes.append(el("tr", {}, el("td", { classe, texte }), el("td", { texte: date(p.debut_ms) }),
        el("td", { texte: i === 0 ? "en cours" : date(p.fin_ms) }), el("td", { texte: duree(p.fin_ms - p.debut_ms) }),
        reseau ? el("td", { texte: (p[champ] === bon && NOMS_LIEN[p.reseau]) || "—" }) : null));
    });
  }

  return {
    noeuds: [el("h3", { texte: titre }), frise, resume, etat,
      el("details", {}, el("summary", { texte: "Voir le détail" }),
        el("div", { classe: "liste-admin historique-presence" }, el("table", {},
          el("thead", {}, el("tr", {}, ...colonnes.map((t) => el("th", { texte: t })))), lignes)))],
    async charger() {
      const g = vie.generation, demandee = periode;
      const fin = Math.round(maintenant()), debut = fin - demandee;
      try {
        const { periodes } = await api(`${chemin}?debut=${debut}&fin=${fin}`, { signal: vie.signal });
        if (!vie.actuel(g) || demandee !== periode) return;
        dessiner(periodes, debut, fin);
        dire(etat, periodes.length ? "" : "Rien d'enregistré sur cette période.");
      } catch (err) {
        if (err.name === "AbortError" || !vie.actuel(g) || erreurSession(err)) return;
        dire(etat, "Historique indisponible : " + messageErreur(err), true);
      }
    },
  };
}

function chargerHistorique() {
  e.choixPeriode.montrer(periode);
  for (const h of e.historiques) h.charger();
}

/* --- demarrage et arret -------------------------------------------------------------------- */

export function demarrerBateau() {
  if (!e) creer();
  arreterBateau();
  derniers.clear();
  dessiner();
  chargerForfait();
  chargerHistorique();
  arreterFlux = suivreDirect(surEvenement, () => {});
  vie.minuterie(dessiner, 1000);
  vie.minuterie(() => { if (!document.hidden) { chargerForfait(); chargerHistorique(); } }, PERIODE_HISTORIQUE_MS);
}

export function arreterBateau() {
  vie.arreter();
  if (arreterFlux) arreterFlux();
  arreterFlux = null;
}
