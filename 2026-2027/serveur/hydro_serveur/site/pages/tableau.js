/* Instruments sous la carte, bandeau d'etat et panneau des batteries. Valeur inconnue : null. */
import { T, nombre } from "./textes.js";

const NOEUDS = 1.943844;      // m/s -> noeuds
const $ = (id) => document.getElementById(id);

export function texte(el, v) { if (el.textContent !== v) el.textContent = v; }

function montrer(nom, valeur, detail = "") {
  texte($("valeur-" + nom), valeur ?? "—");
  texte($("detail-" + nom), valeur === null ? "" : detail);
}

/* genre : "direct", "perdu", "rejeu" ou "" */
export function etat(message, genre = "") {
  texte($("etat"), message);
  $("etat").className = "etat " + genre;
}

/* vitesse en m/s, angles en degres (cap 0-360 ; roulis > 0 tribord ; tangage > 0 avant haut) */
export function instruments({ vitesse = null, cap = null, roulis = null, tangage = null }) {
  montrer("vitesse", vitesse === null ? null : `${nombre(vitesse * NOEUDS, 1)} ${T.noeuds}`,
    vitesse === null ? "" : `${nombre(vitesse * 3.6, 1)} ${T.kmh}`);
  montrer("cap", cap === null ? null : `${Math.round(cap) % 360}°`,
    cap === null ? "" : T.vents[Math.round(cap / 22.5) % 16]);
  const angle = (v, plus, moins) => {
    const r = v === null ? 0 : Math.round(v);
    return [v === null ? null : Math.abs(r) + "°", r > 0 ? plus : r < 0 ? moins : T.aPlat];
  };
  montrer("roulis", ...angle(roulis, T.tribord, T.babord));
  montrer("tangage", ...angle(tangage, T.avantHaut, T.avantBas));
}

let lignesBatteries = "";

/* liste : [{nom, c}], max en degres C ; null : le panneau disparait */
export function batteries(liste, max) {
  $("batteries").hidden = !liste;
  if (!liste) return;
  const lignes = [[T.plusHaute, max, "max"], ...liste.map((b) => [b.nom, b.c, ""])]
    .map(([nom, c, classe]) => [nom, `${nombre(c, 1)} °C`, classe]);
  const cle = JSON.stringify(lignes);
  if (cle === lignesBatteries) return;
  lignesBatteries = cle;
  $("liste-batteries").replaceChildren(...lignes.flatMap(([nom, valeur, classe]) => {
    const dt = document.createElement("dt"), dd = document.createElement("dd");
    dt.textContent = nom;
    dd.textContent = valeur;
    dt.className = dd.className = classe;
    return [dt, dd];
  }));
}

export function preparerTableau() {
  const bouton = $("bouton-batteries"), panneau = $("panneau-batteries");
  bouton.addEventListener("click", () => {
    panneau.hidden = !panneau.hidden;
    bouton.setAttribute("aria-expanded", String(!panneau.hidden));
  });
}
