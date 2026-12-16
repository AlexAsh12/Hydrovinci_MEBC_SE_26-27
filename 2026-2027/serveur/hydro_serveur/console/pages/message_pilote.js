/*
 * Formulaire "message au pilote", dans le Direct et dans l'onglet Messages : compteur
 * d'octets, messages prets et envoi. surEnvoi() apres chaque essai, reussi ou non.
 */
import { api } from "./api.js";
import { el, dire, erreurSession, messageErreur } from "./admin_outils.js";

const MAX_OCTETS = 300;
const encodeur = new TextEncoder();
const octets = (t) => encodeur.encode(t).length;

export function creerMessagePilote(racine, surEnvoi = () => {}) {
  const champ = el("textarea", { rows: "2", maxlength: "600", "aria-label": "Message au pilote",
    placeholder: "Texte affiché 30 s sur l'écran du bateau" });
  const compteur = el("span", { classe: "compteur" });
  const bouton = el("button", { type: "submit", classe: "principal", texte: "Envoyer" });
  const prets = el("div", { classe: "prets" });
  const etat = el("p", { classe: "etat-commande", role: "status" });
  const formulaire = el("form", {}, champ, el("div", { classe: "ligne" }, compteur, bouton), prets, etat);
  racine.append(formulaire);

  function maj() {
    const n = octets(champ.value);
    compteur.textContent = n + " / " + MAX_OCTETS + " octets";
    compteur.classList.toggle("trop", n > MAX_OCTETS);
    bouton.disabled = n > MAX_OCTETS || !champ.value.trim();
  }
  champ.addEventListener("input", maj);
  formulaire.addEventListener("submit", async (e) => {
    e.preventDefault();
    const texte = champ.value;
    if (!texte.trim() || octets(texte) > MAX_OCTETS) return;
    bouton.disabled = true;
    dire(etat, "Envoi…");
    try {
      await api("/api/message", { corps: { texte } });
      if (champ.value === texte) champ.value = "";
      dire(etat, "Affiché au pilote (" + new Date().toLocaleTimeString("fr-FR") + ").");
    } catch (err) {
      if (erreurSession(err)) return;
      dire(etat, "Échec : " + messageErreur(err), true);
    }
    maj();
    surEnvoi();
  });
  maj();

  return {
    async chargerPrets() {
      let textes;
      try { textes = await api("/api/messages/prets"); } catch { return; }
      prets.replaceChildren(...(textes || []).map((t) => el("button", { type: "button", texte: t,
        title: "Mettre ce texte dans le message", surClic: () => { champ.value = t; maj(); champ.focus(); } })));
    },
  };
}
