/*
 * Courbes du direct (uPlot, charge par index.html) : panneaux au choix sur une fenetre
 * glissante. Chaque champ garde au plus FENETRE_S de mesures (et POINTS_MAX points) :
 * la memoire ne grossit pas, meme page ouverte des heures. dessiner() est appele par
 * direct.js au plus une fois par image.
 */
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

export const CHAMPS = [
  { cle: "vitesse", nom: "Vitesse (nd)", t: "vitesse", val: (m) => (m.src === "aucune" ? null : m.ms * NOEUDS) },
  { cle: "vit_gps", nom: "Vitesse GPS (nd)", t: "gps", val: (m) => (m.fix ? m.vit * NOEUDS : null) },
  { cle: "cap", nom: "Cap (°)", t: "imu", val: (m) => m.cap / 100 },
  { cle: "roulis", nom: "Roulis (°)", t: "imu", val: (m) => m.roulis / 100 },
  { cle: "tangage", nom: "Tangage (°)", t: "imu", val: (m) => m.tangage / 100 },
  { cle: "tension", nom: "Tension (V)", t: "power", val: (m) => m.mv / 1000 },
  { cle: "courant", nom: "Courant (A)", t: "power", val: (m) => m.ma / 1000 },
  { cle: "puissance", nom: "Puissance (W)", t: "power", val: (m) => m.mw / 1000 },
  { cle: "soc1", nom: "Charge BMS 1 (%)", t: "bms", id: 1, val: (m) => (m.ok ? m.soc / 10 : null) },
  { cle: "soc2", nom: "Charge BMS 2 (%)", t: "bms", id: 2, val: (m) => (m.ok ? m.soc / 10 : null) },
  { cle: "temp_max", nom: "Température la plus haute (°C)", t: "temp", val: tempMax },
  { cle: "acc_avant", nom: "Accélération avant (m/s²)", t: "mouv", val: (m) => m.acc_avant / 100 },
  { cle: "acc_lateral", nom: "Accélération latérale (m/s²)", t: "mouv", val: (m) => m.acc_lateral / 100 },
  { cle: "giration", nom: "Giration (°/s)", t: "mouv", val: (m) => m.giration / 10 },
];
const PAR_CLE = new Map(CHAMPS.map((c) => [c.cle, c]));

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
    retirer.addEventListener("click", () => {
      p.graphe.destroy();
      bloc.remove();
      panneaux.splice(panneaux.indexOf(p), 1);
      enregistrer();
    });
    new ResizeObserver(() => {
      const largeur = Math.max(200, zone.clientWidth);
      if (p.graphe && p.graphe.width !== largeur) p.graphe.setSize({ width: largeur, height: HAUTEUR });
    }).observe(zone);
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
