/*
 * Le bateau en 3D : couche three.js posee sur la carte MapLibre. Charge par carte.js au
 * premier passage en 3D seulement (three.js pese environ 500 Ko une fois comprime).
 *
 * Repere de la scene : metres autour du bateau, x vers l'est, y vers le haut, z vers le sud.
 * Modele : modeles/bateau.glb, en metres, avant vers +z, haut vers +y, origine sur l'eau au
 * centre du bateau (contrat detaille dans carte/modele_bateau.py). Le modele definitif se
 * pose a la place de ce fichier, sans rien changer ici.
 */
import * as THREE from "./lib/three/three.module.js";
import { GLTFLoader } from "./lib/three/GLTFLoader.js";
import { MercatorCoordinate } from "./lib/maplibre-gl.mjs";
import { creerEau } from "./eau3d.js";

const MODELE = new URL("modeles/bateau.glb", import.meta.url).href;
const TOUR_TERRE_M = 40075016.686;
// Vu de loin, le bateau est agrandi pour rester visible, mais de moins en moins : sinon il
// couvrirait des quartiers entiers. Plus loin encore, carte.js le remplace par un point.
const TAILLE_MIN_PX = { pres: 130, loin: 40 };
const ZOOM_TAILLE = { pres: 18, loin: 15 };
const RAD = Math.PI / 180;
const PAUSE_VAGUES_MS = 30;         // entre deux images quand seules les vagues bougent
// appareil trop lent : en moyenne, plus de ce temps par image pendant toute la duree
const LENTEUR = { image: 90, duree: 6000 };

function tailleMin(zoom) {
  const part = (zoom - ZOOM_TAILLE.loin) / (ZOOM_TAILLE.pres - ZOOM_TAILLE.loin);
  return TAILLE_MIN_PX.loin + (TAILLE_MIN_PX.pres - TAILLE_MIN_PX.loin) * Math.min(1, Math.max(0, part));
}

/* Les lumieres de la carte n'existent pas pour three.js, et sa camera est fondue dans la
 * matrice de la carte : des matieres mates, sans reflet qui dependrait d'elle */
function mater(objet) {
  const faites = new Map();
  objet.traverse((o) => {
    if (!o.isMesh) return;
    const convertir = (m) => {
      if (!faites.has(m)) {
        faites.set(m, new THREE.MeshLambertMaterial({ color: m.color, map: m.map, side: m.side,
          vertexColors: m.vertexColors, transparent: m.transparent, opacity: m.opacity }));
      }
      return faites.get(m);
    };
    o.material = Array.isArray(o.material) ? o.material.map(convertir) : convertir(o.material);
    o.frustumCulled = false;     // la camera three.js ne connait pas la vue
  });
}

/* couleurEau : "#rrggbb", celle de la carte ; surLenteur() : les vagues viennent d'etre coupees, l'appareil ne suit pas */
export async function creerBateau3d({ couleurEau, surLenteur = null }) {
  const gltf = await new GLTFLoader().loadAsync(MODELE);
  mater(gltf.scene);
  const longueur = new THREE.Box3().setFromObject(gltf.scene).getSize(new THREE.Vector3()).z || 1;

  const scene = new THREE.Scene();
  scene.add(new THREE.HemisphereLight(0xeaf4ff, 0x3d5a73, 2.2));
  const soleil = new THREE.DirectionalLight(0xfff4e0, 2.6);
  soleil.position.set(40, 80, 30);
  scene.add(soleil);
  const bateau = new THREE.Group();
  bateau.add(gltf.scene);
  scene.add(bateau);
  const eau = creerEau(longueur, soleil.position, couleurEau);
  scene.add(eau.objet);

  const camera = new THREE.Camera();
  const local = new THREE.Matrix4();
  let carte = null, rendu = null;
  let position = null, altitude = 0, visible = false;
  const surface = new THREE.Plane(new THREE.Vector3(0, 1, 0), 0);
  let reveil = 0, vuA = 0, images = 0, duree = 0, patient = false;

  /* Les vagues demandent une image apres l'autre, meme sans nouvelle mesure */
  function animer() {
    const maintenant = performance.now(), ecart = maintenant - vuA;
    vuA = maintenant;
    if (ecart < 2000) { images++; duree += ecart; } else images = duree = 0;
    if (duree >= LENTEUR.duree) {
      const lent = duree / images > LENTEUR.image;
      images = duree = 0;
      if (lent && !patient) { eau.vouloir(false); surLenteur?.(); return; }
    }
    if (!reveil) reveil = setTimeout(() => { reveil = 0; carte.triggerRepaint(); }, PAUSE_VAGUES_MS);
  }

  return {
    /* couche a donner a carte.addLayer */
    couche: {
      id: "bateau-3d", type: "custom", renderingMode: "3d",
      onAdd(map, gl) {
        carte = map;
        rendu = new THREE.WebGLRenderer({ canvas: map.getCanvas(), context: gl, antialias: true });
        rendu.autoClear = false;
        // ce qui est sous l'eau (carene, jambe du moteur) ne se voit pas
        rendu.clippingPlanes = [surface];
        map.on("sourcedata", (e) => { if (e.sourceId === "fond" && e.tile) eau.tuiles(); });
      },
      render(gl, args) {
        if (!visible || !position || !rendu) return;
        // relue a chaque image : les tuiles du relief arrivent apres le bateau (un lac peut
        // etre a 200 m d'altitude)
        const sol = carte.queryTerrainElevation([position.lon, position.lat]);
        if (Number.isFinite(sol)) altitude = sol; else if (!carte.getTerrain()) altitude = 0;
        const m = MercatorCoordinate.fromLngLat([position.lon, position.lat], altitude);
        const u = m.meterInMercatorCoordinateUnits();
        const mParPx = TOUR_TERRE_M * Math.cos(position.lat * RAD) / (512 * 2 ** carte.getZoom());
        const echelle = Math.max(1, tailleMin(carte.getZoom()) * mParPx / longueur);
        bateau.scale.setScalar(echelle);
        // x est, y haut, z sud (metres) -> Mercator (x est, y sud, z haut)
        local.set(u, 0, 0, m.x, 0, 0, u, m.y, 0, u, 0, m.z, 0, 0, 0, 1);
        camera.projectionMatrix.fromArray(args.defaultProjectionData.mainMatrix).multiply(local);
        camera.projectionMatrixInverse.copy(camera.projectionMatrix).invert();
        const { hauteur, opaque, anime } = eau.avancer(carte, m, u, echelle, camera.projectionMatrixInverse);
        bateau.position.y = hauteur;
        surface.constant = opaque ? 100 : 0;         // l'eau animee cache elle-meme la carene
        rendu.resetState();
        rendu.render(scene, camera);
        rendu.resetState();
        if (anime) animer();
      },
    },
    /* Angles en degres (cf. carte.js) ; inconnus : bateau a plat, cap garde */
    placer(nouvelle, { cap, roulis, tangage, hauteur = null }) {
      position = nouvelle;
      if (typeof cap === "number") bateau.rotation.y = Math.PI - cap * RAD;
      bateau.rotation.order = "YXZ";                       // cap, puis tangage, puis roulis
      bateau.rotation.x = -(tangage ?? 0) * RAD;           // tangage > 0 : avant haut
      bateau.rotation.z = (roulis ?? 0) * RAD;             // roulis > 0 : tribord descend
      eau.mesurer(position, cap, roulis, tangage, hauteur);
    },
    /* insister : ne plus les couper si l'appareil est lent */
    vagues(oui, insister = false) {
      if (insister) patient = true;
      images = duree = 0;
      eau.vouloir(oui);
      carte?.triggerRepaint();
    },
    retirer() { position = null; },
    /* contexte WebGL perdu : la couche sera reposee sur la carte, avec un nouveau rendu */
    liberer() {
      rendu?.dispose();
      rendu = null;
    },
    montrer(oui) { visible = oui; },
    perdu(oui) {
      gltf.scene.traverse((o) => {
        if (!o.isMesh) return;
        for (const m of [o.material].flat()) { m.transparent = oui; m.opacity = oui ? 0.4 : 1; }
      });
    },
  };
}
