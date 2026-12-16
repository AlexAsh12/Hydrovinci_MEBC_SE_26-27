"""Quand le GPS du bateau captait, d'apres les evenements "sim" du bateau (fix, sats).

Le collecteur ecrit un evenement dans complet.db a chaque changement qui dure :

    {"t": "signal_gps", "ts": debut de la periode, "signal": ...}

"position" : position trouvee ; "satellites" : pas de position, mais des satellites captes ;
"rien" : aucun satellite ; "perdu" : pas de position, nombre de satellites inconnu ;
null : le bateau ne repond plus ou le serveur etait arrete. Lu par presence.periodes."""

TYPE, CHAMP = "signal_gps", "signal"
DUREE_MIN_MS = 10_000        # un changement plus court (passage sous un pont) est ignore


def lire(ev: dict) -> str:
    if ev.get("fix") == 1:
        return "position"
    sats = ev.get("sats")
    if not isinstance(sats, int) or sats < 0:
        return "perdu"
    return "satellites" if sats else "rien"


class Suivi:
    def __init__(self) -> None:
        self._actuel: str | None = None
        self._candidat: str | None = None
        self._depuis = 0

    def voir(self, ev: dict) -> dict | None:
        """Evenement "sim" du bateau -> evenement a ecrire, ou None."""
        ts = ev.get("ts")
        if not isinstance(ts, int):
            return None
        signal = lire(ev)
        if signal == self._actuel:
            self._candidat = None
            return None
        # sans position, le nombre de satellites peut hesiter entre 0 et 1 : la perte, elle, dure
        nouveau = self._candidat is None or (
            signal != self._candidat and "position" in (signal, self._candidat))
        if nouveau or ts < self._depuis:
            self._depuis = ts
        self._candidat = signal
        if ts - self._depuis < DUREE_MIN_MS:
            return None
        self._actuel, self._candidat = signal, None
        return {"t": TYPE, "ts": self._depuis, CHAMP: signal}

    def couper(self, ts: int) -> dict | None:
        """Le bateau ne repond plus depuis ts."""
        self._candidat = None
        if self._actuel is None:
            return None
        self._actuel = None
        return {"t": TYPE, "ts": ts, CHAMP: None}
