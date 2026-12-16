/*
 * Tous les textes du site public, et la facon d'ecrire nombres, durees et dates. Pour une
 * autre langue : ajouter un bloc a TEXTES et choisir LANGUE.
 * Dans index.html : data-texte="cle" (contenu) et data-titre="cle" (nom lu a voix haute).
 */
const TEXTES = {
  fr: {
    direct: "Direct",
    rejeu: "Revoir une sortie",
    sorties: "Sorties du bateau",
    instruments: "Instruments",
    vitesse: "Vitesse",
    cap: "Cap",
    roulis: "Roulis",
    tangage: "Tangage",
    batteries: "Température des batteries",
    plusHaute: "La plus haute",
    barreTemps: "Instant de la sortie",
    vitesseLecture: "Vitesse de lecture",
    lire: "▶ Lecture",
    pause: "❚❚ Pause",
    pasDeSortie: "Pas de sortie en cours",
    pasDeSortieDetail: "Le bateau apparaîtra ici dès que l'équipe lancera le direct.",
    connexion: "Connexion…",
    enDirect: "En direct",
    attentePosition: "En direct, position du bateau attendue",
    liaisonPerdue: (d) => `Liaison perdue depuis ${d}`,
    siteInjoignable: "Connexion perdue, nouvel essai…",
    chargement: "Chargement…",
    aucuneSortie: "Aucune sortie publiée pour l'instant.",
    listeIndisponible: "Liste indisponible pour l'instant, nouvel essai…",
    sortieRetiree: "Cette sortie n'est plus publiée.",
    babord: "à bâbord",
    tribord: "à tribord",
    aPlat: "à plat",
    avantHaut: "avant haut",
    avantBas: "avant bas",
    noeuds: "nd",
    kmh: "km/h",
    jour: "j",
    max: "max",
    vents: ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSO", "SO", "OSO", "O", "ONO", "NO", "NNO"],
  },
};
const LANGUE = "fr";
export const T = TEXTES[LANGUE];

export function nombre(v, decimales = 0) {
  return v.toLocaleString(LANGUE, { minimumFractionDigits: decimales, maximumFractionDigits: decimales });
}

/* "45 s", "12 min 05", "1 h 20", "2 j" */
export function duree(ms) {
  const s = Math.max(0, Math.round(ms / 1000));
  const deux = (n) => String(n).padStart(2, "0");
  if (s < 60) return s + " s";
  if (s < 3600) return `${Math.floor(s / 60)} min ${deux(s % 60)}`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ${deux(Math.floor((s % 3600) / 60))}`;
  return `${Math.floor(s / 86400)} ${T.jour}`;
}

/* "4:05" ou "1:04:05" */
export function chrono(ms) {
  const s = Math.max(0, Math.floor(ms / 1000));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60);
  const fin = String(s % 60).padStart(2, "0");
  return h ? `${h}:${String(m).padStart(2, "0")}:${fin}` : `${m}:${fin}`;
}

export function date(ms) {
  return new Date(ms).toLocaleString(LANGUE, { dateStyle: "long", timeStyle: "short" });
}

export function traduirePage() {
  document.documentElement.lang = LANGUE;
  for (const el of document.querySelectorAll("[data-texte]")) el.textContent = T[el.dataset.texte];
  for (const el of document.querySelectorAll("[data-titre]")) el.setAttribute("aria-label", T[el.dataset.titre]);
}
