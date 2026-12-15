#!/bin/sh
# Sauvegarde des bases du serveur sol : une copie par jour de la semaine
# (complet-<jour>.db et public-<jour>.db, jour = 1 lundi ... 7 dimanche),
# donc sept copies tournantes. Lancee chaque nuit par hydro-sauvegarde.timer.
# La copie est faite dans un fichier .tmp puis renommee : une sauvegarde
# interrompue n'abime jamais la copie du jour precedent de la semaine.
set -eu

DONNEES=/var/lib/hydro-serveur
JOUR=$(date +%u)

for nom in complet public; do
    base="$DONNEES/$nom/$nom.db"
    if [ ! -f "$base" ]; then
        echo "$nom : pas de base ($base), rien a sauvegarder"
        continue
    fi
    dest="$DONNEES/sauvegarde/$nom-$JOUR.db"
    rm -f "$dest.tmp"
    sqlite3 "$base" ".backup $dest.tmp"
    mv -f "$dest.tmp" "$dest"
    echo "$nom : $dest"
done
