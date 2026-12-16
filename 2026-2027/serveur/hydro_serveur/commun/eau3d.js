/*
 * Eau animee autour du bateau de la vue 3D (calculs des vagues : houle.js). Un disque pose
 * sur l'eau de la carte, dans la scene de bateau3d.js, meme repere : metres autour du bateau,
 * x est, y haut, z sud.
 *   - il laisse voir la carte dessous (la trace) et s'efface vers son bord : pas de couture ;
 *   - il n'existe que sur l'eau de la carte : un masque est dessine d'apres ses polygones ;
 *   - en moyenne, il a la couleur de l'eau de la carte (couleurEau).
 * Plus loin, mer3d.js prend le relais.
 */
import * as THREE from "./lib/three/three.module.js";
import { Suivi, VAGUES, penteMer } from "./houle.js";

export const RAYON_M = 95;
const ANNEAUX = 72, PARTS = 96;
const LONGUEUR_TANGAGE = 2.1, LONGUEUR_ROULIS = 1.5;      // vagues portees, en longueurs de bateau
const ECHELLE = { pleine: 1.6, nulle: 3.2 };   // bateau agrandi (vu de loin) : plus de vagues
const MASQUE_PX = 256, MASQUE_M = 256;         // un pixel par metre
const MASQUE_PAS_M = 12, MASQUE_PERIODE_MS = 1000;

const SOMMETS = `
uniform vec4 vagues[${VAGUES.length}];      // kx, kz, phase, amplitude
uniform vec4 portee;                        // sin et cos du cap, k tangage, k roulis
uniform vec4 pentes;                        // s et q du tangage, s et q du roulis
uniform float echelle, leve;
uniform vec2 decalage;
uniform sampler2D masque;
varying vec3 ici;
varying float mer;
float hauteur(vec2 p, float d) {
  float h = 0.0;
  for (int i = 0; i < ${VAGUES.length}; i++) h += vagues[i].w * sin(dot(p, vagues[i].xy) + vagues[i].z);
  h *= (1.0 - 0.8 * exp(-d * d / 36.0)) * (1.0 - smoothstep(35.0, 80.0, d));
  float avant = p.x * portee.x - p.y * portee.y, droite = p.x * portee.y + p.y * portee.x;
  float a = avant * portee.z, b = droite * portee.w, e = d / (echelle * 17.0);
  e = 1.0 / (1.0 + e * e * e * e);
  return h + e * ((pentes.x * sin(a) - pentes.y * cos(a)) / portee.z
                + (pentes.z * sin(b) - pentes.w * cos(b)) / portee.w);
}
void main() {
  vec2 p = position.xz;
  mer = smoothstep(0.25, 0.9, texture2D(masque, (p + decalage) / ${MASQUE_M.toFixed(1)} + 0.5).r);
  ici = vec3(p.x, leve + hauteur(p, length(p)) * mer, p.y);
  gl_Position = projectionMatrix * modelViewMatrix * vec4(ici, 1.0);
}`;

const POINTS = `
uniform vec4 vagues[${VAGUES.length}];
uniform vec4 portee, pentes;
uniform float echelle, opacite, force;
uniform vec3 oeil, soleil, couleur;
uniform vec4 glisse;                        // decalages des deux passages de la texture
uniform sampler2D rides;
varying vec3 ici;
varying float mer;
const vec3 HORIZON = vec3(0.84, 0.91, 0.96), ZENITH = vec3(0.30, 0.58, 0.86);
vec3 eclairer(vec3 n, vec3 v) {
  float f = pow(1.0 - max(dot(n, v), 0.0), 4.0);
  vec3 r = reflect(-v, n);
  vec3 fond = couleur * (0.62 + 0.40 * max(dot(n, soleil), 0.0));
  return mix(fond, mix(HORIZON, ZENITH, smoothstep(0.0, 0.7, r.y)), 0.72 * f);
}
void main() {
  vec2 p = ici.xz;
  float d = length(p);
  vec2 pente = vec2(0.0);
  for (int i = 0; i < ${VAGUES.length}; i++)
    pente += vagues[i].xy * vagues[i].w * cos(dot(p, vagues[i].xy) + vagues[i].z);
  pente *= 1.0 - 0.8 * exp(-d * d / 36.0);
  vec2 av = vec2(portee.x, -portee.y), dr = vec2(portee.y, portee.x);
  float a = dot(p, av) * portee.z, b = dot(p, dr) * portee.w, e = d / (echelle * 17.0);
  e = 1.0 / (1.0 + e * e * e * e);
  pente += e * (av * (pentes.x * cos(a) + pentes.y * sin(a)) + dr * (pentes.z * cos(b) + pentes.w * sin(b)));
  vec2 petites = texture2D(rides, p / 9.0 + glisse.xy).rg + texture2D(rides, p.yx / 4.1 + glisse.zw).rg - 1.0;
  // au loin, les rides se confondent : sinon la texture se verrait se repeter
  float loin = distance(oeil, ici) / 55.0;
  pente += petites * (0.17 + 0.5 * force) / (1.0 + loin * loin);
  vec3 n = normalize(vec3(-pente.x, 1.0, -pente.y)), v = normalize(oeil - ici);
  // ecart avec une eau plate : en moyenne, la couleur de la carte
  vec3 c = couleur + 1.25 * (eclairer(n, v) - eclairer(vec3(0.0, 1.0, 0.0), v));
  float eclat = 0.55 * pow(max(dot(reflect(-v, n), soleil), 0.0), 90.0);
  float crete = smoothstep(0.17, 0.34, length(pente)) * 0.16;
  c += eclat + crete;
  float bord = (1.0 - smoothstep(${(RAYON_M * 0.35).toFixed(1)}, ${(RAYON_M * 0.97).toFixed(1)}, d)) * mer * opacite;
  // la carte reste visible dessous : c est compense de ce qu'elle apporte deja
  float voile = 0.45;
  gl_FragColor = vec4(clamp((c - (1.0 - voile) * couleur) / voile, 0.0, 1.0), voile * bord);
  if (gl_FragColor.a < 0.004) discard;
}`;

/* Disque plus fin pres du bateau */
function disque() {
  const sommets = [0, 0, 0], faces = [];
  for (let i = 1; i <= ANNEAUX; i++) {
    const r = RAYON_M * (i / ANNEAUX) ** 1.7;
    for (let j = 0; j < PARTS; j++) {
      const a = (2 * Math.PI * j) / PARTS;
      sommets.push(r * Math.cos(a), 0, r * Math.sin(a));
    }
  }
  const n = (i, j) => (i === 0 ? 0 : 1 + (i - 1) * PARTS + (j % PARTS));
  for (let i = 0; i < ANNEAUX; i++) {
    for (let j = 0; j < PARTS; j++) {
      if (i) faces.push(n(i, j), n(i + 1, j), n(i, j + 1));
      faces.push(n(i, j + 1), n(i + 1, j), n(i + 1, j + 1));
    }
  }
  const g = new THREE.BufferGeometry();
  g.setAttribute("position", new THREE.Float32BufferAttribute(sommets, 3));
  g.setIndex(faces);
  return g;
}

/* Texture de petites rides, calculee : pentes d'une somme d'ondes qui se raccordent d'un bord
 * a l'autre. Tirage fixe : la meme a chaque fois. */
function creerRides() {
  const N = 256, ondes = [];
  let graine = 7;
  const hasard = () => (graine = (graine * 16807) % 2147483647) / 2147483647;
  while (ondes.length < 36) {
    const i = Math.round((hasard() - 0.5) * 34), j = Math.round((hasard() - 0.5) * 34), m = Math.hypot(i, j);
    if (m < 2.5 || m > 17 || i + 0.6 * j < -4) continue;     // plutot dans un sens, comme le vent
    ondes.push({ i, j, a: m ** -0.35 / m, phase: hasard() * 2 * Math.PI });
  }
  const x = new Float32Array(N * N), z = new Float32Array(N * N);
  let carre = 0;
  for (let l = 0; l < N; l++) {
    for (let c = 0; c < N; c++) {
      let px = 0, pz = 0;
      for (const o of ondes) {
        const v = o.a * Math.cos((2 * Math.PI * (o.i * c + o.j * l)) / N + o.phase);
        px += o.i * v; pz += o.j * v;
      }
      x[l * N + c] = px; z[l * N + c] = pz;
      carre += px * px + pz * pz;
    }
  }
  const ampli = 127 / (3 * Math.sqrt(carre / (N * N))), octets = new Uint8Array(N * N * 4);
  for (let k = 0; k < N * N; k++) {
    octets[4 * k] = Math.min(255, Math.max(0, 127.5 + x[k] * ampli));
    octets[4 * k + 1] = Math.min(255, Math.max(0, 127.5 + z[k] * ampli));
    octets[4 * k + 3] = 255;
  }
  const t = new THREE.DataTexture(octets, N, N);
  t.wrapS = t.wrapT = THREE.RepeatWrapping;
  t.magFilter = THREE.LinearFilter;
  t.minFilter = THREE.LinearMipmapLinearFilter;
  t.generateMipmaps = true;
  t.anisotropy = 4;
  t.needsUpdate = true;
  return t;
}

/* Ou est l'eau autour d'un point, d'apres les tuiles deja chargees par la carte. Un carre de
 * px pixels ; reduit : l'image sert aussi en plus petit (vue de loin) */
export class Masque {
  constructor(px, reduit = false) {
    this.px = px;
    this.metres = 0;
    this.toile = document.createElement("canvas");
    this.toile.width = this.toile.height = px;
    this.ctx = this.toile.getContext("2d", { willReadFrequently: !reduit });
    this.texture = new THREE.CanvasTexture(this.toile);
    this.texture.flipY = false;
    this.texture.generateMipmaps = reduit;
    this.texture.minFilter = reduit ? THREE.LinearMipmapLinearFilter : THREE.LinearFilter;
    this.centre = null;          // { x, y } Mercator, et u : unites par metre
    this.vu = -Infinity;
    this.aRefaire = true;        // des tuiles sont arrivees
  }

  /* Decalage du bateau dans le masque, en metres (est, sud) */
  decalage(m) {
    return this.centre ? [(m.x - this.centre.x) / this.centre.u, (m.y - this.centre.y) / this.centre.u] : [1e6, 1e6];
  }

  suivre(carte, m, u, maintenant) {
    const [dx, dz] = this.decalage(m);
    const loin = Math.hypot(dx, dz);
    if (loin < MASQUE_PAS_M && !this.aRefaire) return;
    if (loin < MASQUE_M / 4 && maintenant - this.vu < MASQUE_PERIODE_MS) return;
    this.vu = maintenant;
    this.aRefaire = false;
    this.dessiner(carte, m, u, MASQUE_M);
    this.pixels = this.ctx.getImageData(0, 0, this.px, this.px).data;
  }

  dessiner(carte, m, u, metres) {
    this.centre = { x: m.x, y: m.y, u };
    this.metres = metres;
    const c = this.ctx;
    c.globalCompositeOperation = "source-over";
    c.fillStyle = "#000";
    c.fillRect(0, 0, this.px, this.px);
    if (carte.getSource("fond")) {
      this.remplir(carte, "water", undefined, "#fff");
      this.remplir(carte, "landuse", ["==", ["get", "kind"], "pier"], "#000");
    }
    this.texture.needsUpdate = true;
  }

  remplir(carte, couche, filter, couleur) {
    const c = this.ctx, { x: cx, y: cy, u } = this.centre;
    const px = this.px / (this.metres * u), milieu = this.px / 2;
    c.fillStyle = couleur;
    for (const { geometry: g } of carte.querySourceFeatures("fond", { sourceLayer: couche, filter })) {
      const polygones = g.type === "Polygon" ? [g.coordinates] : g.type === "MultiPolygon" ? g.coordinates : [];
      for (const anneaux of polygones) {
        let x0 = Infinity, x1 = -Infinity, y0 = Infinity, y1 = -Infinity;
        const traces = anneaux.map((anneau) => anneau.map(([lon, lat]) => {
          const x = milieu + ((lon + 180) / 360 - cx) * px;
          const y = milieu + ((1 - Math.asinh(Math.tan((lat * Math.PI) / 180)) / Math.PI) / 2 - cy) * px;
          if (x < x0) x0 = x; if (x > x1) x1 = x; if (y < y0) y0 = y; if (y > y1) y1 = y;
          return [x, y];
        }));
        if (x1 < 0 || y1 < 0 || x0 > this.px || y0 > this.px) continue;
        c.beginPath();
        for (const t of traces) { t.forEach(([x, y], i) => (i ? c.lineTo(x, y) : c.moveTo(x, y))); c.closePath(); }
        c.fill("evenodd");
      }
    }
  }

  /* 1 si ce point (metres est, sud dans le masque) est sur l'eau */
  eau([dx, dz]) {
    const x = Math.floor(MASQUE_PX / 2 + (dx * MASQUE_PX) / MASQUE_M);
    const y = Math.floor(MASQUE_PX / 2 + (dz * MASQUE_PX) / MASQUE_M);
    if (!this.pixels || x < 0 || y < 0 || x >= MASQUE_PX || y >= MASQUE_PX) return 0;
    return this.pixels[4 * (y * MASQUE_PX + x)] / 255;
  }
}

const lisse = (v) => { const t = Math.min(1, Math.max(0, v)); return t * t * (3 - 2 * t); };

export function creerEau(longueur, versSoleil, couleurEau) {
  const masque = new Masque(MASQUE_PX);
  const uniforms = {
    vagues: { value: VAGUES.map((v) => new THREE.Vector4(v.kx, v.kz, 0, 0)) },
    portee: { value: new THREE.Vector4(0, 1, 1, 1) }, pentes: { value: new THREE.Vector4() },
    echelle: { value: 1 }, leve: { value: 0 }, opacite: { value: 0 }, force: { value: 0 },
    decalage: { value: new THREE.Vector2(1e6, 1e6) }, glisse: { value: new THREE.Vector4() },
    oeil: { value: new THREE.Vector3() }, soleil: { value: versSoleil.clone().normalize() },
    couleur: { value: new THREE.Vector3(...[1, 3, 5].map((i) => parseInt(couleurEau.slice(i, i + 2), 16) / 255)) },
    masque: { value: masque.texture }, rides: { value: creerRides() },
  };
  // CustomBlending sans "transparent" : dessinee avant le bateau, dont elle cache la carene
  const objet = new THREE.Mesh(disque(), new THREE.ShaderMaterial({ uniforms, vertexShader: SOMMETS,
    fragmentShader: POINTS, side: THREE.DoubleSide, blending: THREE.CustomBlending,
    blendSrc: THREE.SrcAlphaFactor, blendDst: THREE.OneMinusSrcAlphaFactor,
    blendSrcAlpha: THREE.ZeroFactor, blendDstAlpha: THREE.OneFactor }));     // la page ne doit pas transparaitre
  objet.renderOrder = -1;
  objet.frustumCulled = false;
  objet.visible = false;

  const tangage = new Suivi(), roulis = new Suivi();
  let voulue = false;
  let mesure = null, mesureA = -Infinity;       // derniere mesure, et quand elle a change
  let origine = null;
  let dernier = 0, pas = 0, temps = 0;
  let montee = null, montees = 0;               // hauteur mesuree (m), et sa taille recente
  let sousBateau = 0;                           // 0 : a terre, 1 : sur l'eau

  return {
    objet,
    rides: uniforms.rides.value,
    couleur: uniforms.couleur.value,
    get voulue() { return voulue; },
    vouloir(oui) { voulue = oui; masque.aRefaire = true; },
    tuiles() { masque.aRefaire = true; },
    mesurer(position, cap, r, t, h) {
      const n = [position.lon, position.lat, cap, r, t, h];
      if (mesure && n.every((v, i) => v === mesure[i])) return;
      mesure = n;
      const maintenant = performance.now(), dt = (maintenant - mesureA) / 1000;
      mesureA = maintenant;
      tangage.avancer(t, dt);
      roulis.avancer(r === null ? null : -r, dt);        // gite a tribord : l'eau descend a droite
      montee = h;
      montees += ((h ?? 0) ** 2 - montees) * (1 - Math.exp(-Math.min(dt, 2) / 4));
      if (typeof cap === "number") {
        uniforms.portee.value.x = Math.sin((cap * Math.PI) / 180);
        uniforms.portee.value.y = Math.cos((cap * Math.PI) / 180);
      }
    },
    /* A chaque image, avec ou sans bateau : le temps passe */
    passer() {
      const maintenant = performance.now();
      const dt = dernier ? Math.min((maintenant - dernier) / 1000, 0.1) : 0;
      dernier = maintenant;
      if (voulue) temps += dt;
      pas = dt;
      return { temps, force: penteMer(Math.hypot(tangage.agitation, 0.5 * roulis.agitation)) };
    },
    /* A chaque image avec bateau : regle l'eau et rend { hauteur } du bateau, { opaque } si elle cache la
     * carene, { opacite } du disque. m : position Mercator, u : unites par metre. */
    avancer(carte, m, u, echelle, matriceInverse) {
      const rien = { hauteur: (montee ?? 0) * echelle, opaque: false, opacite: 0 };
      const vue = 1 - lisse((echelle - ECHELLE.pleine) / (ECHELLE.nulle - ECHELLE.pleine));
      objet.visible = false;
      if (!voulue || vue <= 0) return rien;
      const dt = pas;

      masque.suivre(carte, m, u, performance.now());
      const ecart = masque.decalage(m);
      sousBateau += (masque.eau(ecart) - sousBateau) * (dt ? 1 - Math.exp(-dt / 0.4) : 1);
      // les vagues s'aplatissent avant que l'eau s'efface : la carene reste cachee
      const opacite = lisse(vue * 2.5), ampleur = lisse((vue - 0.4) / 0.6);

      origine ??= { x: m.x, y: m.y };
      const est = (m.x - origine.x) / u, sud = (m.y - origine.y) / u;
      const pente = penteMer(Math.hypot(tangage.agitation, 0.5 * roulis.agitation)) * ampleur;
      let creux = 0;
      VAGUES.forEach((v, i) => {
        const w = uniforms.vagues.value[i];
        w.z = (v.kx * est + v.kz * sud - v.w * temps) % (2 * Math.PI);
        w.w = (Math.SQRT2 * pente * v.poids) / v.k;
        creux += w.w;
      });
      const kt = (2 * Math.PI) / (longueur * LONGUEUR_TANGAGE * echelle);
      const kr = (2 * Math.PI) / (longueur * LONGUEUR_ROULIS * echelle);
      uniforms.portee.value.z = kt;
      uniforms.portee.value.w = kr;
      // l'eau monte avec le bateau : de la hauteur mesuree, sinon de celle de la vague
      const qt = montee === null ? tangage.q : -montee * echelle * kt, qr = montee === null ? roulis.q : 0;
      uniforms.pentes.value.set(tangage.s, qt, roulis.s, qr).multiplyScalar(ampleur);
      // l'eau est relevee : sinon ses creux passeraient sous celle de la carte
      const leve = ampleur * Math.min(1.2 * echelle, 0.7 * creux + 2 * (tangage.agitation / kt + roulis.agitation / kr + Math.sqrt(montees) * echelle));
      uniforms.leve.value = leve + 0.05;
      uniforms.echelle.value = echelle;
      uniforms.opacite.value = opacite;
      uniforms.force.value = pente;
      uniforms.decalage.value.set(...ecart);
      const g = (v) => v - Math.floor(v);
      uniforms.glisse.value.set(g(est / 9 + temps * 0.055), g(sud / 9 + temps * 0.03),
        g(sud / 4.1 - temps * 0.05), g(est / 4.1 + temps * 0.07));
      // l'oeil est le point que la camera projette sur lui-meme : (0, 0, 1, 0)
      const o = new THREE.Vector4(0, 0, 1, 0).applyMatrix4(matriceInverse);
      uniforms.oeil.value.set(o.x / o.w, o.y / o.w, o.z / o.w);

      objet.visible = true;
      return { opacite, opaque: sousBateau > 0.5 && opacite > 0.9,
        hauteur: sousBateau * leve + (montee !== null ? montee * echelle
          : -sousBateau * ampleur * (qt / kt + qr / kr)) };
    },
  };
}
