/*
 * Charge avant les scripts de la page du bateau, quand la console la montre dans un cadre
 * (/ecran/). Cette page demande "flux", "trace" et "tuiles/..." a son serveur ; ici c'est la
 * console qui les lui donne, avec sa session : la page du bateau n'est pas modifiee.
 */
(function () {
  "use strict";
  const console_ = window.parent !== window && window.parent.hydroEcran;
  window.EventSource = class {
    constructor() {
      if (!console_) return;
      setTimeout(() => console_.brancher(
        (ev) => { if (this.onmessage) this.onmessage({ data: JSON.stringify(ev) }); },
        () => { if (this.onerror) this.onerror(); }), 0);
    }
    close() {}
  };
  window.fetch = (adresse) => (console_ ? console_.demander(String(adresse))
    : Promise.reject(new Error("page a ouvrir depuis la console")));
})();
