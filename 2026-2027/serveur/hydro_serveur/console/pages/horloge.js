/*
 * Calculs du rejeu, sans dessin ni DOM (verifies par verif/horloge.html) :
 * interpolation d'une serie, du cap par le plus court chemin, et horloge du rejeu.
 *
 * Series : ts[] croissants (ms), valeurs[] de meme longueur.
 * Hors des mesures, la valeur est bornee : avant la premiere mesure, la premiere ; apres la
 * derniere, la derniere (le bateau reste a sa derniere position connue). Serie vide : null.
 * Entre deux mesures plus ecartees que `ecartMax` (trou de donnees), pas d'interpolation :
 * la valeur reste celle de la mesure d'avant.
 */

export const VITESSES = [1, 2, 5, 10, 30, 60];

/* Indice de la derniere mesure a ts <= t ; -1 si t est avant la premiere (ou serie vide) */
export function indice(ts, t) {
  let bas = 0, haut = ts.length - 1, r = -1;
  while (bas <= haut) {
    const m = (bas + haut) >> 1;
    if (ts[m] <= t) { r = m; bas = m + 1; } else { haut = m - 1; }
  }
  return r;
}

/* Rend [i, j, f] : la valeur a t est valeurs[i] * (1 - f) + valeurs[j] * f ; null si vide */
function encadrer(ts, t, ecartMax) {
  const n = ts.length;
  if (!n) return null;
  const i = indice(ts, t);
  if (i < 0) return [0, 0, 0];
  if (i >= n - 1 || ts[i] === t) return [i, i, 0];
  const d = ts[i + 1] - ts[i];
  if (!(d > 0) || d > ecartMax) return [i, i, 0];
  return [i, i + 1, (t - ts[i]) / d];
}

export function interpoler(ts, valeurs, t, ecartMax = Infinity) {
  const e = encadrer(ts, t, ecartMax);
  if (!e) return null;
  const [i, j, f] = e;
  const a = valeurs[i], b = valeurs[j];
  if (f === 0 || typeof b !== "number" || !Number.isFinite(b)) return a;
  if (typeof a !== "number" || !Number.isFinite(a)) return b;
  return a + (b - a) * f;
}

/* Ecart signe le plus court de a vers b, dans ]-tour/2, tour/2] */
export function ecartCap(a, b, tour = 360) {
  let d = (((b - a) % tour) + tour) % tour;
  if (d > tour / 2) d -= tour;
  return d;
}

/* Cap interpole par le plus court chemin (350 -> 10 passe par 0), rendu dans [0, tour[ */
export function interpolerCap(ts, caps, t, ecartMax = Infinity, tour = 360) {
  const e = encadrer(ts, t, ecartMax);
  if (!e) return null;
  const [i, j, f] = e;
  const a = caps[i], b = caps[j];
  if (typeof a !== "number" || !Number.isFinite(a)) return null;
  const c = f === 0 || typeof b !== "number" || !Number.isFinite(b) ? a : a + ecartCap(a, b, tour) * f;
  return ((c % tour) + tour) % tour;
}

/* Cap moyen d'une tranche regroupee par le serveur, qui fait la moyenne des nombres :
 * une tranche qui passe par le nord a un min et un max a plus d'un demi-tour l'un de
 * l'autre, et une moyenne fausse (vers 180). On prend alors le milieu de l'arc qui passe
 * par le nord (approche, juste pour une tranche courte). */
export function capMoyen(mini, moy, maxi, tour = 360) {
  if (maxi - mini > tour / 2) return ((mini + maxi) / 2 + tour / 2) % tour;
  return moy;
}

/*
 * Horloge du rejeu sur [debut, fin] (ms de l'historique). `mur` est l'heure murale en ms
 * (performance.now() dans la page) : passee en argument, l'horloge se verifie sans attendre.
 * L'instant avance de (mur - repere) * vitesse en lecture ; il s'arrete a fin.
 */
export class Horloge {
  constructor(debut, fin, mur = 0) {
    this.debut = debut;
    this.fin = Math.max(debut, fin);
    this.vitesse = 1;
    this.enLecture = false;
    this.instantRepere = debut;
    this.murRepere = mur;
  }

  borner(t) { return Math.min(this.fin, Math.max(this.debut, t)); }

  instant(mur) {
    if (!this.enLecture) return this.instantRepere;
    return this.borner(this.instantRepere + (mur - this.murRepere) * this.vitesse);
  }

  finie(mur) { return this.instant(mur) >= this.fin; }

  _reperer(t, mur) {
    this.instantRepere = this.borner(t);
    this.murRepere = mur;
  }

  /* Lecture ; a la fin, reprend au debut */
  lire(mur) {
    const t = this.instant(mur);
    this._reperer(t >= this.fin ? this.debut : t, mur);
    this.enLecture = true;
  }

  pause(mur) {
    this._reperer(this.instant(mur), mur);
    this.enLecture = false;
  }

  choisirVitesse(vitesse, mur) {
    this._reperer(this.instant(mur), mur);
    this.vitesse = vitesse;
  }

  sauter(t, mur) { this._reperer(t, mur); }
}
