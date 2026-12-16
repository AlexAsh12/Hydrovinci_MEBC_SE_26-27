/*
 * Mer animee au loin, pour la vue 3D : un grand carre pose sur l'eau de la carte, jusqu'a la
 * brume, et qui reste quand on dezoome. Le disque detaille d'eau3d.js vient par-dessus, pres
 * du bateau.
 *   - le motif est celui des rides du disque, repete ; il grossit avec la distance, deux
 *     tailles fondues l'une dans l'autre : on voit autant de vagues de pres que de loin ;
 *   - ne change que l'eclairage de l'eau : la trace et la brume restent visibles ;
 *   - pas de relief de vague : rien a calculer a part l'image.
 * Repere : metres autour du centre du masque, x est, y haut, z sud.
 */
import * as THREE from "./lib/three/three.module.js";
import { Masque } from "./eau3d.js";

const MASQUE_PX = 1024, CASES = 32;
const TAILLE = { min: 2400, parDistance: 16 };     // cote du carre, en distances de la camera
const PERIODE_MS = 700;                            // entre deux masques
const ECART_ALTITUDE_M = 4;                        // une autre eau (lac plus haut) : laissee telle quelle
const ZOOM = { nul: 8.5, plein: 10 };              // plus loin, ce n'est plus une vue de la mer
const OCTAVES = 13;                                // le motif double au plus autant de fois
const MOTIF = [9, 4.1];                            // metres, pres de la camera

const SOMMETS = `
uniform vec3 oeil;
uniform float taille;
varying vec2 p;
void main() {
  p = position.xz * taille;
  // un peu plus pres de l'oeil, au meme endroit de l'image : le relief de la carte, qui n'est
  // pas tout a fait plat sur l'eau, ne passe pas devant
  gl_Position = projectionMatrix * modelViewMatrix * vec4(mix(vec3(p.x, 0.0, p.y), oeil, 0.012), 1.0);
}`;

const POINTS = `
uniform vec3 oeil, soleil, couleur;
uniform float taille, temps, force, opacite;
uniform vec4 ancre;                         // ou est ce repere dans les deux motifs, en metres
uniform vec4 disque;                        // eau du bateau : centre, rayon, opacite
uniform sampler2D masque, rides;
varying vec2 p;
const vec3 HORIZON = vec3(0.84, 0.91, 0.96), ZENITH = vec3(0.30, 0.58, 0.86);
vec3 eclairer(vec3 n, vec3 v) {
  float f = pow(1.0 - max(dot(n, v), 0.0), 4.0);
  vec3 r = reflect(-v, n);
  vec3 fond = couleur * (0.62 + 0.40 * max(dot(n, soleil), 0.0));
  return mix(fond, mix(HORIZON, ZENITH, smoothstep(0.0, 0.7, r.y)), 0.72 * f);
}
vec2 motif(float octave, vec2 dx, vec2 dy) {
  float k = exp2(octave), t = temps * exp2(-0.35 * octave);
  vec2 a = (p + ancre.xy) / (${MOTIF[0].toFixed(1)} * k), b = (p.yx + ancre.zw) / (${MOTIF[1].toFixed(1)} * k);
  float ka = 1.0 / (${MOTIF[0].toFixed(1)} * k), kb = 1.0 / (${MOTIF[1].toFixed(1)} * k);
  return textureGrad(rides, a + t * vec2(0.055, 0.03), dx * ka, dy * ka).rg
       + textureGrad(rides, b + t * vec2(-0.05, 0.07), dx.yx * kb, dy.yx * kb).rg - 1.0;
}
void main() {
  vec2 dx = dFdx(p), dy = dFdy(p);
  float bord = 1.0 - smoothstep(0.25, 0.48, length(p) / taille);
  float mer = smoothstep(0.35, 0.8, texture2D(masque, p / taille + 0.5).r);
  float d = length(p - disque.xy) / disque.z;
  float place = bord * mer * opacite * (1.0 - disque.w * (1.0 - smoothstep(0.35, 0.97, d)));
  if (place < 0.004) discard;
  vec3 ici = vec3(p.x, 0.0, p.y), v = oeil - ici;
  float loin = length(v);
  v /= loin;
  float o = clamp(log2(loin / 55.0), 0.0, ${OCTAVES.toFixed(1)}), f = fract(o);
  f = f * f * (3.0 - 2.0 * f);
  // moyenne de deux motifs : plus plate que chacun, d'ou la division
  vec2 pente = mix(motif(floor(o), dx, dy), motif(floor(o) + 1.0, dx, dy), f) / sqrt(1.0 - 2.0 * f * (1.0 - f));
  pente *= 0.15 + 0.5 * force;
  vec3 n = normalize(vec3(-pente.x, 1.0, -pente.y));
  vec3 ecart = 1.25 * (eclairer(n, v) - eclairer(vec3(0.0, 1.0, 0.0), v));
  ecart += 0.55 * pow(max(dot(reflect(-v, n), soleil), 0.0), 90.0) + 0.16 * smoothstep(0.17, 0.34, length(pente));
  ecart *= place;
  // plus clair : ajoute a la carte ; plus sombre : la carte est attenuee d'autant
  vec3 moins = max(-ecart / couleur, 0.0);
  float a = clamp(max(moins.r, max(moins.g, moins.b)), 0.0, 1.0);
  gl_FragColor = vec4(clamp(ecart + a * couleur, 0.0, 1.0), a);
}`;

const lisse = (v) => { const t = Math.min(1, Math.max(0, v)); return t * t * (3 - 2 * t); };

/* MercatorCoordinate : classe de MapLibre ; rides et versSoleil : ceux d'eau3d.js */
export function creerMer(MercatorCoordinate, versSoleil, couleurEau, rides) {
  const masque = new Masque(MASQUE_PX, true);
  const petit = document.createElement("canvas");
  petit.width = petit.height = CASES;
  const lecture = petit.getContext("2d", { willReadFrequently: true });
  const uniforms = {
    oeil: { value: new THREE.Vector3() }, soleil: { value: versSoleil.clone().normalize() },
    couleur: { value: couleurEau }, taille: { value: 1 }, temps: { value: 0 }, force: { value: 0 },
    opacite: { value: 0 }, ancre: { value: new THREE.Vector4() },
    disque: { value: new THREE.Vector4(0, 0, 1, 0) },
    masque: { value: masque.texture }, rides: { value: rides },
  };
  const objet = new THREE.Mesh(new THREE.PlaneGeometry(1, 1).rotateX(-Math.PI / 2),
    new THREE.ShaderMaterial({ uniforms, vertexShader: SOMMETS, fragmentShader: POINTS,
      side: THREE.DoubleSide, depthWrite: false, blending: THREE.CustomBlending,
      blendSrc: THREE.OneFactor, blendDst: THREE.OneMinusSrcAlphaFactor,
      blendSrcAlpha: THREE.ZeroFactor, blendDstAlpha: THREE.OneFactor }));
  objet.frustumCulled = false;
  const scene = new THREE.Scene(), camera = new THREE.Camera(), local = new THREE.Matrix4();
  scene.add(objet);
  let aRefaire = true, vu = -Infinity;
  let repere = null;             // Mercator du centre du masque, a l'altitude de l'eau

  /* Altitude de l'eau la plus proche du centre ; les eaux d'une autre altitude sont effacees */
  function altitude(carte, centre, u) {
    lecture.drawImage(masque.toile, 0, 0, CASES, CASES);
    const { data } = lecture.getImageData(0, 0, CASES, CASES);
    const eaux = [];
    for (let l = 0; l < CASES; l++) {
      for (let c = 0; c < CASES; c++) {
        if (data[4 * (l * CASES + c)] < 200) continue;
        const dx = (c + 0.5) / CASES - 0.5, dz = (l + 0.5) / CASES - 0.5;
        const ll = new MercatorCoordinate(centre.x + dx * masque.metres * u, centre.y + dz * masque.metres * u).toLngLat();
        eaux.push({ c, l, loin: dx * dx + dz * dz, h: carte.queryTerrainElevation(ll) ?? 0 });
      }
    }
    if (!eaux.length) return 0;
    const h = eaux.reduce((a, b) => (b.loin < a.loin ? b : a)).h;
    const pas = MASQUE_PX / CASES;
    masque.ctx.fillStyle = "#000";
    for (const e of eaux) {
      if (Math.abs(e.h - h) > ECART_ALTITUDE_M) masque.ctx.fillRect(e.c * pas, e.l * pas, pas, pas);
    }
    return h;
  }

  function suivre(carte, distance) {
    const maintenant = performance.now();
    const metres = 2 ** Math.ceil(Math.log2(Math.max(TAILLE.min, TAILLE.parDistance * distance)));
    const centre = MercatorCoordinate.fromLngLat(carte.getCenter());
    const ecart = repere ? Math.hypot(centre.x - repere.x, centre.y - repere.y) / repere.u : Infinity;
    if (!aRefaire && metres === masque.metres && ecart < metres / 16) return;
    if (maintenant - vu < PERIODE_MS) return;
    vu = maintenant;
    aRefaire = false;
    const u = centre.meterInMercatorCoordinateUnits();
    masque.dessiner(carte, centre, u, metres);
    const h = altitude(carte, centre, u);
    repere = { x: centre.x, y: centre.y, z: h * u, u };
  }

  return {
    tuiles() { aRefaire = true; },
    /* distance : de la camera au centre de la vue, en metres ; eau : { temps, force } d'eau3d.js,
     * et son disque { m, rayon, opacite } ou null. Rend vrai si la mer est dessinee. */
    dessiner(rendu, matrice, carte, distance, { temps, force, disque }) {
      const opacite = lisse((carte.getZoom() - ZOOM.nul) / (ZOOM.plein - ZOOM.nul));
      if (opacite <= 0) return false;
      suivre(carte, distance);
      if (!repere) return false;
      const { x, y, z, u } = repere;
      local.set(u, 0, 0, x, 0, 0, u, y, 0, u, 0, z, 0, 0, 0, 1);
      camera.projectionMatrix.fromArray(matrice).multiply(local);
      camera.projectionMatrixInverse.copy(camera.projectionMatrix).invert();
      const o = new THREE.Vector4(0, 0, 1, 0).applyMatrix4(camera.projectionMatrixInverse);
      uniforms.oeil.value.set(o.x / o.w, o.y / o.w, o.z / o.w);
      uniforms.taille.value = masque.metres;
      uniforms.temps.value = temps;
      uniforms.force.value = force;
      uniforms.opacite.value = opacite;
      // reste d'une division par la plus grande periode : un nombre assez petit pour la carte graphique
      const r = (v, i) => { const tour = MOTIF[i] * 2 ** (OCTAVES + 1); return (((v / u) % tour) + tour) % tour; };
      uniforms.ancre.value.set(r(x, 0), r(y, 0), r(y, 1), r(x, 1));
      if (disque) uniforms.disque.value.set((disque.m.x - x) / u, (disque.m.y - y) / u, disque.rayon, disque.opacite);
      else uniforms.disque.value.set(0, 0, 1, 0);
      rendu.render(scene, camera);
      return true;
    },
  };
}
