/*
 * Vagues decoratives de la vue 3D : calculs, sans dessin ni DOM (verifie par verif/houle.html).
 * Personne ne mesure les vagues. On en dessine une, sous le bateau, dont la pente suit le
 * tangage et le roulis mesures ; le bateau, lui, garde toujours l'attitude mesuree.
 *
 * Le long de l'axe du bateau (x vers l'avant), la vague est
 *   h(x) = (s sin(kx) - q cos(kx)) / k      s : pente sous le bateau, q = s' / w
 * Sa pente en x = 0 vaut exactement s, et pour un tangage regulier de pulsation w c'est une
 * vraie vague qui defile de l'avant vers l'arriere. w est estimee d'apres les mesures.
 */
const TAU_MOYENNE_S = 8;       // assiette moyenne (bateau cabre, virage) : ce n'est pas une vague
const TAU_ETAT_S = 6;          // agitation, pour la pulsation et la mer autour
const TAU_VITESSE_S = 0.1;    // les mesures arrivent par a-coups
const PULSATION = { min: 1, max: 6, defaut: 2.7 };      // rad/s
const PENTE_MAX = Math.tan((14 * Math.PI) / 180);
const TROU_S = 2;              // au-dela, on repart de zero

const borner = (v, min, max) => Math.min(max, Math.max(min, v));
const part = (dt, tau) => 1 - Math.exp(-dt / tau);

/* Un angle mesure -> s et q de la vague */
export class Suivi {
  constructor() { this.vider(); }

  vider() {
    this.moyenne = null;
    this.s = this.q = this.vitesse = this.etat = this.etatVitesse = 0;
  }

  /* angle en degres, ou null ; dt en secondes depuis l'appel precedent */
  avancer(angle, dt) {
    if (dt > TROU_S) this.vider();
    if (typeof angle !== "number") {         // plus de mesure : la vague retombe
      const reste = 1 - part(Math.min(dt, TROU_S), 1);
      this.s *= reste; this.q *= reste; this.etat *= reste; this.etatVitesse *= reste;
      this.moyenne = null;
      return;
    }
    const a = Math.tan((angle * Math.PI) / 180);
    if (this.moyenne === null) { this.moyenne = a - this.s; return; }
    if (dt <= 0) return;
    this.moyenne += (a - this.moyenne) * part(dt, TAU_MOYENNE_S);
    const s = borner(a - this.moyenne, -PENTE_MAX, PENTE_MAX);
    this.vitesse += ((s - this.s) / dt - this.vitesse) * part(dt, TAU_VITESSE_S);
    this.s = s;
    const p = part(dt, TAU_ETAT_S);
    this.etat += (s * s - this.etat) * p;
    this.etatVitesse += (this.vitesse * this.vitesse - this.etatVitesse) * p;
    this.q = borner(this.vitesse / this.pulsation, -PENTE_MAX, PENTE_MAX);
  }

  get pulsation() {
    if (this.etat < 1e-7) return PULSATION.defaut;
    return borner(Math.sqrt(this.etatVitesse / this.etat), PULSATION.min, PULSATION.max);
  }

  /* pente efficace recente */
  get agitation() { return Math.sqrt(this.etat); }
}

/* Mer autour du bateau : quelques vagues fixes par rapport au fond, qui avancent chacune a la
 * vitesse des vagues en eau profonde. poids : part de la pente totale. */
const DIRECTION = 2.2;                       // radians, direction generale
export const VAGUES = [[19, 0.2, 0.30], [12.7, -0.5, 0.42], [8.3, 0.6, 0.45], [5.1, -0.2, 0.42],
  [3.3, 1.0, 0.38]].map(([longueur, ecart, poids]) => {
  const k = (2 * Math.PI) / longueur, d = DIRECTION + ecart;
  return { kx: k * Math.cos(d), kz: k * Math.sin(d), k, w: Math.sqrt(9.81 * k), poids };
});

/* Pente de la mer autour, d'apres l'agitation du bateau : jamais tout a fait plate */
export function penteMer(agitation) { return Math.min(0.022 + 0.55 * agitation, 0.085); }
