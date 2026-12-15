/*
 * Ecran de connexion : passkey (WebAuthn), ou code d'invitation pour creer sa passkey.
 * Les options viennent du serveur en JSON (base64url) ; on les convertit a la main pour
 * marcher aussi dans les navigateurs sans parseCreationOptionsFromJSON.
 */
import { api, ErreurApi, garderJeton, jeton, lireJetonAdresse, oublierJeton } from "./api.js";

const $ = (id) => document.getElementById(id);

function octets(b64url) {
  const b64 = b64url.replace(/-/g, "+").replace(/_/g, "/");
  const brut = atob(b64 + "===".slice((b64.length + 3) % 4));
  const sortie = new Uint8Array(brut.length);
  for (let i = 0; i < brut.length; i++) sortie[i] = brut.charCodeAt(i);
  return sortie.buffer;
}

function b64url(tampon) {
  const o = new Uint8Array(tampon);
  let brut = "";
  for (let i = 0; i < o.length; i++) brut += String.fromCharCode(o[i]);
  return btoa(brut).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

function avecIds(liste) {
  return (liste || []).map((c) => ({ ...c, id: octets(c.id) }));
}

function optionsCreation(o) {
  return { ...o, challenge: octets(o.challenge), user: { ...o.user, id: octets(o.user.id) },
    excludeCredentials: avecIds(o.excludeCredentials) };
}

function optionsDemande(o) {
  return { ...o, challenge: octets(o.challenge), allowCredentials: avecIds(o.allowCredentials) };
}

function enJson(cle) {
  const r = cle.response;
  const reponse = { clientDataJSON: b64url(r.clientDataJSON) };
  if (r.attestationObject) {
    reponse.attestationObject = b64url(r.attestationObject);
    if (typeof r.getTransports === "function") reponse.transports = r.getTransports();
  } else {
    reponse.authenticatorData = b64url(r.authenticatorData);
    reponse.signature = b64url(r.signature);
    if (r.userHandle) reponse.userHandle = b64url(r.userHandle);
  }
  const json = { id: cle.id, rawId: b64url(cle.rawId), type: cle.type, response: reponse,
    clientExtensionResults: cle.getClientExtensionResults ? cle.getClientExtensionResults() : {} };
  if (cle.authenticatorAttachment) json.authenticatorAttachment = cle.authenticatorAttachment;
  return json;
}

const MOTIFS = {
  invitation: "Code d'invitation inconnu, déjà utilisé ou périmé.",
  passkey: "Passkey inconnue ou refusée.",
  defi: "Demande périmée : recommencer.",
};

function texteErreur(e) {
  if (e && e.name === "NotAllowedError") return "Opération annulée, ou aucune passkey de cette console sur cet appareil.";
  if (e && e.name === "InvalidStateError") return "Cette passkey est déjà enregistrée.";
  if (e && e.name === "SecurityError") return "Passkey refusée par le navigateur : ouvrir la console par son adresse habituelle.";
  if (e instanceof ErreurApi) return MOTIFS[e.message] || e.message;
  return "Erreur : " + (e && e.message ? e.message : e);
}

let rappels = { ouverte() {}, perdue() {} };

function message(texte, info = false) {
  const el = $("connexion-message");
  el.textContent = texte;
  el.classList.toggle("info", info);
}

function montrerConnexion(texte = "") {
  $("console").hidden = true;
  $("ecran-connexion").hidden = false;
  $("formulaire-code").hidden = true;
  $("connexion-choix").hidden = false;
  message(texte, true);
  if (!window.PublicKeyCredential || !navigator.credentials) {
    message("Passkeys indisponibles ici : ouvrir la console en HTTPS (adresse .ts.net) ou sur localhost.");
  }
}

function ouvrir(valeur) {
  garderJeton(valeur);
  $("ecran-connexion").hidden = true;
  $("console").hidden = false;
  rappels.ouverte();
}

async function occupe(travail) {
  const boutons = document.querySelectorAll("#ecran-connexion button");
  boutons.forEach((b) => { b.disabled = true; });
  try {
    await travail();
  } catch (e) {
    console.warn("connexion :", e);
    message(texteErreur(e));
  } finally {
    boutons.forEach((b) => { b.disabled = false; });
  }
}

async function seConnecter() {
  message("Choisir la passkey…", true);
  const { defi_id: defi, options } = await api("/api/acces/connexion/debut", { corps: {} });
  const cle = await navigator.credentials.get({ publicKey: optionsDemande(options) });
  const r = await api("/api/acces/connexion/fin", { corps: { defi_id: defi, reponse: enJson(cle) } });
  ouvrir(r.jeton);
}

async function sInscrire(code) {
  message("Création de la passkey…", true);
  const { defi_id: defi, options } = await api("/api/acces/inscription/debut", { corps: { code } });
  const cle = await navigator.credentials.create({ publicKey: optionsCreation(options) });
  const r = await api("/api/acces/inscription/fin", { corps: { defi_id: defi, reponse: enJson(cle) } });
  ouvrir(r.jeton);
}

export async function deconnecter() {
  try {
    await api("/api/acces/deconnexion", { corps: {} });
  } catch (e) {
    console.warn("deconnexion :", e);
  }
  oublierJeton();
  rappels.perdue();
  montrerConnexion("Déconnecté.");
}

/* Point d'entree de la page : rappels.ouverte() a chaque session ouverte,
 * rappels.perdue() quand elle se perd (401) ou a la deconnexion. */
export function lancer(r) {
  rappels = r;
  lireJetonAdresse();
  $("bouton-passkey").addEventListener("click", () => occupe(seConnecter));
  $("bouton-code").addEventListener("click", () => {
    $("connexion-choix").hidden = true;
    $("formulaire-code").hidden = false;
    message("Le code a été donné par un membre de l'équipe (valable 24 h, une seule fois).", true);
    $("champ-code").focus();
  });
  $("bouton-retour").addEventListener("click", () => montrerConnexion());
  $("formulaire-code").addEventListener("submit", (e) => {
    e.preventDefault();
    const code = $("champ-code").value.trim();
    if (code) occupe(() => sInscrire(code));
  });
  $("bouton-deconnexion").addEventListener("click", deconnecter);
  window.addEventListener("session-perdue", () => {
    if (!$("console").hidden) {
      rappels.perdue();
      montrerConnexion("Session expirée : se reconnecter.");
    }
  });
  if (jeton()) {
    $("console").hidden = false;
    rappels.ouverte();
  } else {
    montrerConnexion();
  }
}
