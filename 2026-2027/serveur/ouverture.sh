#!/bin/bash
# Ouvre ou ferme le SITE PUBLIC sur Internet. La console n'est jamais ouverte : elle reste sur
# le reseau Tailscale de l'equipe, port 443.
#
#   sudo ./ouverture.sh etat                 qui peut voir le site en ce moment
#   sudo ./ouverture.sh essai                adresse publique de test (Tailscale Funnel, port 8443)
#   sudo ./ouverture.sh fin-essai            retour a l'equipe seulement
#   sudo ./ouverture.sh domaine SITE.DOMAINE dit si l'adresse est prete pour le tunnel (ne change rien)
#   sudo ./ouverture.sh tunnel SITE.DOMAINE  ouverture definitive par Cloudflare Tunnel
#   sudo ./ouverture.sh fin-tunnel           ferme le tunnel
#
# Se lance a la main, apres installer.sh, qui n'ouvre jamais rien sur Internet.
# Le tunnel demande que le DNS du domaine soit deja gere par Cloudflare : INSTALLATION.md, partie 5.
set -euo pipefail

SITE=http://127.0.0.1:8082
PORT_ESSAI=8443
CONF=/etc/hydro-serveur/serveur.conf
TUNNEL=/etc/hydro-tunnel
NOM_TUNNEL=hydrovinci-site
ICI=$(cd "$(dirname "$0")" && pwd)

usage() { sed -n '5,10s/^#   //p' "$0" >&2; exit 2; }

[ "$(id -u)" -eq 0 ] || { echo "A lancer avec sudo" >&2; exit 1; }

# Ports ouverts a tout Internet par Funnel, un par ligne
ports_funnel() {
    tailscale serve status --json | python3 -c '
import json, sys
def ports(c):
    for hote, ouvert in (c.get("AllowFunnel") or {}).items():
        if ouvert:
            yield hote.rpartition(":")[2]
    for sous in (c.get("Foreground") or {}).values():
        yield from ports(sous)
print("\n".join(sorted(set(ports(json.load(sys.stdin) or {})))))'
}

nom_ts() {
    tailscale status --json | python3 -c '
import json, sys
print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))'
}

# Rien d'autre que le site ne doit etre ouvert
verifier_console() {
    local port mauvais=0 ports
    ports=$(ports_funnel)
    for port in $ports; do
        if [ "$port" != "$PORT_ESSAI" ]; then
            echo "DANGER : le port $port est ouvert a tout Internet par Funnel. Le fermer :" >&2
            echo "  sudo tailscale funnel --https=$port off && sudo ./installer.sh" >&2
            mauvais=1
        fi
    done
    return $mauvais
}

# Adresse demandee, en minuscules, si elle a la forme d'un nom de domaine
hote_valide() {
    local hote=${1,,}
    printf '%s' "$hote" | grep -Eq '^([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}$' || usage
    printf '%s' "$hote"
}

site_repond() {
    curl -fsS -o /dev/null --max-time 5 "$SITE/" \
        || { echo "Le site ne repond pas : sudo systemctl status hydro-site" >&2; exit 1; }
}

# En-tete qui porte l'adresse du visiteur, pour les limites par visiteur
entete_visiteur() {
    if grep -q '^entete_visiteur *=' "$CONF"; then
        sed -i "s/^entete_visiteur *=.*/entete_visiteur = $1/" "$CONF"
    elif grep -q '^\[site\]' "$CONF"; then
        sed -i "/^\[site\]/a entete_visiteur = $1" "$CONF"
    else
        printf '\n[site]\nentete_visiteur = %s\n' "$1" >> "$CONF"
    fi
    systemctl restart hydro-site
}

etat() {
    local nom hote
    nom=$(nom_ts)
    echo "Service hydro-site : $(systemctl is-active hydro-site || true)"
    echo "Equipe             : https://$nom:$PORT_ESSAI (reseau Tailscale)"
    if ports_funnel | grep -qx "$PORT_ESSAI"; then
        echo "Essai public       : OUVERT a tout Internet, https://$nom:$PORT_ESSAI"
    else
        echo "Essai public       : ferme"
    fi
    if systemctl is-active --quiet hydro-tunnel 2>/dev/null; then
        hote=$(sed -n 's/^ *- hostname: *//p' "$TUNNEL/config.yml")
        if curl -fsS -o /dev/null --max-time 10 "https://$hote/" 2>/dev/null; then
            echo "Tunnel Cloudflare  : OUVERT, https://$hote repond"
        else
            echo "Tunnel Cloudflare  : lance, mais https://$hote ne repond pas (encore ?)"
            echo "                     voir : sudo journalctl -u hydro-tunnel -n 30"
        fi
    else
        echo "Tunnel Cloudflare  : ferme"
    fi
    verifier_console
}

fermer_essai() {
    tailscale funnel --https=$PORT_ESSAI off >/dev/null 2>&1 || true
    timeout 30 tailscale serve --bg --https=$PORT_ESSAI "$SITE" </dev/null
    if ports_funnel | grep -qx "$PORT_ESSAI"; then
        echo "Funnel est encore ouvert sur le port $PORT_ESSAI : tailscale funnel status" >&2
        exit 1
    fi
}

case "${1:-}" in
etat)
    etat
    ;;
essai)
    if systemctl is-active --quiet hydro-tunnel 2>/dev/null; then
        echo "Le site est deja ouvert par le tunnel : sudo ./ouverture.sh fin-tunnel d'abord" >&2
        exit 1
    fi
    site_repond
    verifier_console
    echo "Le site public va etre visible par tout Internet (la console, non)."
    # La premiere fois, Tailscale affiche un lien pour autoriser Funnel sur cette machine
    tailscale funnel --bg --https=$PORT_ESSAI "$SITE"
    etat
    ;;
fin-essai)
    fermer_essai
    etat
    ;;
domaine)
    HOTE=$(hote_valide "${2:-}")
    python3 "$ICI/verifier_domaine.py" "$HOTE" || exit 1
    echo "Pour ouvrir le site a tout Internet : sudo ./ouverture.sh tunnel $HOTE"
    ;;
tunnel)
    HOTE=$(hote_valide "${2:-}")
    python3 "$ICI/verifier_domaine.py" "$HOTE" || exit 1
    site_repond
    verifier_console
    id -u hydro-tunnel >/dev/null 2>&1 || { echo "Lancer d'abord : sudo ./installer.sh" >&2; exit 1; }

    echo "== cloudflared (depot officiel de Cloudflare)"
    install -d -m 0755 /usr/share/keyrings
    curl -fsSL https://pkg.cloudflare.com/cloudflare-main.gpg -o /usr/share/keyrings/cloudflare-main.gpg
    echo "deb [signed-by=/usr/share/keyrings/cloudflare-main.gpg] https://pkg.cloudflare.com/cloudflared any main" \
        > /etc/apt/sources.list.d/cloudflared.list
    apt-get update
    apt-get install -y cloudflared

    # Le certificat de compte peut creer et supprimer des tunnels : garde le temps de la mise
    # en place seulement. Le tunnel, lui, n'a besoin que de son propre fichier.
    install -d -m 0750 -o root -g hydro-tunnel "$TUNNEL"
    TRAVAIL=$(mktemp -d)
    trap 'rm -rf "$TRAVAIL"' EXIT
    export HOME=$TRAVAIL
    CERT=$TRAVAIL/.cloudflared/cert.pem
    echo "== Ouvrir le lien ci-dessous avec le compte Cloudflare de l'equipe et choisir le domaine"
    cloudflared tunnel login
    [ -s "$CERT" ] || { echo "Connexion a Cloudflare non terminee" >&2; exit 1; }

    # Relance : reprendre le tunnel deja cree, s'il existe encore chez Cloudflare
    ID=$(cat "$TUNNEL/identifiant" 2>/dev/null || true)
    if [ -z "$ID" ] || [ ! -s "$TUNNEL/$ID.json" ] \
            || ! cloudflared tunnel --origincert "$CERT" info "$ID" >/dev/null 2>&1; then
        if ! cloudflared tunnel --origincert "$CERT" create --credentials-file "$TRAVAIL/tunnel.json" "$NOM_TUNNEL"; then
            echo "Tunnel non cree. S'il existe deja un tunnel $NOM_TUNNEL chez Cloudflare, le supprimer" >&2
            echo "dans son tableau de bord (Zero Trust, Tunnels), puis relancer cette commande." >&2
            exit 1
        fi
        ID=$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["TunnelID"])' "$TRAVAIL/tunnel.json")
        install -m 0640 -o root -g hydro-tunnel "$TRAVAIL/tunnel.json" "$TUNNEL/$ID.json"
        printf '%s\n' "$ID" > "$TUNNEL/identifiant"
    fi
    if ! cloudflared tunnel --origincert "$CERT" route dns "$ID" "$HOTE"; then
        echo "L'adresse $HOTE n'a pas pu etre reliee au tunnel. Si elle existe deja dans le DNS de" >&2
        echo "Cloudflare (copiee d'OVH), verifier qu'elle ne sert plus, l'y supprimer, puis relancer." >&2
        exit 1
    fi

    # Le site et rien d'autre ; le pare-feu de installer.sh interdit aussi au tunnel tout autre
    # port de la Pi
    cat > "$TUNNEL/config.yml" <<EOF
tunnel: $ID
credentials-file: $TUNNEL/$ID.json
ingress:
  - hostname: $HOTE
    service: $SITE
  - service: http_status:404
EOF
    chown root:hydro-tunnel "$TUNNEL/config.yml"
    chmod 0640 "$TUNNEL/config.yml"
    cloudflared tunnel --config "$TUNNEL/config.yml" ingress validate

    fermer_essai
    entete_visiteur CF-Connecting-IP
    install -m 0644 -o root -g root "$ICI/systemd/hydro-tunnel.service" /etc/systemd/system/
    systemctl daemon-reload
    systemctl enable hydro-tunnel
    systemctl restart hydro-tunnel
    etat
    ;;
fin-tunnel)
    systemctl disable --now hydro-tunnel
    entete_visiteur X-Forwarded-For
    etat
    echo "Le tunnel et l'adresse restent declares chez Cloudflare : a supprimer dans son tableau de bord si besoin."
    ;;
*)
    usage
    ;;
esac
