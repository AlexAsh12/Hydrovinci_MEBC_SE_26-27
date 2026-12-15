/*
 * Courbes (uPlot, charge par index.html).
 * - Direct : panneaux au choix sur une fenetre glissante. Chaque champ garde au plus
 *   FENETRE_S de mesures (et POINTS_MAX points) : la memoire ne grossit pas, meme page
 *   ouverte des heures. dessiner() est appele par direct.js au plus une fois par image.
 * - Historique : n'importe quel champ de /api/champs sur une periode ; un zoom (glisser
 *   sur une courbe) redemande au serveur des points plus fins ; trait vertical a
 *   l'instant du rejeu ; un clic sur une courbe y fait sauter l'horloge.
 */
import { api, ErreurApi } from "./api.js";
import { NOEUDS } from "./instruments.js";

const FENETRE_S = 600;            // 10 minutes
const POINTS_MAX = 6000;          // par champ (imu a 5 Hz : 3000 en 10 min)
const HAUTEUR = 150;
const CLE_CHOIX = "courbes";
const CHOIX_DEFAUT = ["vitesse", "roulis"];
const PANNEAUX_MAX = 6;
const TEMP_INVALIDE = -32768;

function tempMax(m) {
  const t = (m.sondes || []).filter((s) => s.c !== TEMP_INVALIDE).map((s) => s.c / 100);
  return t.length ? Math.max(...t) : null;
}

/* serie : champ de l'historique ("sorte.colonne" de /api/champs) et f, son facteur vers
 * l'unite affichee ; absent quand l'historique ne sait pas le rendre (les temperatures
 * sont des listes). */
export const CHAMPS = [
  { cle: "vitesse", nom: "Vitesse (nd)", t: "vitesse", val: (m) => (m.src === "aucune" ? null : m.ms * NOEUDS),
    serie: "vitesse.ms", f: NOEUDS },
  { cle: "vit_gps", nom: "Vitesse GPS (nd)", t: "gps", val: (m) => (m.fix ? m.vit * NOEUDS : null),
    serie: "gps.vit", f: NOEUDS },
  { cle: "cap", nom: "Cap (°)", t: "imu", val: (m) => m.cap / 100, serie: "imu.cap", f: 0.01 },
  { cle: "roulis", nom: "Roulis (°)", t: "imu", val: (m) => m.roulis / 100, serie: "imu.roulis", f: 0.01 },
  { cle: "tangage", nom: "Tangage (°)", t: "imu", val: (m) => m.tangage / 100, serie: "imu.tangage", f: 0.01 },
  { cle: "tension", nom: "Tension (V)", t: "power", val: (m) => m.mv / 1000, serie: "power.mv", f: 0.001 },
  { cle: "courant", nom: "Courant (A)", t: "power", val: (m) => m.ma / 1000, serie: "power.ma", f: 0.001 },
  { cle: "puissance", nom: "Puissance (W)", t: "power", val: (m) => m.mw / 1000, serie: "power.mw", f: 0.001 },
  { cle: "soc1", nom: "Charge BMS 1 (%)", t: "bms", id: 1, val: (m) => (m.ok ? m.soc / 10 : null),
    serie: "bms1.soc", f: 0.1 },
  { cle: "soc2", nom: "Charge BMS 2 (%)", t: "bms", id: 2, val: (m) => (m.ok ? m.soc / 10 : null),
    serie: "bms2.soc", f: 0.1 },
  { cle: "temp_max", nom: "Température la plus haute (°C)", t: "temp", val: tempMax },
  { cle: "acc_avant", nom: "Accélération avant (m/s²)", t: "mouv", val: (m) => m.acc_avant / 100,
    serie: "mouv.acc_avant", f: 0.01 },
  { cle: "acc_lateral", nom: "Accélération latérale (m/s²)", t: "mouv", val: (m) => m.acc_lateral / 100,
    serie: "mouv.acc_lateral", f: 0.01 },
  { cle: "giration", nom: "Giration (°/s)", t: "mouv", val: (m) => m.giration / 10,
    serie: "mouv.giration", f: 0.1 },
];
const PAR_CLE = new Map(CHAMPS.map((c) => [c.cle, c]));

/* Champs de l'historique : ceux du direct, quelques autres aux unites connues (BMS : une
 * serie par batterie, "bms1.", "bms2."...) ; tout autre champ de /api/champs est montre
 * tel qu'enregistre ("brut"). */
const UNITES_HISTOIRE = new Map([
  ...[1, 2, 3, 4].flatMap((n) => [
    [`bms${n}.soc`, { nom: `Charge BMS ${n} (%)`, f: 0.1 }],
    [`bms${n}.tension`, { nom: `Tension BMS ${n} (V)`, f: 0.01 }],
    [`bms${n}.courant`, { nom: `Courant BMS ${n} (A)`, f: 0.01 }],
  ]),
  ...CHAMPS.filter((c) => c.serie).map((c) => [c.serie, { nom: c.nom, f: c.f }]),
  ["gps.cap", { nom: "Route GPS (°)", f: 1 }],
  ["gps.alt", { nom: "Altitude GPS (m)", f: 1 }],
  ["imu.incertitude", { nom: "Incertitude du cap (°)", f: 0.01 }],
  ["vitesse.sigma", { nom: "Incertitude de la vitesse (nd)", f: NOEUDS }],
  ["mouv.acc_vertical", { nom: "Accélération verticale (m/s²)", f: 0.01 }],
]);
export function uniteHistoire(champ) {
  return UNITES_HISTOIRE.get(champ) || { nom: champ + " (brut)", f: 1 };
}

function heure(s) {
  return new Date(s * 1000).toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" });
}

function lireChoix() {
  try {
    const l = JSON.parse(localStorage.getItem(CLE_CHOIX));
    if (Array.isArray(l)) return l.filter((c) => PAR_CLE.has(c)).slice(0, PANNEAUX_MAX);
  } catch { /* choix illisible : defaut */ }
  return CHOIX_DEFAUT;
}

export function creerCourbes(conteneur) {
  const series = new Map(CHAMPS.map((c) => [c.cle, { t: [], v: [] }]));
  const panneaux = [];
  let fin = Date.now() / 1000;   // bord droit de la fenetre (heure du serveur, s)

  conteneur.replaceChildren();
  const outils = document.createElement("div");
  outils.className = "outils";
  const titre = document.createElement("h2");
  titre.textContent = "Courbes · 10 dernières minutes";
  titre.style.margin = "0";
  const ajouter = document.createElement("button");
  ajouter.type = "button";
  ajouter.textContent = "+ Courbe";
  outils.append(titre, ajouter);
  const liste = document.createElement("div");
  conteneur.append(outils, liste);

  function enregistrer() {
    localStorage.setItem(CLE_CHOIX, JSON.stringify(panneaux.map((p) => p.cle)));
    ajouter.disabled = panneaux.length >= PANNEAUX_MAX;
  }

  function options(champ, largeur) {
    return {
      width: largeur, height: HAUTEUR,
      legend: { show: false },
      cursor: { drag: { x: false, y: false } },
      scales: { x: { time: true, range: () => [fin - FENETRE_S, fin] } },
      series: [{}, { label: champ.nom, stroke: "#1c6fd1", width: 1.5, spanGaps: false,
        points: { show: false } }],
      axes: [{ values: (u, valeurs) => valeurs.map(heure) }, { size: 50 }],
    };
  }

  function ajouterPanneau(cle) {
    const bloc = document.createElement("div");
    bloc.className = "courbe";
    const ligne = document.createElement("div");
    ligne.className = "ligne";
    const choix = document.createElement("select");
    choix.setAttribute("aria-label", "Champ de la courbe");
    for (const c of CHAMPS) choix.add(new Option(c.nom, c.cle, false, c.cle === cle));
    const retirer = document.createElement("button");
    retirer.type = "button";
    retirer.textContent = "×";
    retirer.title = "Retirer cette courbe";
    ligne.append(choix, retirer);
    const zone = document.createElement("div");
    zone.className = "trace-courbe";
    bloc.append(ligne, zone);
    liste.append(bloc);

    const p = { cle, bloc, graphe: null };
    const construire = () => {
      if (p.graphe) p.graphe.destroy();
      const s = series.get(p.cle);
      p.graphe = new window.uPlot(options(PAR_CLE.get(p.cle), Math.max(200, zone.clientWidth)), [s.t, s.v], zone);
    };
    construire();
    choix.addEventListener("change", () => { p.cle = choix.value; construire(); enregistrer(); });
    const observateur = new ResizeObserver(() => {
      const largeur = Math.max(200, zone.clientWidth);
      if (p.graphe && p.graphe.width !== largeur) p.graphe.setSize({ width: largeur, height: HAUTEUR });
    });
    observateur.observe(zone);
    retirer.addEventListener("click", () => {
      observateur.disconnect();
      p.graphe.destroy();
      bloc.remove();
      panneaux.splice(panneaux.indexOf(p), 1);
      enregistrer();
    });
    panneaux.push(p);
  }

  ajouter.addEventListener("click", () => {
    const libre = CHAMPS.find((c) => !panneaux.some((p) => p.cle === c.cle)) || CHAMPS[0];
    ajouterPanneau(libre.cle);
    enregistrer();
  });
  for (const cle of lireChoix()) ajouterPanneau(cle);
  enregistrer();

  function retenir(s, t, v) {
    if (s.t.length && t <= s.t[s.t.length - 1]) return;   // photo deja vue, ou desordre
    s.t.push(t);
    s.v.push(v);
    if (s.t.length > POINTS_MAX) {   // un point sur deux dans la moitie ancienne
      const moitie = s.t.length >> 1;
      const garder = (_, i) => i >= moitie || i % 2 === 0;
      s.t = s.t.filter(garder);
      s.v = s.v.filter(garder);
    }
  }

  return {
    /* Rend vrai si l'evenement touche une courbe */
    ajouter(ev) {
      if (typeof ev.ts !== "number") return false;
      let touche = false;
      for (const c of CHAMPS) {
        if (c.t !== ev.t || (c.id !== undefined && c.id !== ev.id)) continue;
        let v = null;
        try { v = c.val(ev); } catch { v = null; }
        if (typeof v !== "number" || !Number.isFinite(v)) continue;
        retenir(series.get(c.cle), ev.ts / 1000, v);
        touche = true;
      }
      return touche;
    },
    /* maintenantMs : heure du serveur ; fait glisser la fenetre et redessine */
    dessiner(maintenantMs) {
      fin = maintenantMs / 1000;
      const debut = fin - FENETRE_S;
      for (const s of series.values()) {
        let n = 0;
        while (n < s.t.length && s.t[n] < debut) n++;
        if (n) { s.t.splice(0, n); s.v.splice(0, n); }
      }
      for (const p of panneaux) {
        const s = series.get(p.cle);
        p.graphe.setData([s.t, s.v]);
      }
    },
  };
}

/* --- historique ----------------------------------------------------------------------- */

const CLE_CHOIX_HISTOIRE = "courbes-historique";
const CHOIX_HISTOIRE_DEFAUT = ["vitesse.ms", "imu.roulis"];
const ATTENTE_ZOOM_MS = 300;      // zoom : une seule demande quand on a fini de glisser
const ZOOM_MIN_MS = 2000;
const POINTS_HISTOIRE_MAX = 2000;
const TROU_MIN_MS = 5000;         // un trou plus long coupe la courbe

function heureLongue(s) {
  return new Date(s * 1000).toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

/* Courbes de l'historique. surSaut(ms) : clic sur une courbe. */
export function creerCourbesHistorique(conteneur, { surSaut }) {
  let connus = [...UNITES_HISTOIRE.keys()];   // remplace par /api/champs
  let periode = null;                         // { debut, fin } en ms
  let vue = null;                             // partie montree (zoom), en ms
  let donnees = new Map();                    // champ -> reponse de /api/series
  let attente = 0;
  let controle = null;
  let aRecharger = false;                     // demande coupee en quittant la vue
  let instant = null;
  const panneaux = [];

  conteneur.replaceChildren();
  const outils = document.createElement("div");
  outils.className = "outils";
  const titre = document.createElement("h2");
  titre.textContent = "Courbes";
  titre.style.margin = "0";
  const etat = document.createElement("span");
  etat.className = "etat-commande";
  etat.setAttribute("role", "status");
  const tout = document.createElement("button");
  tout.type = "button";
  tout.textContent = "Toute la période";
  tout.title = "Annuler le zoom (aussi : double-clic sur une courbe)";
  const ajouter = document.createElement("button");
  ajouter.type = "button";
  ajouter.textContent = "+ Courbe";
  const aide = document.createElement("small");
  aide.className = "aide";
  aide.textContent = "Glisser sur une courbe pour zoomer ; clic : aller à cet instant.";
  outils.append(titre, etat, tout, ajouter);
  const liste = document.createElement("div");
  conteneur.append(outils, aide, liste);

  function enregistrer() {
    localStorage.setItem(CLE_CHOIX_HISTOIRE, JSON.stringify(panneaux.map((p) => p.champ)));
    ajouter.disabled = panneaux.length >= PANNEAUX_MAX;
  }

  function lireChoixHistoire() {
    try {
      const l = JSON.parse(localStorage.getItem(CLE_CHOIX_HISTOIRE));
      if (Array.isArray(l)) return l.filter((c) => typeof c === "string").slice(0, PANNEAUX_MAX);
    } catch { /* choix illisible : defaut */ }
    return CHOIX_HISTOIRE_DEFAUT;
  }

  function remplirChoix(select, champ) {
    select.replaceChildren();
    const noms = connus.includes(champ) ? connus : [champ, ...connus];
    const tries = noms.map((c) => [c, uniteHistoire(c).nom])
      .sort((a, b) => (a[1].endsWith("(brut)") - b[1].endsWith("(brut)")) || a[1].localeCompare(b[1], "fr"));
    for (const [c, nom] of tries) select.add(new Option(nom, c, false, c === champ));
  }

  /* [x (s), moyenne, max, min] dans l'unite affichee ; null aux trous (courbe coupee) */
  function tableau(champ) {
    const d = donnees.get(champ);
    const x = [], moy = [], max = [], min = [];
    if (!d || !vue) return [x, moy, max, min];
    const { f } = uniteHistoire(champ);
    const trou = Math.max(TROU_MIN_MS, 5 * (vue.fin - vue.debut) / Math.max(1, d.points));
    for (let i = 0; i < d.ts.length; i++) {
      if (i && d.ts[i] - d.ts[i - 1] > trou) {
        x.push((d.ts[i - 1] + d.ts[i]) / 2000); moy.push(null); max.push(null); min.push(null);
      }
      x.push(d.ts[i] / 1000);
      moy.push(d.moy[i] * f);
      // facteur negatif possible : garder max au-dessus de min
      const a = d.max[i] * f, b = d.min[i] * f;
      max.push(Math.max(a, b));
      min.push(Math.min(a, b));
    }
    return [x, moy, max, min];
  }

  function options(champ, largeur) {
    return {
      width: largeur, height: HAUTEUR,
      legend: { show: false },
      cursor: { drag: { x: true, y: false, setScale: false }, sync: { key: "historique" } },
      select: { show: true },
      scales: { x: { time: true, range: () => (vue ? [vue.debut / 1000, vue.fin / 1000] : [0, 1]) } },
      series: [
        {},
        { label: uniteHistoire(champ).nom, stroke: "#1c6fd1", width: 1.5, spanGaps: false, points: { show: false } },
        { label: "max", stroke: "rgba(28, 111, 209, 0.25)", width: 1, spanGaps: false, points: { show: false } },
        { label: "min", stroke: "rgba(28, 111, 209, 0.25)", width: 1, spanGaps: false, points: { show: false } },
      ],
      bands: [{ series: [2, 3], fill: "rgba(28, 111, 209, 0.12)" }],
      axes: [{ values: (u, valeurs) => valeurs.map(vue && vue.fin - vue.debut < 600000 ? heureLongue : heure) },
        { size: 50 }],
      hooks: {
        setSelect: [(u) => {
          if (u.select.width > 4) {
            const a = u.posToVal(u.select.left, "x") * 1000;
            const b = u.posToVal(u.select.left + u.select.width, "x") * 1000;
            setTimeout(() => zoomer(a, b), 0);   // hors du crochet d'uPlot
          }
          u.setSelect({ left: 0, top: 0, width: 0, height: 0 }, false);
        }],
      },
    };
  }

  function placerCurseur(p) {
    if (!p.graphe) return;
    const ligne = p.curseur;
    if (instant === null || !vue || instant < vue.debut || instant > vue.fin) {
      if (!ligne.hidden) ligne.hidden = true;
      return;
    }
    const x = Math.round(p.graphe.valToPos(instant / 1000, "x") * 2) / 2 + "px";
    if (ligne.hidden) ligne.hidden = false;
    if (ligne.style.left !== x) ligne.style.left = x;
  }

  function ajouterPanneau(champ) {
    const bloc = document.createElement("div");
    bloc.className = "courbe";
    const ligne = document.createElement("div");
    ligne.className = "ligne";
    const choix = document.createElement("select");
    choix.setAttribute("aria-label", "Champ de la courbe");
    remplirChoix(choix, champ);
    const retirer = document.createElement("button");
    retirer.type = "button";
    retirer.textContent = "×";
    retirer.title = "Retirer cette courbe";
    ligne.append(choix, retirer);
    const zone = document.createElement("div");
    zone.className = "trace-courbe";
    bloc.append(ligne, zone);
    liste.append(bloc);

    const curseur = document.createElement("div");
    curseur.className = "curseur-rejeu";
    curseur.hidden = true;
    const p = { champ, bloc, choix, zone, graphe: null, curseur };
    const construire = () => {
      if (p.graphe) p.graphe.destroy();
      p.graphe = new window.uPlot(options(p.champ, Math.max(200, zone.clientWidth)), tableau(p.champ), zone);
      p.graphe.over.append(curseur);
      let x0 = null;
      p.graphe.over.addEventListener("mousedown", (e) => { x0 = e.clientX; });
      p.graphe.over.addEventListener("click", (e) => {
        if (x0 === null || Math.abs(e.clientX - x0) > 3 || p.graphe.cursor.left < 0) return;
        surSaut(p.graphe.posToVal(p.graphe.cursor.left, "x") * 1000);
      });
      p.graphe.over.addEventListener("dblclick", () => { if (periode) zoomer(periode.debut, periode.fin); });
      placerCurseur(p);
    };
    p.construire = construire;
    construire();
    choix.addEventListener("change", () => {
      p.champ = choix.value;
      construire();
      enregistrer();
      charger();
    });
    const observateur = new ResizeObserver(() => {
      const largeur = Math.max(200, zone.clientWidth);
      if (p.graphe && p.graphe.width !== largeur) {
        p.graphe.setSize({ width: largeur, height: HAUTEUR });
        placerCurseur(p);
      }
    });
    observateur.observe(zone);
    retirer.addEventListener("click", () => {
      observateur.disconnect();
      p.graphe.destroy();
      bloc.remove();
      panneaux.splice(panneaux.indexOf(p), 1);
      enregistrer();
    });
    panneaux.push(p);
  }

  /* Demande au serveur les champs montres sur la vue, un point par pixel environ */
  function charger() {
    clearTimeout(attente);
    attente = 0;
    if (controle) controle.abort();
    controle = null;
    aRecharger = false;
    const champs = [...new Set(panneaux.map((p) => p.champ))];
    if (!vue || !champs.length) return;
    // largeur de la mise en page actuelle (le graphe a pu etre cree dans une vue cachee)
    const largeur = Math.max(200, ...panneaux.map((p) => p.zone.clientWidth));
    const points = Math.min(POINTS_HISTOIRE_MAX, Math.round(largeur));
    const demande = { ...vue };
    const c = new AbortController();
    controle = c;
    etat.textContent = "chargement…";
    etat.classList.remove("erreur");
    api(`/api/series?debut=${Math.floor(demande.debut)}&fin=${Math.ceil(demande.fin)}` +
        `&champs=${encodeURIComponent(champs.join(","))}&points=${points}`, { signal: c.signal })
      .then((r) => {
        if (controle !== c) return;
        controle = null;
        donnees = new Map(Object.entries(r || {}).map(([k, v]) => [k, { ...v, points }]));
        etat.textContent = "";
        for (const p of panneaux) {
          p.graphe.setData(tableau(p.champ));
          placerCurseur(p);
        }
      })
      .catch((e) => {
        if (controle !== c || e.name === "AbortError") return;
        controle = null;
        if (e instanceof ErreurApi && e.statut === 401) return;
        etat.textContent = "Courbes indisponibles : " + e.message;
        etat.classList.add("erreur");
      });
  }

  function zoomer(debut, fin) {
    if (!periode) return;
    debut = Math.max(periode.debut, debut);
    fin = Math.min(periode.fin, fin);
    if (fin - debut < ZOOM_MIN_MS) {
      const milieu = (debut + fin) / 2;
      debut = Math.max(periode.debut, milieu - ZOOM_MIN_MS / 2);
      fin = Math.min(periode.fin, debut + ZOOM_MIN_MS);
    }
    vue = { debut, fin };
    if (controle) controle.abort();          // une reponse d'avant ne dessine pas la vue nouvelle
    controle = null;
    // tout de suite : les points deja la, agrandis ; puis les points fins du serveur
    for (const p of panneaux) {
      p.graphe.setData(tableau(p.champ));
      placerCurseur(p);
    }
    clearTimeout(attente);
    attente = setTimeout(charger, ATTENTE_ZOOM_MS);
  }

  ajouter.addEventListener("click", () => {
    const libre = connus.find((c) => !panneaux.some((p) => p.champ === c)) || connus[0];
    ajouterPanneau(libre);
    enregistrer();
    charger();
  });
  tout.addEventListener("click", () => { if (periode) zoomer(periode.debut, periode.fin); });
  for (const champ of lireChoixHistoire()) ajouterPanneau(champ);
  enregistrer();

  return {
    /* Liste de /api/champs */
    champs(liste) {
      if (!Array.isArray(liste) || !liste.length) return;
      connus = liste;
      let change = false;
      for (const p of panneaux) {
        if (!connus.includes(p.champ)) {   // choix garde d'une version d'avant ("bms.soc")
          p.champ = connus.find((c) => !panneaux.some((q) => q.champ === c)) || connus[0];
          p.construire();
          change = true;
        }
        remplirChoix(p.choix, p.champ);
      }
      if (change) { enregistrer(); charger(); }
    },
    periode(debut, fin) {
      periode = { debut, fin };
      vue = { debut, fin };
      donnees = new Map();
      instant = null;
      for (const p of panneaux) p.graphe.setData(tableau(p.champ));
      charger();
    },
    /* Instant du rejeu (ms) : trait vertical sur chaque courbe */
    curseur(t) {
      instant = t;
      for (const p of panneaux) placerCurseur(p);
    },
    /* Coupe les demandes en cours (vue quittee) */
    arreter() {
      if (attente || controle) aRecharger = true;
      clearTimeout(attente);
      attente = 0;
      if (controle) controle.abort();
      controle = null;
    },
    /* Relance la demande si elle a ete coupee */
    reprendre() {
      if (aRecharger) charger();
    },
  };
}
