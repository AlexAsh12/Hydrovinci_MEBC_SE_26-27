/*
 * Mouvement continu du bateau en direct, sans dessin ni DOM (verifie par verif/lissage.html).
 * Le GPS donne une position par seconde : montree telle quelle, le bateau avancerait par
 * a-coups. On garde les dernieres mesures et on montre l'instant (maintenant - retard), entre
 * deux mesures deja recues. Rien n'est devine : une mesure en retard arrete le bateau a sa
 * derniere position connue.
 * Hauteur : montees et descentes du bateau, d'apres son acceleration verticale (Pilonnement).
 */
import { interpoler, interpolerCap } from "./horloge.js";

export const RETARD_MS = 1200;         // un peu plus d'une periode du GPS
const MEMOIRE_MS = 15000;
const ECART_MS = 5000;                 // trou de mesures : pas d'interpolation au-dela
const ATTITUDE_FRAICHE_MS = 3000;      // au-dela, roulis et tangage ne veulent plus rien dire

/* Hauteur autour de la moyenne, en metres : acceleration verticale (m/s2, vers le haut, sans la
 * gravite) integree deux fois. Une erreur minuscule deriverait sans fin : tout est ramene
 * doucement vers zero. Les vagues de quelques secondes restent ; une montee lente, non. */
const OUBLI_MS = 3000, MOYENNE_MS = 10000;
const PAS_MAX_MS = 600;              // trou de mesures : on repart de zero
const HAUTEUR_MAX_M = 0.8;

export class Pilonnement {
  constructor() { this.ts = null; }
  ajouter(ts, acc) {
    const dt = ts - this.ts;
    if (this.ts === null || dt > PAS_MAX_MS || dt < 0) {
      this.moyenne = acc;
      this.v = this.h = 0;
    } else {
      const s = dt / 1000, k = Math.exp(-dt / OUBLI_MS);
      this.moyenne += (acc - this.moyenne) * (1 - Math.exp(-dt / MOYENNE_MS));
      const a = acc - this.moyenne, v = this.v;
      this.v = (v + ((this.a + a) / 2) * s) * k;        // trapezes : pas de retard
      this.h = Math.min(HAUTEUR_MAX_M, Math.max(-HAUTEUR_MAX_M, (this.h + ((v + this.v) / 2) * s) * k));
    }
    this.a = acc - this.moyenne;
    this.ts = ts;
    return this.h;
  }
}

/* Toute une serie d'un coup (rejeu) : { ts, v } */
export function hauteurs(ts, acc) {
  const p = new Pilonnement();
  return { ts, v: ts.map((t, i) => p.ajouter(t, acc[i])) };
}

class Serie {
  constructor(...noms) {
    this.ts = [];
    this.v = Object.fromEntries(noms.map((n) => [n, []]));
  }
  ajouter(ts, valeurs) {
    const dernier = this.ts[this.ts.length - 1];
    if (dernier !== undefined && ts <= dernier) return;       // photo deja vue
    this.ts.push(ts);
    for (const n in this.v) this.v[n].push(typeof valeurs[n] === "number" ? valeurs[n] : null);
    let k = 0;
    while (k < this.ts.length - 2 && this.ts[k + 1] < ts - MEMOIRE_MS) k++;
    if (k) {
      this.ts.splice(0, k);
      for (const n in this.v) this.v[n].splice(0, k);
    }
  }
}

export class Lissage {
  constructor(retard = RETARD_MS) {
    this.retard = retard;
    this.vider();
  }

  vider() {
    this.gps = new Serie("lat", "lon", "cap");
    this.imu = new Serie("cap", "roulis", "tangage");
    this.mouv = new Serie("hauteur");
    this.pilonnement = new Pilonnement();
  }

  /* cap : route GPS en degres, null si inconnue */
  position(ts, lat, lon, cap) { this.gps.ajouter(ts, { lat, lon, cap }); }

  /* angles en degres, null si inconnus */
  attitude(ts, cap, roulis, tangage) { this.imu.ajouter(ts, { cap, roulis, tangage }); }

  /* acceleration verticale en m/s2 ; rend la hauteur */
  mouvement(ts, acc) {
    const h = this.pilonnement.ajouter(ts, acc);
    this.mouv.ajouter(ts, { hauteur: h });
    return h;
  }

  /* Vrai tant que le bateau montre peut encore bouger : la page doit redessiner */
  anime(maintenant) {
    const t = maintenant - this.retard;
    const fin = (s) => s.ts[s.ts.length - 1] ?? -Infinity;
    return Math.max(fin(this.gps), fin(this.imu)) >= t - 100;
  }

  /* { position, attitude } a montrer, au format de carte.js */
  etat(maintenant) {
    const t = maintenant - this.retard;
    const g = this.gps, i = this.imu, m = this.mouv;
    const lat = interpoler(g.ts, g.v.lat, t, ECART_MS), lon = interpoler(g.ts, g.v.lon, t, ECART_MS);
    const position = typeof lat === "number" && typeof lon === "number" ? { lat, lon } : null;
    const fraiche = i.ts.length && t - i.ts[i.ts.length - 1] < ATTITUDE_FRAICHE_MS;
    const mouvFrais = m.ts.length && t - m.ts[m.ts.length - 1] < ATTITUDE_FRAICHE_MS;
    return {
      position,
      attitude: {
        cap: (fraiche ? interpolerCap(i.ts, i.v.cap, t, ECART_MS) : null) ??
             interpolerCap(g.ts, g.v.cap, t, ECART_MS),
        roulis: fraiche ? interpoler(i.ts, i.v.roulis, t, ECART_MS) : null,
        tangage: fraiche ? interpoler(i.ts, i.v.tangage, t, ECART_MS) : null,
        hauteur: mouvFrais ? interpoler(m.ts, m.v.hauteur, t, ECART_MS) : null,
      },
    };
  }
}
