/*
 * Ce que les evenements du bateau disent de son etat, en une phrase et une couleur
 * ("ok", "attention", "mauvais" ou ""). Partage par le bandeau du Direct et l'onglet Bateau.
 */
export const NOMS_LIEN = { wifi: "Wi-Fi", "4g": "4G", filaire: "Ethernet", autre: "autre lien" };
const PERIME_MS = 5000;          // le bateau envoie son etat chaque seconde
const PERIME_SIM_MS = 15000;
const FENETRE_GPS_MS = 10000;

export function duree(ms) {
  const s = Math.max(0, Math.round(ms / 1000));
  if (s < 60) return s + " s";
  if (s < 3600) return Math.floor(s / 60) + " min " + String(s % 60).padStart(2, "0");
  if (s < 86400) return Math.floor(s / 3600) + " h " + String(Math.floor((s % 3600) / 60)).padStart(2, "0");
  const j = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600);
  return j + " j" + (h ? " " + h + " h" : "");
}

export function barres(rssi) {
  if (typeof rssi !== "number" || rssi < 0 || rssi === 99) return "?";
  const n = rssi >= 20 ? 4 : rssi >= 15 ? 3 : rssi >= 10 ? 2 : rssi >= 2 ? 1 : 0;
  return "▂▄▆█".slice(0, n) + "·".repeat(4 - n);
}

/* En ligne : le bateau repond. Entre deux releves en 4G le lien est ferme expres, il reste
 * en ligne (evenement "presence" du serveur). */
export function etatBateau(derniers, t) {
  const p = derniers.get("presence"), liaison = derniers.get("liaison");
  if (p ? p.en_ligne === true : liaison && liaison.connecte) return { texte: "Bateau en ligne", classe: "ok", enLigne: true };
  if (p && p.en_ligne === false) return { texte: "Bateau hors ligne depuis " + duree(t - p.ts), classe: "mauvais", enLigne: false };
  return { texte: "Bateau : recherche…", classe: "attention", enLigne: false };
}

export function etatEsp(derniers, t, enLigne) {
  const e = derniers.get("etat");
  if (!enLigne || !e || t - e.ts > PERIME_MS) return { texte: "ESP32 : inconnu", classe: "" };
  if (e.esp) return { texte: "ESP32 connecté", classe: "ok" };
  return e.uart ? { texte: "ESP32 non connecté", classe: "mauvais" }
    : { texte: "ESP32 : port série absent", classe: "mauvais" };
}

/* sats : satellites captes, meme sans position ; -1 ou absent : inconnu */
export function etatGps(derniers, t, enLigne) {
  const s = derniers.get("sim");
  if (!enLigne || !s || t - s.ts > PERIME_SIM_MS) return { texte: "GPS : inconnu", classe: "", satellites: null };
  const n = s.sats >= 0 ? s.sats : null;
  if (s.fix) return { texte: "Signal GPS bon", classe: "ok", satellites: n };
  if (!s.present || !s.gps) return { texte: "GPS absent", classe: "mauvais", satellites: null };
  return { texte: "Pas de position GPS", classe: "mauvais", satellites: n };
}
/* sats_db : moyenne des 4 satellites les plus forts, en dB-Hz ; -1 ou absent : inconnue.
 * Il faut 4 satellites pour une position, et environ 30 dB-Hz pour la trouver sans mal. */
export function forceGps(derniers, t, enLigne) {
  const s = derniers.get("sim");
  if (!enLigne || !s || t - s.ts > PERIME_SIM_MS || !s.gps || !(s.sats > 0) || !(s.sats_db > 0)) return null;
  const db = s.sats_db + " dB-Hz";
  if (s.sats < 4) return { mot: "pas assez de satellites", texte: db + ", trop peu de satellites", classe: "mauvais" };
  if (s.sats_db < 30) return { mot: "signal trop faible", texte: db + ", trop faible", classe: "mauvais" };
  if (s.sats_db < 36) return { mot: "signal moyen", texte: db + ", moyen", classe: "attention" };
  return { mot: "signal fort", texte: db + ", fort", classe: "ok" };
}
export function texteSatellites(n) {
  return n === null ? "nombre inconnu" : n === 0 ? "aucun" : String(n);
}

export function etatInternet(r) {
  if (!r) return { texte: "Internet : —", classe: "" };
  const nom = NOMS_LIEN[r.actif];
  if (!nom) return { texte: "Internet : aucun", classe: "mauvais" };
  const secours = (r.actif === "wifi" || r.actif === "4g") && r.actif !== r.priorite;
  return { texte: "Internet : " + nom + (secours ? " (secours)" : ""), classe: secours ? "attention" : "ok" };
}

/* Un lien du bateau : 1 a Internet, 0 branche mais sans Internet, -1 absent, 2 pas teste */
export function etatLien(v) {
  return v === 1 ? { texte: "Internet ok", classe: "ok" } : v === 0 ? { texte: "branché, sans Internet", classe: "mauvais" }
    : v === -1 ? { texte: "absent", classe: "doux" } : { texte: "test en cours", classe: "doux" };
}

export function etat4g(s) {
  if (!s) return { texte: "4G : —", classe: "" };
  if (!s.actif) return { texte: "4G désactivée", classe: "" };
  if (!s.present) return { texte: "4G absente", classe: "attention" };
  if (s.carte !== "prete") return { texte: "SIM : " + s.carte, classe: "attention" };
  if (!s.reseau) return { texte: "4G : pas de réseau " + barres(s.signal), classe: "attention" };
  return { texte: (s.techno || "4G") + " " + barres(s.signal) + (s.operateur ? " " + s.operateur : ""), classe: "ok" };
}

/* Positions GPS recues par seconde, mesurees sur les dernieres secondes */
export class CadenceGps {
  constructor() { this.ts = []; }
  ajouter(ev) {
    if (!ev.fix || typeof ev.ts !== "number" || ev.ts <= this.ts[this.ts.length - 1]) return;
    this.ts.push(ev.ts);
    while (ev.ts - this.ts[0] > FENETRE_GPS_MS) this.ts.shift();
  }
  /* null : pas de position recente */
  hz(t) {
    const n = this.ts.length;
    if (n < 3 || t - this.ts[n - 1] > PERIME_MS) return null;
    return ((n - 1) * 1000) / (this.ts[n - 1] - this.ts[0]);
  }
}
export function texteCadence(hz) {
  return hz === null ? "—" : (hz < 3 ? hz.toFixed(1).replace(".", ",") : Math.round(hz)) + " par seconde";
}
