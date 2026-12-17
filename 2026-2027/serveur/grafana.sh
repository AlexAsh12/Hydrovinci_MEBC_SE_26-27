#!/bin/bash
# Installe ou met a jour Grafana pour l'equipe : tableaux libres sur la base complete.
#   - paquet du depot officiel de Grafana, extension SQLite verifiee par son empreinte
#   - ecoute en local ; publie sur le reseau Tailscale seulement, port 8444 (jamais Funnel)
#   - pas de mot de passe : Tailscale dit qui est connecte
#   - base lue en lecture seule ; tableaux et reglages viennent de grafana/
#
# Usage, apres installer.sh :
#   sudo ./grafana.sh
# Peut etre relance sans risque ; installer.sh le relance ensuite a chaque mise a jour.
set -euo pipefail

CLE_GRAFANA=B53AE77BADB630A683046005963FA27710458545
EXTENSION=frser-sqlite-datasource
EXTENSION_VERSION=4.1.3
EXTENSION_SHA256=bab71b796ecbb230bfe0fa66c32cde8693f4e014db24724c9c14702ff653d7ee
PORT=3000
PORT_EQUIPE=8444
CONF=/etc/hydro-serveur/serveur.conf
OPT=/opt/hydro-grafana
ICI=$(cd "$(dirname "$0")" && pwd)

[ "$(id -u)" -eq 0 ] || { echo "A lancer avec sudo : sudo ./grafana.sh" >&2; exit 1; }
if [ ! -f "$CONF" ] || ! grep -q grafana /opt/hydro-serveur/hydro_serveur/config.py 2>/dev/null; then
    echo "Lancer d'abord : sudo ./installer.sh" >&2
    exit 1
fi
NOM=$(tailscale status --json | python3 -c '
import json, sys
print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))')
if ! printf '%s' "$NOM" | grep -Eq '^[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$'; then
    echo "Nom Tailscale de la Pi introuvable : connecter Tailscale, puis relancer" >&2
    exit 1
fi
TRAVAIL=$(mktemp -d)
trap 'rm -rf "$TRAVAIL"' EXIT

echo "== Grafana (depot officiel ; environ 400 Mo a telecharger la premiere fois)"
# Le depot ne peut installer que le paquet grafana, signe par cette cle et aucune autre
export DEBIAN_FRONTEND=noninteractive
apt-get install -y gnupg unzip curl
curl -fsSL https://apt.grafana.com/gpg-full.key -o "$TRAVAIL/cles.asc"
install -d -m 0700 "$TRAVAIL/gpg"
gpg --homedir "$TRAVAIL/gpg" --batch --quiet --import "$TRAVAIL/cles.asc"
gpg --homedir "$TRAVAIL/gpg" --batch --export "$CLE_GRAFANA" > "$TRAVAIL/grafana.gpg"
[ -s "$TRAVAIL/grafana.gpg" ] || { echo "Cle de Grafana inattendue : rien n'est installe" >&2; exit 1; }
install -m 0644 -o root -g root "$TRAVAIL/grafana.gpg" /usr/share/keyrings/grafana.gpg
echo "deb [signed-by=/usr/share/keyrings/grafana.gpg] https://apt.grafana.com stable main" \
    > /etc/apt/sources.list.d/grafana.list
cat > /etc/apt/preferences.d/grafana <<'EOF'
Package: *
Pin: origin apt.grafana.com
Pin-Priority: -1

Package: grafana
Pin: origin apt.grafana.com
Pin-Priority: 500
EOF
apt-get update
apt-get install -y -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold grafana

echo "== Extension SQLite"
install -d -m 0755 -o root -g root "$OPT" "$OPT/plugins" "$OPT/aucun"
if [ "$(cat "$OPT/extension" 2>/dev/null || true)" != "$EXTENSION_SHA256" ]; then
    curl -fsSL "https://grafana.com/api/plugins/$EXTENSION/versions/$EXTENSION_VERSION/download" \
        -o "$TRAVAIL/extension.zip"
    echo "$EXTENSION_SHA256  $TRAVAIL/extension.zip" | sha256sum -c --quiet
    unzip -q "$TRAVAIL/extension.zip" -d "$TRAVAIL/extension"
    chown -R root:root "$TRAVAIL/extension"
    chmod -R u=rwX,go=rX "$TRAVAIL/extension"
    chmod 0755 "$TRAVAIL/extension/$EXTENSION"/gpx_*
    rm -rf "${OPT:?}/plugins/$EXTENSION"
    mv "$TRAVAIL/extension/$EXTENSION" "$OPT/plugins/$EXTENSION"
    echo "$EXTENSION_SHA256" > "$OPT/extension"
fi

echo "== Tableaux et reglages"
rm -rf "$OPT/reglages" "$OPT/tableaux"
cp -r "$ICI/grafana/reglages" "$OPT/reglages"
install -d "$OPT/tableaux" "$OPT/reglages/plugins" "$OPT/reglages/alerting"
python3 "$ICI/grafana/tableaux.py" "$OPT/tableaux"
sed "s/__NOM__/$NOM/g" "$ICI/grafana/grafana.env" > "$OPT/grafana.env"
chown -R root:root "$OPT"
chmod -R u=rwX,go=rX "$OPT"
install -d -m 0755 /etc/systemd/system/grafana-server.service.d
install -m 0644 -o root -g root "$ICI/systemd/grafana-server.conf" \
    /etc/systemd/system/grafana-server.service.d/hydrovinci.conf

echo "== Pare-feu"
# Numero plutot que nom : si Grafana est desinstalle, les regles se chargent encore au demarrage
install -d -m 0755 -o root -g root /etc/hydro-serveur/pare-feu
cat > "$TRAVAIL/grafana.nft" <<EOF
table inet hydrovinci_grafana
delete table inet hydrovinci_grafana

table inet hydrovinci_grafana {
    chain sortie {
        type filter hook output priority filter; policy accept;
        # Grafana croit l'en-tete de Tailscale : en local, seul Tailscale (root) peut lui parler
        oif lo tcp dport $PORT meta skuid != 0 reject with tcp reset
        # Grafana repond, n'ouvre jamais de connexion, meme vers la Pi
        meta skuid $(id -u grafana) ct state established,related accept
        meta skuid $(id -u grafana) drop
    }
}
EOF
nft -c -f "$TRAVAIL/grafana.nft"
install -m 0644 -o root -g root "$TRAVAIL/grafana.nft" /etc/hydro-serveur/pare-feu/grafana.nft
nft -f /etc/hydro-serveur/pare-feu/grafana.nft
grep -q 'pare-feu/\*\.nft' /etc/nftables.conf \
    || echo "ATTENTION : relancer sudo ./installer.sh, sinon ces regles se perdent au redemarrage" >&2

echo "== Demarrage (une minute la premiere fois)"
systemctl daemon-reload
systemctl enable grafana-server
systemctl restart grafana-server
PRET=0
for _ in $(seq 1 120); do
    if curl -fs -o /dev/null --max-time 2 "http://127.0.0.1:$PORT/api/health"; then PRET=1; break; fi
    sleep 1
done
if [ "$PRET" -eq 0 ]; then
    echo "Grafana ne repond pas : sudo journalctl -u grafana-server -n 40" >&2
    exit 1
fi
# Sans l'en-tete de Tailscale, personne n'entre
CODE=$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 "http://127.0.0.1:$PORT/api/dashboards/home")
if [ "$CODE" != 401 ]; then
    systemctl disable --now grafana-server
    echo "Grafana repond $CODE a un inconnu au lieu de le refuser : arrete, rien n'est publie" >&2
    exit 1
fi

echo "== Publication sur le reseau Tailscale, et lien dans la console"
timeout 30 tailscale serve --bg --https=$PORT_EQUIPE "http://127.0.0.1:$PORT" </dev/null
ADRESSE="https://$NOM:$PORT_EQUIPE/"
NOUVEAU=$(mktemp /etc/hydro-serveur/serveur.conf.XXXXXX)
trap 'rm -rf "$TRAVAIL" "$NOUVEAU"' EXIT
# Sur une copie, verifiee avant de remplacer serveur.conf, que tout le serveur lit
awk -v adresse="$ADRESSE" '
{ l = $0; gsub(/\r/, "", l); sub(/^[ \t]+/, "", l); sub(/[ \t]+$/, "", l) }
l ~ /^\[/ { s = l; print; if (s == "[console]") print "grafana = " adresse; next }
s == "[console]" && tolower(l) ~ /^grafana[ \t]*[=:]/ { next }
{ print }' "$CONF" > "$NOUVEAU"
PYTHONPATH=/opt/hydro-serveur /opt/hydro-serveur/venv/bin/python -c '
import sys
from hydro_serveur.config import charger_console
assert charger_console(sys.argv[1])[1].grafana == sys.argv[2], "adresse absente apres edition"' \
    "$NOUVEAU" "$ADRESSE"
if ! cmp -s "$NOUVEAU" "$CONF"; then
    cat "$NOUVEAU" > "$CONF"
    systemctl restart hydro-console
fi

echo "Grafana : $ADRESSE depuis un appareil du reseau Tailscale"
