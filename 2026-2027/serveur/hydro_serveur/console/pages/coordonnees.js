/*
 * Lecture de coordonnees GPS ecrites par des humains, sans DOM (verifie par
 * verif/coordonnees.html). Une balise par ligne : un nom facultatif, puis latitude et
 * longitude. Formes lues :
 *   Bouée 1 ; 43.7350 ; 7.4250        degres
 *   43,7350 7,4250                    virgule decimale
 *   43°44.100'N 7°25.500'E            degres et minutes
 *   N 43°44'06.0" E 7°25'30.0"        degres, minutes, secondes
 * Une ecriture qui peut se lire de deux facons est refusee : une balise mal placee est pire.
 */
const VALEUR = String.raw`[+-]?\d+(?:\.\d+)?(?:\s*°(?:\s*\d+(?:\.\d+)?\s*'(?:\s*\d+(?:\.\d+)?\s*")?)?)?`;
// O : ouest ; E et W comme en anglais
const COORDONNEE = new RegExp(String.raw`(?<![\p{L}\d.])(?:([NSEOW])\s*(${VALEUR})|(${VALEUR})(?:\s*([NSEOW]))?)(?![\p{L}\d.°'"])`, "giu");

function degres(texte) {
  const [d, m = 0, s = 0] = texte.match(/\d+(?:\.\d+)?/g).map(Number);
  if (m >= 60 || s >= 60) return null;
  return (texte.trim().startsWith("-") ? -1 : 1) * (d + m / 60 + s / 3600);
}

/* { nom, lat, lon }, nom "" s'il n'y en a pas ; ou { erreur } */
export function lireLigne(ligne) {
  let t = ligne.trim().replace(/[′’‘´`]/g, "'").replace(/[″“”]|''/g, '"').replace(/º/g, "°").replace(/−/g, "-");
  if (!/\d\.\d/.test(t)) t = t.replace(/(\d),(\d)/g, "$1.$2");
  const toutes = [...t.matchAll(COORDONNEE)];
  const lues = toutes.slice(-2);
  if (lues.length < 2) return { erreur: "latitude et longitude attendues" };
  const fin = (m) => m.index + m[0].length;
  const entre = t.slice(fin(lues[0]), lues[1].index), apres = t.slice(fin(lues[1]));
  const lettree = (m) => !!(m[1] || m[4]);
  if (/\d/.test(entre + apres) || lettree(lues[0]) !== lettree(lues[1]) || toutes.slice(0, -2).some((m) => /[.°]/.test(m[0]))) {
    return { erreur: "écriture ambiguë : deux nombres attendus, ou des degrés suivis de °" };
  }
  const [a, b] = lues.map((m) => {
    const lettre = (m[1] || m[4] || "").toUpperCase();
    const v = degres(m[2] ?? m[3]);
    return { lettre, v: v === null ? null : "SOW".includes(lettre) && lettre ? -Math.abs(v) : v };
  });
  if (a.v === null || b.v === null) return { erreur: "minutes ou secondes au-delà de 60" };
  const axe = (c) => (c.lettre ? ("NS".includes(c.lettre) ? "lat" : "lon") : null);
  if (axe(a) && axe(a) === axe(b)) return { erreur: "deux fois la même direction (N/S puis E/O attendus)" };
  const inverse = axe(a) === "lon" || axe(b) === "lat";
  const [lat, lon] = inverse ? [b.v, a.v] : [a.v, b.v];
  if (Math.abs(lat) > 85) return { erreur: "latitude hors limites" };
  if (Math.abs(lon) > 180) return { erreur: "longitude hors limites" };
  const nom = t.slice(0, lues[0].index).replace(/^[\s;,:\t]+|[\s;,:(\t]+$/g, "");
  return { nom, lat, lon };
}

/* Plusieurs lignes : { balises, erreurs: ["ligne 3 : ..."] } ; les lignes vides sont sautees */
export function lireLignes(texte) {
  const balises = [], erreurs = [];
  texte.split(/\r?\n/).forEach((ligne, i) => {
    if (!ligne.trim()) return;
    const r = lireLigne(ligne);
    if (r.erreur) erreurs.push(`ligne ${i + 1} : ${r.erreur}`); else balises.push(r);
  });
  return { balises, erreurs };
}

/* 43,73500° N 7,42500° E : a lire ; ecrire() : a remettre dans le champ */
export function montrer(lat, lon) {
  const un = (v, plus, moins) => Math.abs(v).toFixed(5).replace(".", ",") + "° " + (v < 0 ? moins : plus);
  return un(lat, "N", "S") + "  " + un(lon, "E", "O");
}
export function ecrire(lat, lon) { return lat.toFixed(6) + " ; " + lon.toFixed(6); }
