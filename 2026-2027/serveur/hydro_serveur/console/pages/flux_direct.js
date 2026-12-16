/*
 * Suit /api/direct tant qu'une vue en a besoin, et se reconnecte tout seul.
 * surEtat("connexion" | "ok" | "perdue") ; rend la fonction qui arrete tout.
 */
import { ErreurApi, lireFlux } from "./api.js";

const ATTENTE_MIN_MS = 1000, ATTENTE_MAX_MS = 30000;

/* Evenements ecrits par le serveur, et non par le bateau */
export const SORTES_SERVEUR = new Set(["liaison", "direct", "console", "presence", "signal_gps"]);

export function suivreDirect(surEvenement, surEtat) {
  let arrete = false;
  let controle = null;
  (async () => {
    let attente = ATTENTE_MIN_MS;
    while (!arrete) {
      controle = new AbortController();
      surEtat("connexion");
      try {
        await lireFlux("/api/direct", (ev) => { if (!arrete) surEvenement(ev); }, {
          signal: controle.signal,
          surOuvert: () => { attente = ATTENTE_MIN_MS; if (!arrete) surEtat("ok"); },
        });
      } catch (e) {
        if (e instanceof ErreurApi && e.statut === 401) return;   // retour a la connexion
      }
      if (arrete) return;
      surEtat("perdue");
      await new Promise((ok) => setTimeout(ok, attente));
      attente = Math.min(attente * 2, ATTENTE_MAX_MS);
    }
  })();
  return () => { arrete = true; if (controle) controle.abort(); };
}
