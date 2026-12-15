#!/usr/bin/env bash
# Fabrique les deux fonds de carte hors ligne (PMTiles) a partir du build public
# quotidien de Protomaps ; seules les zones demandees sont telechargees.
#
#   monde.pmtiles  le monde entier, petits zooms
#   zones.pmtiles  les rectangles de zones.conf, grands zooms
#
# Usage : ./preparer_carte.sh CHEMIN_PMTILES DOSSIER_SORTIE [AAAAMMJJ]
#   CHEMIN_PMTILES  l'outil go-pmtiles (pmtiles.exe sur le PC, pmtiles sur Linux)
#   DOSSIER_SORTIE  dossier ou ecrire les fichiers (cree au besoin)
#   AAAAMMJJ        date du build (defaut : avant-hier, toujours publie)
#
# Les fichiers produits ne vont jamais dans git : les copier a la main dans
# <donnees>/carte/ sur la Pi. Source des donnees : (c) les contributeurs
# d'OpenStreetMap, licence ODbL ; build : Protomaps.
# Tourne avec Git Bash sur le PC et sur Linux.
set -euo pipefail

if [ $# -lt 2 ] || [ $# -gt 3 ]; then
    echo "usage: $0 CHEMIN_PMTILES DOSSIER_SORTIE [AAAAMMJJ]" >&2
    exit 2
fi
PMTILES=$1
SORTIE=$2
DATE=${3:-$(date -d '2 days ago' +%Y%m%d)}
ICI=$(cd "$(dirname "$0")" && pwd)
CONF=$ICI/zones.conf
SOURCE=https://build.protomaps.com/$DATE.pmtiles

[ -x "$PMTILES" ] || { echo "outil pmtiles introuvable : $PMTILES" >&2; exit 1; }
[ -f "$CONF" ] || { echo "zones.conf introuvable : $CONF" >&2; exit 1; }
mkdir -p "$SORTIE"

reglage() {  # valeur d'un reglage de zones.conf
    awk -v cle="$1" '$1 == cle { print $2; exit }' "$CONF"
}
MONDE_MAXZOOM=$(reglage monde_maxzoom)
ZONES_MAXZOOM=$(reglage zones_maxzoom)
[ -n "$MONDE_MAXZOOM" ] && [ -n "$ZONES_MAXZOOM" ] || {
    echo "monde_maxzoom ou zones_maxzoom manquant dans zones.conf" >&2; exit 1; }

# Regions : un MultiPolygon GeoJSON, un rectangle par ligne "zone" de zones.conf
REGION=$(mktemp)
trap 'rm -f "$REGION"' EXIT
awk '
    $1 == "zone" {
        s = $3; n = $4; o = $5; e = $6
        rect = sprintf("[[[%s,%s],[%s,%s],[%s,%s],[%s,%s],[%s,%s]]]", o, s, e, s, e, n, o, n, o, s)
        liste = (liste == "" ? rect : liste "," rect)
        nb++
    }
    END {
        if (nb == 0) { print "aucune zone dans zones.conf" > "/dev/stderr"; exit 1 }
        printf "{\"type\":\"Feature\",\"properties\":{},\"geometry\":{\"type\":\"MultiPolygon\",\"coordinates\":[%s]}}\n", liste
    }' "$CONF" > "$REGION"

echo "Source : $SOURCE"
echo "== monde.pmtiles (zoom 0 a $MONDE_MAXZOOM)"
"$PMTILES" extract "$SOURCE" "$SORTIE/monde.pmtiles" --maxzoom="$MONDE_MAXZOOM"
echo "== zones.pmtiles (zoom 0 a $ZONES_MAXZOOM)"
"$PMTILES" extract "$SOURCE" "$SORTIE/zones.pmtiles" --region="$REGION" --maxzoom="$ZONES_MAXZOOM"

echo "== Tailles"
ls -l "$SORTIE/monde.pmtiles" "$SORTIE/zones.pmtiles" | awk '{ printf "%10d octets  %s\n", $5, $9 }'
