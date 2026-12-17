"""Tableaux Grafana de l'equipe, ecrits en JSON pour grafana.sh (bibliotheque standard seule).

    python3 tableaux.py DOSSIER

Les requetes lisent complet.db (tables : hydro_serveur/base.py). Grafana y remplace $__from et
$__to (bornes affichees, en ms) et $__interval_ms (ecart entre deux points de la courbe).
Unites des mesures : celles du bateau, comme dans console/pages/courbes.js."""
import json
import sys
from pathlib import Path

SOURCE = {"type": "frser-sqlite-datasource", "uid": "hydro-complet"}
NOEUDS = 1.943844                    # m/s -> noeuds
TEMP_INVALIDE = -32768
TROU_MS = 300_000                    # sans mesure plus longtemps : la courbe est coupee
PERIODE = "ts BETWEEN $__from AND $__to"
TEMPS = "ts / $__interval_ms * $__interval_ms / 1000 AS time"
VERT, ROUGE, ORANGE, GRIS = "green", "red", "orange", "#8e8e8e"
TABLEAUX = [("sorties", "Sorties"), ("energie", "Énergie"), ("attitude", "Attitude et vitesse"),
            ("temperatures", "Températures"), ("liaison", "Liaison")]


# --- requetes -------------------------------------------------------------------------------

def moyennes(table: str, ou: str = "1", **colonnes: str) -> str:
    """Une courbe par colonne : moyenne de l'expression sur chaque intervalle."""
    champs = ", ".join(f'AVG({expr}) AS "{nom.replace("_", " ")}"' for nom, expr in colonnes.items())
    return (f"SELECT {TEMPS}, {champs} FROM {table} WHERE {PERIODE} AND {ou} "
            "GROUP BY 1 ORDER BY 1")


def par_batterie(expr: str) -> str:
    return moyennes("bms", "ok = 1", Batterie_1=f"CASE WHEN id = 1 THEN {expr} END",
                    Batterie_2=f"CASE WHEN id = 2 THEN {expr} END")


def evenement(t: str, ou: str = "1", **champs: str) -> str:
    """Courbes tirees des evenements gardes en JSON ; champs : expressions sur j('nom')."""
    def lire(expr: str) -> str:
        return expr.replace("j('", "json_extract(json, '$.")
    return moyennes("evenements", f"t = '{t}' AND {lire(ou)}", **{n: lire(e) for n, e in champs.items()})


def etats(t: str, nom: str, cas: str) -> str:
    """Suite d'etats ecrits a chaque changement ; le premier est celui d'avant la periode."""
    avant = f"(SELECT MAX(ts) FROM evenements WHERE t = '{t}' AND ts <= $__from)"
    return (f'SELECT MAX(ts, $__from) / 1000 AS time, {cas} AS "{nom}" FROM evenements '
            f"WHERE t = '{t}' AND ts <= $__to AND ts >= COALESCE({avant}, $__from) ORDER BY ts, rowid")


# --- panneaux -------------------------------------------------------------------------------

def _cible(sql: str, forme: str) -> dict:
    return {"refId": "A", "datasource": SOURCE, "queryType": forme, "rawQueryText": sql,
            "queryText": sql, "timeColumns": ["time"]}


def _panneau(genre: str, titre: str, sql: str, forme: str, *, l: int, h: int, defauts: dict,
             options: dict | None = None, aide: str = "", regles: list | None = None) -> dict:
    return {"type": genre, "title": titre, "description": aide, "datasource": SOURCE,
            "gridPos": {"w": l, "h": h}, "interval": "1s", "targets": [_cible(sql, forme)],
            "fieldConfig": {"defaults": defauts, "overrides": regles or []}, "options": options or {}}


def courbe(titre: str, sql: str, unite: str, *, l: int = 12, h: int = 8, aide: str = "",
           noms: bool = False, **defauts) -> dict:
    """noms : une courbe par valeur de la colonne "metric"."""
    if noms:
        defauts["displayName"] = "${__field.labels.metric}"
    return _panneau("timeseries", titre, sql, "time series", l=l, h=h, aide=aide, defauts={
        "unit": unite, **defauts,
        "custom": {"drawStyle": "line", "lineWidth": 1, "fillOpacity": 5, "showPoints": "auto",
                   "insertNulls": TROU_MS}},
        options={"legend": {"displayMode": "table", "placement": "bottom", "showLegend": True,
                            "calcs": ["min", "mean", "max", "lastNotNull"]},
                 "tooltip": {"mode": "multi"}})


def nombre(titre: str, sql: str, unite: str, *, aide: str = "") -> dict:
    return _panneau("stat", titre, sql, "table", l=6, h=4, aide=aide,
                    defauts={"unit": unite, "noValue": "—",
                             "color": {"mode": "fixed", "fixedColor": "text"}},
                    options={"colorMode": "value", "graphMode": "none",
                             "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False}})


def frise(titre: str, sql: str, couleurs: dict[str, str]) -> dict:
    return _panneau("state-timeline", titre, sql, "table", l=24, h=4, defauts={
        "custom": {"fillOpacity": 85, "lineWidth": 0},
        "mappings": [{"type": "value", "options": {
            nom: {"color": c, "index": i} for i, (nom, c) in enumerate(couleurs.items())}}]},
        options={"showValue": "auto", "mergeValues": True, "rowHeight": 0.8,
                 "legend": {"displayMode": "list", "placement": "bottom", "showLegend": True}})


def table_sorties() -> dict:
    sql = ("SELECT nom AS Sortie, debut_ms / 1000 AS time, (fin_ms - debut_ms) / 1000 AS \"Durée\", "
           f"distance_m AS Distance, vmax_ms * {NOEUDS} AS \"Vitesse max\", "
           "debut_ms AS debut, fin_ms AS fin FROM sorties ORDER BY debut_ms DESC")
    bornes = "from=${__data.fields.debut:raw}&to=${__data.fields.fin:raw}"
    liens = [{"title": f"Voir : {titre}", "url": f"/d/hydro-{nom}?{bornes}"}
             for nom, titre in TABLEAUX[1:]]

    def regle(champ: str, **proprietes) -> dict:
        return {"matcher": {"id": "byName", "options": champ},
                "properties": [{"id": i.replace("_", "."), "value": v} for i, v in proprietes.items()]}
    return _panneau("table", "Sorties : cliquer sur un nom pour voir ses mesures", sql, "table",
                    l=24, h=20, defauts={"custom": {"align": "left"}}, regles=[
                        regle("Sortie", links=liens), regle("time", displayName="Début", unit="time:DD/MM/YYYY HH:mm"),
                        regle("Durée", unit="dtdhms", decimals=0), regle("Distance", unit="lengthm", decimals=1),
                        regle("Vitesse max", unit="velocityknot", decimals=1),
                        regle("debut", custom_hideFrom={"viz": True}, custom_hidden=True),
                        regle("fin", custom_hideFrom={"viz": True}, custom_hidden=True)])


# --- tableaux -------------------------------------------------------------------------------

def _integrale(table: str, expr: str) -> str:
    """Somme de expr x duree, en (unite de expr) x ms ; les trous de plus de 5 s ne comptent pas."""
    return (f"SELECT SUM(v * d) AS total FROM (SELECT {expr} AS v, ts - LAG(ts) OVER (ORDER BY ts) AS d "
            f"FROM {table} WHERE {PERIODE}) WHERE d < 5000")


def _temperatures_bms() -> str:
    return (f"SELECT {TEMPS}, 'Batterie ' || b.id || ', capteur ' || (c.key + 1) AS metric, "
            "AVG(c.value) / 10.0 AS value FROM bms b, json_each(b.temps) c "
            f"WHERE {PERIODE} AND c.value > {TEMP_INVALIDE} GROUP BY 1, 2 ORDER BY 1, 2")


def _temperatures_sondes() -> str:
    valeur = "json_extract(c.value, '$.c')"
    return (f"SELECT {TEMPS}, COALESCE(json_extract(c.value, '$.nom'), json_extract(c.value, '$.rom')) "
            f"AS metric, AVG({valeur}) / 100.0 AS value FROM temp s, json_each(s.sondes) c "
            f"WHERE {PERIODE} AND {valeur} > {TEMP_INVALIDE} GROUP BY 1, 2 ORDER BY 1, 2")


def _cellules() -> str:
    """Cellule la plus basse et la plus haute de chaque batterie, en volts."""
    def extreme(ident: int, fonction: str) -> str:
        return (f"CASE WHEN id = {ident} THEN (SELECT {fonction}(value) FROM json_each(cellules)) END "
                "/ 1000.0")
    return moyennes("bms", "ok = 1", **{f"Batterie {i}, {nom}": extreme(i, f) for i in (1, 2)
                                        for nom, f in (("plus basse", "MIN"), ("plus haute", "MAX"))})


def _cap() -> str:
    """Dernier cap de chaque intervalle : une moyenne entre 359 et 1 degre n'a pas de sens."""
    return (f'SELECT time, cap / 100.0 AS "Cap" FROM (SELECT {TEMPS}, cap, MAX(ts) FROM imu '
            f"WHERE {PERIODE} GROUP BY 1) ORDER BY 1")


def panneaux() -> dict[str, list[dict]]:
    return {
        "sorties": [table_sorties()],
        "energie": [
            nombre("Énergie utilisée", _integrale("power", "mw / 3.6e9"), "watth",
                   aide="Puissance mesurée x temps, sur la période affichée."),
            nombre("Puissance moyenne", f"SELECT AVG(mw) / 1000.0 AS p FROM power WHERE {PERIODE}", "watt"),
            nombre("Puissance maximale", f"SELECT MAX(mw) / 1000.0 AS p FROM power WHERE {PERIODE}", "watt"),
            nombre("Distance", _integrale("vitesse", "ms / 1000.0"), "lengthm",
                   aide="Vitesse estimée x temps, sur la période affichée."),
            courbe("Puissance", moyennes("power", Puissance="mw / 1000.0"), "watt", l=24),
            courbe("Tension", moyennes("power", Tension="mv / 1000.0"), "volt"),
            courbe("Courant", moyennes("power", Courant="ma / 1000.0"), "amp"),
            courbe("Charge des batteries", par_batterie("soc / 10.0"), "percent"),
            courbe("Courant des batteries", par_batterie("courant / 100.0"), "amp"),
            courbe("Tension des batteries", par_batterie("tension / 100.0"), "volt"),
            courbe("Cellules", _cellules(), "volt", decimals=3),
        ],
        "attitude": [
            courbe("Vitesse", moyennes("vitesse", "src <> 'aucune'", Vitesse=f"ms * {NOEUDS}"),
                   "velocityknot", l=24),
            courbe("Roulis et tangage", moyennes("imu", Roulis="roulis / 100.0", Tangage="tangage / 100.0"),
                   "degree", l=24, aide="Roulis positif : gîte à tribord. Tangage positif : avant haut."),
            courbe("Cap", _cap(), "degree", min=0, max=360),
            courbe("Incertitude du cap", moyennes("imu", Incertitude="incertitude / 100.0"), "degree"),
            courbe("Accélérations", moyennes("mouv", Avant="acc_avant / 100.0", Latérale="acc_lateral / 100.0",
                                             Verticale="acc_vertical / 100.0"), "accMS2"),
            courbe("Vitesses de rotation", moyennes("mouv", Roulis="vit_roulis / 10.0", Tangage="vit_tangage / 10.0",
                                                    Giration="giration / 10.0"), "rotdegs"),
        ],
        "temperatures": [
            courbe("Batteries (BMS)", _temperatures_bms(), "celsius", l=24, h=11, noms=True),
            courbe("Sondes", _temperatures_sondes(), "celsius", l=24, h=11, noms=True),
        ],
        "liaison": [
            frise("Bateau en ligne", etats("presence", "Bateau", "CASE json_extract(json, '$.en_ligne') "
                  "WHEN 1 THEN 'En ligne' WHEN 0 THEN 'Hors ligne' ELSE 'Serveur arrêté' END"),
                  {"En ligne": VERT, "Hors ligne": ROUGE, "Serveur arrêté": GRIS}),
            frise("Signal GPS", etats("signal_gps", "GPS", "CASE json_extract(json, '$.signal') "
                  "WHEN 'position' THEN 'Signal bon' WHEN 'satellites' THEN 'Satellites, pas de position' "
                  "WHEN 'rien' THEN 'Aucun satellite' WHEN 'perdu' THEN 'Pas de position' ELSE 'Inconnu' END"),
                  {"Signal bon": VERT, "Satellites, pas de position": ORANGE, "Aucun satellite": ROUGE,
                   "Pas de position": ROUGE, "Inconnu": GRIS}),
            courbe("Satellites captés", evenement("sim", "j('sats') >= 0", Satellites="j('sats')"), "short", min=0),
            courbe("Signal 4G", evenement("sim", "j('signal') <= 31", Signal="j('signal') * 100.0 / 31"),
                   "percent", min=0, max=100),
            courbe("Données 4G du bateau", evenement("reseau", Compteur="j('octets_4g')"), "decbytes",
                   aide="Compteur tenu par le bateau."),
            courbe("Messages de l'ESP32", evenement("etat", Reçus="j('trames')", Erreurs="j('crc')"), "short",
                   aide="Comptés depuis le démarrage du tableau de bord."),
        ],
    }


def tableau(nom: str, titre: str, liste: list[dict]) -> dict:
    x = y = haut = 0
    for i, p in enumerate(liste, 1):
        place = p["gridPos"]
        if x + place["w"] > 24:
            x, y, haut = 0, y + haut, 0
        p["id"] = i
        place.update(x=x, y=y)
        x, haut = x + place["w"], max(haut, place["h"])
    return {
        "uid": f"hydro-{nom}", "title": titre, "tags": ["hydrovinci"], "schemaVersion": 39, "version": 1,
        "editable": True, "timezone": "browser", "graphTooltip": 1,      # meme instant sur toutes les courbes
        "time": {"from": "now-1h", "to": "now"}, "refresh": "" if nom == "sorties" else "30s",
        "timepicker": {"refresh_intervals": ["10s", "30s", "1m", "5m"]},
        "links": [{"type": "dashboards", "title": "Tableaux", "tags": ["hydrovinci"], "keepTime": True,
                   "asDropdown": False}],
        "templating": {"list": []}, "annotations": {"list": []}, "panels": liste,
    }


def tableaux() -> dict[str, dict]:
    contenus = panneaux()
    return {nom: tableau(nom, titre, contenus[nom]) for nom, titre in TABLEAUX}


if __name__ == "__main__":
    dossier = Path(sys.argv[1])
    for nom, contenu in tableaux().items():
        (dossier / f"{nom}.json").write_text(
            json.dumps(contenu, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
