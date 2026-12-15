#!/bin/sh
# Sauvegarde des bases du serveur sol, lancee chaque nuit par hydro-sauvegarde.timer (R25) :
#   - complet.db : deux copies tournantes (complet-0.db et complet-1.db, selon la parite du
#     jour) : elle est grosse et la carte SD petite ; les archives de la boite noire et le
#     bateau gardent de toute facon les donnees brutes ;
#   - public.db et console.db (membres, passkeys, journal de la console) : une copie par jour
#     de la semaine (public-1.db lundi ... public-7.db dimanche, idem console-N.db).
# La copie est faite par VACUUM INTO : une seule lecture coherente, que les ecritures du
# collecteur (toutes les 2 s) ne font pas recommencer, au contraire de .backup. Elle est
# ecrite dans un fichier .tmp puis renommee : une sauvegarde interrompue n'abime jamais la
# copie precedente. Une base est sautee si la place libre est sous deux fois sa taille ou si
# la copie echoue ; le script finit alors en erreur (le service apparait en echec).
set -eu

DONNEES=/var/lib/hydro-serveur
PARITE=$(( $(date +%s) / 86400 % 2 ))
JOUR=$(date +%u)
ECHEC=0

for nom in complet public console; do
    base="$DONNEES/$nom/$nom.db"
    if [ ! -f "$base" ]; then
        echo "$nom : pas de base ($base), rien a sauvegarder"
        continue
    fi
    if [ "$nom" = complet ]; then
        dest="$DONNEES/sauvegarde/$nom-$PARITE.db"
    else
        dest="$DONNEES/sauvegarde/$nom-$JOUR.db"
    fi
    besoin_k=$(( ($(wc -c < "$base") + 1023) / 1024 * 2 ))
    libre_k=$(df -Pk "$DONNEES" | awk 'NR == 2 { print $4 }')
    case "$libre_k" in
        '' | *[!0-9]*)
            echo "$nom : place libre inconnue sur $DONNEES, base non sauvegardee" >&2
            ECHEC=1
            continue
            ;;
    esac
    if [ "$libre_k" -lt "$besoin_k" ]; then
        echo "$nom : $libre_k Kio libres, il en faut $besoin_k (deux fois la base) : base non sauvegardee" >&2
        ECHEC=1
        continue
    fi
    rm -f "$dest.tmp"   # VACUUM INTO refuse d'ecrire dans un fichier qui existe
    # console.db : lecture seule (groupe hydro-console, dossier en 2750 : on n'y ecrit jamais).
    # Console arretee proprement : plus de -wal ni de -shm, tout est dans console.db, et le
    # dossier interdit de les creer : lecture sans verrou (immutable) ; console en marche :
    # lecture normale, -wal et -shm existent.
    src="$base"
    ro=""
    if [ "$nom" = console ]; then
        ro=-readonly
        [ -e "$base-wal" ] || src="file:$base?immutable=1"
    fi
    if ! sqlite3 $ro "$src" "VACUUM INTO '$dest.tmp'"; then
        echo "$nom : copie en erreur, base non sauvegardee" >&2
        rm -f "$dest.tmp"
        ECHEC=1
        continue
    fi
    # La copie de console.db n'est lisible que par le collecteur (sauvegarde/ est en groupe hydro-complet)
    [ "$nom" = console ] && chmod 0600 "$dest.tmp"
    mv -f "$dest.tmp" "$dest"
    echo "$nom : $dest"
done
exit "$ECHEC"
