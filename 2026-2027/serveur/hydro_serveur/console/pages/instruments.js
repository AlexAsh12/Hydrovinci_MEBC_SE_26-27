/*
 * Instruments du direct : vitesse, cap, roulis, tangage, hauteur, energie, temperatures, position.
 * Unites des evenements du bateau (comme pi0/web/tableau.js) : imu en 0,01 deg ; vitesse
 * et gps.vit en m/s ; power en mV, mA, mW ; bms tension en 0,01 V, courant en 0,01 A, soc
 * en 0,1 %, temps en 0,1 degC ; temp sondes en 0,01 degC.
 * hauteur en m, calculee par lissage.js.
 * Le texte n'est touche que s'il change.
 */
export const NOEUDS = 1.943844;   // m/s -> noeuds
const PERIME_MS = 5000;
const TEMP_INVALIDE = -32768;
const SEUIL_CHAUD_C = 60;
const CARDINAUX = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSO", "SO", "OSO", "O", "ONO", "NO", "NNO"];
const SOURCES_VITESSE = { "gps+imu": "GPS + IMU", gps: "GPS seul", imu: "IMU seule : GPS perdu" };

function texte(el, v) { if (el.textContent !== v) el.textContent = v; }
function signe(v, decimales) { return (v > 0 ? "+" : "") + v.toFixed(decimales); }
function cardinal(deg) { return CARDINAUX[Math.round(deg / 22.5) % 16]; }
export function formatCap(deg) { return String(Math.round(deg) % 360).padStart(3, "0") + "°"; }

function element(parent, balise, classe, contenu) {
  const el = document.createElement(balise);
  if (classe) el.className = classe;
  if (contenu !== undefined) el.textContent = contenu;
  parent.append(el);
  return el;
}

function tuile(conteneur, titre, large = false) {
  const t = element(conteneur, "div", "instrument" + (large ? " large" : ""));
  element(t, "div", "titre", titre);
  return { tuile: t, valeur: element(t, "div", "valeur", "—"), detail: element(t, "div", "detail", "") };
}

/* Liste "nom : valeur" recreee seulement quand ses lignes changent */
function liste(parent) {
  const dl = element(parent, "dl");
  let cles = "";
  let cellules = [];
  return (lignes) => {   // [[nom, valeur, classe], ...]
    const nouvelles = lignes.map((l) => l[0]).join("|");
    if (nouvelles !== cles) {
      cles = nouvelles;
      dl.replaceChildren();
      cellules = lignes.map((l) => { element(dl, "dt", "", l[0]); return element(dl, "dd"); });
    }
    lignes.forEach((l, i) => {
      texte(cellules[i], l[1]);
      if (cellules[i].className !== (l[2] || "")) cellules[i].className = l[2] || "";
    });
  };
}

export function creerInstruments(conteneur) {
  conteneur.replaceChildren();
  const vitesse = tuile(conteneur, "Vitesse");
  const cap = tuile(conteneur, "Cap");
  const roulis = tuile(conteneur, "Roulis");
  const tangage = tuile(conteneur, "Tangage");
  const hauteur = tuile(conteneur, "Montée et descente", true);
  const energie = tuile(conteneur, "Énergie", true);
  const barres = element(energie.tuile, "div");
  const listeEnergie = liste(energie.tuile);
  const temperatures = tuile(conteneur, "Températures", true);
  const listeTemp = liste(temperatures.tuile);
  const position = tuile(conteneur, "Position", true);
  position.valeur.style.fontSize = "1.05em";
  const barresBms = {};

  function frais(ev, maintenant) {
    return ev && typeof ev.ts === "number" && maintenant - ev.ts < PERIME_MS;
  }
  function perime(t, ...evs) {
    t.tuile.classList.toggle("perime", !evs.some((ev) => ev !== undefined && ev.frais));
  }

  function barreBms(id, soc) {
    if (!barresBms[id]) {
      const ligne = element(barres, "div", "ligne");
      const nom = element(ligne, "span", "detail", "BMS " + id);
      const b = element(element(ligne, "div", "barre"), "span");
      b.parentElement.style.flex = "1";
      barresBms[id] = { nom, b };
    }
    const { nom, b } = barresBms[id];
    texte(nom, "BMS " + id + " · " + (soc === null ? "—" : soc.toFixed(1) + " %"));
    const largeur = soc === null ? "0%" : Math.max(0, Math.min(100, soc)) + "%";
    if (b.style.width !== largeur) b.style.width = largeur;
    b.classList.toggle("critique", soc !== null && soc < 15);
    b.classList.toggle("bas", soc !== null && soc >= 15 && soc < 30);
  }

  function maj(derniers, maintenant) {
    const ev = (cle) => {
      const e = derniers.get(cle);
      return e ? { ...e, frais: frais(e, maintenant) } : undefined;
    };
    const imu = ev("imu"), gps = ev("gps"), vit = ev("vitesse"), power = ev("power");
    const temp = ev("temp"), bms = [ev("bms1"), ev("bms2")];
    const gpsOk = gps && gps.fix;

    // vitesse : estimation GPS + IMU du bateau, sinon vitesse GPS
    if (vit && vit.src !== "aucune") {
      texte(vitesse.valeur, (vit.ms * NOEUDS).toFixed(1) + " nd");
      texte(vitesse.detail, vit.ms.toFixed(2) + " m/s · " + (SOURCES_VITESSE[vit.src] || vit.src) +
        (vit.sigma >= 0 ? " ± " + (vit.sigma * NOEUDS).toFixed(1) + " nd" : ""));
      perime(vitesse, vit);
    } else if (gpsOk) {
      texte(vitesse.valeur, (gps.vit * NOEUDS).toFixed(1) + " nd");
      texte(vitesse.detail, gps.vit.toFixed(2) + " m/s · GPS");
      perime(vitesse, gps);
    } else {
      texte(vitesse.valeur, "—");
      texte(vitesse.detail, "vitesse inconnue");
      perime(vitesse);
    }

    // cap : IMU, sinon route GPS
    if (imu) {
      const c = imu.cap / 100;
      texte(cap.valeur, formatCap(c) + " " + cardinal(c));
      texte(cap.detail, "IMU" + (imu.incertitude >= 0 ? " ± " + (imu.incertitude / 100).toFixed(1) + "°" : "") +
        (gpsOk && gps.cap >= 0 ? " · route GPS " + formatCap(gps.cap) : ""));
      perime(cap, imu);
      const r = imu.roulis / 100, t = imu.tangage / 100;
      texte(roulis.valeur, signe(r, 1) + "°");
      texte(roulis.detail, Math.abs(r) < 0.5 ? "à plat" : r > 0 ? "gîte tribord" : "gîte bâbord");
      perime(roulis, imu);
      texte(tangage.valeur, signe(t, 1) + "°");
      texte(tangage.detail, Math.abs(t) < 0.5 ? "à plat" : t > 0 ? "avant haut" : "avant bas");
      perime(tangage, imu);
    } else if (gpsOk && gps.cap >= 0) {
      texte(cap.valeur, formatCap(gps.cap) + " " + cardinal(gps.cap));
      texte(cap.detail, "route GPS");
      perime(cap, gps);
    }

    // hauteur autour de la moyenne : seulement les mouvements de quelques secondes
    const h = ev("hauteur");
    texte(hauteur.valeur, h && h.m !== null ? signe(Math.round(h.m * 100) || 0, 0) + " cm" : "—");
    texte(hauteur.detail, h ? "autour de la moyenne, d'après l'accélération" : "centrale inertielle muette");
    perime(hauteur, h);

    // energie : mesure de puissance et BMS
    const lignes = [];
    if (power) {
      lignes.push(["Tension", (power.mv / 1000).toFixed(2) + " V"]);
      lignes.push(["Courant", signe(power.ma / 1000, 1) + " A"]);
      lignes.push(["Puissance", (power.mw / 1000).toFixed(0) + " W"]);
    }
    let charge = null;
    bms.forEach((b, i) => {
      if (!b) return;
      const soc = b.ok ? b.soc / 10 : null;
      barreBms(i + 1, soc);
      if (soc !== null) charge = charge === null ? soc : Math.min(charge, soc);
      if (b.ok) {
        lignes.push(["BMS " + (i + 1), (b.tension / 100).toFixed(2) + " V · " + signe(b.courant / 100, 1) + " A"]);
      } else {
        lignes.push(["BMS " + (i + 1), "hors ligne"]);
      }
    });
    listeEnergie(lignes);
    texte(energie.valeur, power ? (power.mw / 1000).toFixed(0) + " W" : charge !== null ? charge.toFixed(0) + " %" : "—");
    texte(energie.detail, charge !== null ? "charge la plus basse : " + charge.toFixed(1) + " %" : "");
    perime(energie, power, ...bms);

    // temperatures : sondes, puis la plus haute des BMS
    const lignesT = [];
    let maxi = null;
    if (temp && Array.isArray(temp.sondes)) {
      const sondes = temp.sondes.slice().sort((a, b) => (a.nom || "~" + a.rom).localeCompare(b.nom || "~" + b.rom));
      for (const s of sondes) {
        const valide = s.c !== TEMP_INVALIDE;
        const c = s.c / 100;
        if (valide) maxi = maxi === null ? c : Math.max(maxi, c);
        lignesT.push([s.nom || s.rom, valide ? c.toFixed(1) + " °C" : "erreur",
          !valide || c >= SEUIL_CHAUD_C ? "chaud" : ""]);
      }
    }
    bms.forEach((b, i) => {
      if (!b || !b.ok || !Array.isArray(b.temps)) return;
      const t = b.temps.filter((x) => x !== TEMP_INVALIDE);
      if (!t.length) return;
      const c = Math.max(...t) / 10;
      maxi = maxi === null ? c : Math.max(maxi, c);
      lignesT.push(["BMS " + (i + 1) + " (max)", c.toFixed(1) + " °C", c >= SEUIL_CHAUD_C ? "chaud" : ""]);
    });
    listeTemp(lignesT);
    texte(temperatures.valeur, maxi === null ? "—" : "max " + maxi.toFixed(1) + " °C");
    perime(temperatures, temp, ...bms);

    // position
    if (gpsOk) {
      texte(position.valeur, Math.abs(gps.lat).toFixed(5) + "° " + (gps.lat >= 0 ? "N" : "S") + "   " +
        Math.abs(gps.lon).toFixed(5) + "° " + (gps.lon >= 0 ? "E" : "O"));
      texte(position.detail, gps.heure ? "heure GPS " + gps.heure + " UTC" : "");
    } else {
      texte(position.valeur, "—");
      texte(position.detail, gps ? "pas de position GPS" : "");
    }
    perime(position, gpsOk ? gps : undefined);
  }

  return { maj };
}
