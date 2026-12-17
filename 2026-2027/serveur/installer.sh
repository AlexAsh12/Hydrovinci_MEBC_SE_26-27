#!/bin/bash
# Mise en place de base du serveur sol (Raspberry Pi 4, Raspberry Pi OS Lite 64 bits) :
#   - mises a jour, dont les correctifs de securite installes tout seuls
#   - SSH par cle uniquement, pas de connexion root
#   - pare-feu : SSH depuis le reseau local, tout depuis Tailscale, le reste bloque
#   - Tailscale (meme reseau que le bateau)
#   - Wi-Fi sans mise en veille, Bluetooth coupe, journaux limites
#   - utilisateurs et groupes du serveur sol, avec une regle de pare-feu qui
#     n'autorise le collecteur et la console qu'a parler au bateau (BATEAU_TS) et en local
#   - collecteur du serveur sol : code, environnement Python, configuration,
#     dossiers de donnees, services systemd, sauvegarde quotidienne des bases
#   - console d'equipe : service systemd (127.0.0.1:8081), section [console] de serveur.conf,
#     publication HTTPS sur le reseau Tailscale par "tailscale serve" (jamais Funnel)
#   - site public : service systemd (127.0.0.1:8082), publie sur le reseau Tailscale seulement
#     (port 8443). L'ouverture sur Internet se fait a part, a la main : ouverture.sh
#   - Grafana : s'installe a part, avec grafana.sh ; deja installe, il est mis a jour a la fin
#
# Usage, depuis le depot :
#   cd ~/Hydrovinci_MEBC_SE_26-27/2026-2027/serveur
#   sudo ./installer.sh
# Peut etre relance sans risque. A la premiere fois, ouvrir le lien de
# connexion Tailscale affiche avec le compte Tailscale de l'equipe.
# Adresse Tailscale du bateau (autre valeur : sudo BATEAU_TS=100.x.y.z ./installer.sh).
set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
    echo "A lancer avec sudo : sudo ./installer.sh" >&2
    exit 1
fi

CONF=/etc/hydro-serveur/serveur.conf
ICI=$(cd "$(dirname "$0")" && pwd)
UTILISATEUR=${SUDO_USER:-hydrovinci}
NOM=$(hostname)
REDEMARRAGE=0

# Cette adresse finit dans les regles nftables : IPv4 stricte, chaque nombre de 0 a 255
ipv4_valide() {
    printf '%s' "$1" | grep -Eq '^[0-9]{1,3}(\.[0-9]{1,3}){3}$' || return 1
    local octet
    for octet in $(printf '%s' "$1" | tr '.' ' '); do
        [ "$((10#$octet))" -le 255 ] || return 1
    done
}

# Ligne "flux = http://<adresse>[:<port>]/flux" de [bateau], son adresse et son port
flux_ligne() {
    awk '/^\[/ { section = $0 } section == "[bateau]" && /^flux *=/ { print; exit }' "$1"
}
flux_hote() {
    flux_ligne "$1" | sed -n 's|^flux *= *http://\([^/:[:space:]]*\)\(:[0-9]*\)\{0,1\}/.*$|\1|p'
}
flux_port() {
    flux_ligne "$1" | sed -n 's|^flux *= *http://[^/:[:space:]]*:\([0-9][0-9]*\)/.*$|\1|p'
}

if [ -n "${BATEAU_TS:-}" ]; then
    if [ -f "$CONF" ]; then
        HOTE_CONF=$(flux_hote "$CONF")
        if [ "$HOTE_CONF" != "$BATEAU_TS" ]; then
            echo "ATTENTION : $CONF est conserve tel quel (flux sur '${HOTE_CONF:-?}'), pas sur $BATEAU_TS :" >&2
            echo "            a corriger a la main pour que le collecteur joigne le bateau" >&2
        fi
    fi
elif [ -f "$CONF" ]; then
    BATEAU_TS=$(flux_hote "$CONF")
    PORT_CONF=$(flux_port "$CONF")
    if [ -z "$BATEAU_TS" ]; then
        echo "Adresse du bateau introuvable dans $CONF : relancer avec BATEAU_TS=100.x.y.z" >&2
        exit 1
    fi
    # serveur.conf peut viser le bateau simule (127.0.0.1:8090) : ce n'est pas le bateau, le
    # pare-feu ne doit pas le prendre pour lui
    if [[ "$BATEAU_TS" == 127.* ]] || { [ -n "$PORT_CONF" ] && [ "$((10#$PORT_CONF))" -ne 80 ]; }; then
        echo "$CONF vise $BATEAU_TS${PORT_CONF:+:$PORT_CONF}, pas le bateau (bateau simule ?) :" >&2
        echo "relancer avec l'adresse Tailscale du bateau : sudo BATEAU_TS=100.x.y.z ./installer.sh" >&2
        exit 1
    fi
else
    BATEAU_TS=100.117.22.0
fi
if ! ipv4_valide "$BATEAU_TS"; then
    echo "L'adresse du bateau n'est pas une adresse IPv4 valide : $BATEAU_TS" >&2
    exit 1
fi

if [ ! -s "/home/$UTILISATEUR/.ssh/authorized_keys" ]; then
    echo "Aucune cle SSH pour $UTILISATEUR : le SSH par mot de passe va etre coupe, ajouter une cle d'abord" >&2
    exit 1
fi

echo "== Mises a jour"
export DEBIAN_FRONTEND=noninteractive
APT_OPTIONS=(-y -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold)
apt-get update
apt-get full-upgrade "${APT_OPTIONS[@]}"
apt-get install "${APT_OPTIONS[@]}" nftables unattended-upgrades curl python3-venv sqlite3

echo "== Correctifs de securite installes chaque jour, sans redemarrage automatique"
cat > /etc/apt/apt.conf.d/20auto-upgrades <<'EOF'
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
EOF
cat > /etc/apt/apt.conf.d/52hydrovinci-unattended-upgrades <<'EOF'
Unattended-Upgrade::Origins-Pattern {
        "origin=Tailscale";
};
Unattended-Upgrade::Automatic-Reboot "false";
EOF

echo "== SSH : cle uniquement"
cat > /etc/ssh/sshd_config.d/10-hydrovinci.conf <<EOF
# Lu avant 50-cloud-init.conf : la premiere valeur trouvee l'emporte
PasswordAuthentication no
KbdInteractiveAuthentication no
AuthenticationMethods publickey
PermitRootLogin no
AllowUsers $UTILISATEUR
X11Forwarding no
MaxAuthTries 3
LoginGraceTime 20
ClientAliveInterval 60
ClientAliveCountMax 3
EOF
sshd -t
systemctl reload ssh

echo "== Paquet Tailscale (depot officiel)"
. /etc/os-release
DEPOT="https://pkgs.tailscale.com/stable/$ID/$VERSION_CODENAME"
if ! curl -fsI "$DEPOT.tailscale-keyring.list" >/dev/null; then
    DEPOT="https://pkgs.tailscale.com/stable/debian/$VERSION_CODENAME"
fi
mkdir -p /usr/share/keyrings
curl -fsSL "$DEPOT.noarmor.gpg" -o /usr/share/keyrings/tailscale-archive-keyring.gpg
curl -fsSL "$DEPOT.tailscale-keyring.list" -o /etc/apt/sources.list.d/tailscale.list
apt-get update
apt-get install "${APT_OPTIONS[@]}" tailscale
# Pas d'envoi des journaux internes de Tailscale vers ses serveurs
if grep -q '^FLAGS=' /etc/default/tailscaled 2>/dev/null; then
    sed -i 's/^FLAGS=.*/FLAGS="--no-logs-no-support"/' /etc/default/tailscaled
else
    echo 'FLAGS="--no-logs-no-support"' >> /etc/default/tailscaled
fi
systemctl enable tailscaled
if ! grep -q -- '--no-logs-no-support' "/proc/$(systemctl show -p MainPID --value tailscaled)/cmdline" 2>/dev/null; then
    systemctl restart tailscaled
fi

echo "== Utilisateurs du serveur sol"
# Avant le pare-feu : nftables resout le nom hydro-collecte au chargement des regles
for groupe in hydro-complet hydro-public hydro-commandes hydro-import; do
    groupadd --system -f "$groupe"
done
if ! id -u hydro-collecte >/dev/null 2>&1; then
    useradd --system --no-create-home --shell /usr/sbin/nologin --user-group hydro-collecte
fi
if ! id -u hydro-console >/dev/null 2>&1; then
    useradd --system --no-create-home --shell /usr/sbin/nologin --user-group hydro-console
fi
# hydro-site : site public ; hydro-tunnel : tunnel Cloudflare (ouverture.sh), sans effet avant
for utilisateur in hydro-site hydro-tunnel; do
    if ! id -u "$utilisateur" >/dev/null 2>&1; then
        useradd --system --no-create-home --shell /usr/sbin/nologin --user-group "$utilisateur"
    fi
done
usermod -aG hydro-public hydro-site
usermod -aG hydro-complet,hydro-commandes,hydro-import hydro-console
usermod -aG hydro-complet,hydro-commandes,hydro-import "$UTILISATEUR"

echo "== Pare-feu"
# Table a part, sans "flush ruleset" : les regles de Tailscale restent en place
install -d -m 0755 -o root -g root /etc/hydro-serveur /etc/hydro-serveur/pare-feu
REGLES=$(mktemp /etc/nftables.conf.XXXXXX)
trap 'rm -f "$REGLES"' EXIT
cat > "$REGLES" <<'EOF'
#!/usr/sbin/nft -f
table inet hydrovinci
delete table inet hydrovinci

table inet hydrovinci {
    set reseaux_locaux_v4 {
        type ipv4_addr; flags interval
        elements = { 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16 }
    }
    set reseaux_locaux_v6 {
        type ipv6_addr; flags interval
        elements = { fc00::/7, fe80::/10 }
    }

    chain entree {
        type filter hook input priority filter; policy drop;
        ct state established,related accept
        ct state invalid drop
        iif lo accept
        meta l4proto { icmp, ipv6-icmp } accept
        iifname "tailscale0" accept
        udp dport 41641 accept comment "Tailscale, liaison directe"
        udp dport { 68, 546 } accept comment "DHCP"
        ip saddr @reseaux_locaux_v4 udp dport 5353 accept comment "mDNS (rpi-serveur.local)"
        ip6 saddr @reseaux_locaux_v6 udp dport 5353 accept comment "mDNS (rpi-serveur.local)"
        ip saddr @reseaux_locaux_v4 tcp dport 22 accept
        ip6 saddr @reseaux_locaux_v6 tcp dport 22 accept
        tcp dport 22 reject with tcp reset
    }

    chain transfert {
        type filter hook forward priority filter; policy drop;
    }

    chain sortie {
        type filter hook output priority filter; policy accept;
        meta skuid "hydro-collecte" oif lo accept
        meta skuid "hydro-collecte" ip daddr __BATEAU_TS__ tcp dport 80 accept
        meta skuid "hydro-collecte" drop
        meta skuid "hydro-console" oif lo accept
        meta skuid "hydro-console" ip daddr __BATEAU_TS__ tcp dport 80 accept
        meta skuid "hydro-console" drop
        # site public : repond a ses visiteurs, n'ouvre jamais de connexion, meme vers la Pi
        meta skuid "hydro-site" ct state established,related accept
        meta skuid "hydro-site" drop
        # tunnel : Cloudflare (7844), les DNS et le site ; ni la console ni le reseau local
        meta skuid "hydro-tunnel" oif lo tcp dport 8082 accept
        meta skuid "hydro-tunnel" meta l4proto { tcp, udp } th dport 53 accept
        meta skuid "hydro-tunnel" ip daddr != @reseaux_locaux_v4 ip daddr != 127.0.0.0/8 meta l4proto { tcp, udp } th dport 7844 accept
        meta skuid "hydro-tunnel" ip6 daddr != @reseaux_locaux_v6 ip6 daddr != ::1 meta l4proto { tcp, udp } th dport 7844 accept
        meta skuid "hydro-tunnel" drop
    }
}

# Regles ajoutees par grafana.sh
include "/etc/hydro-serveur/pare-feu/*.nft"
EOF
sed -i "s/__BATEAU_TS__/$BATEAU_TS/g" "$REGLES"
# Verification sur le fichier temporaire : /etc/nftables.conf (lu au demarrage) n'est
# remplace que par des regles valides
nft -c -f "$REGLES"
install -m 0644 -o root -g root "$REGLES" /etc/nftables.conf
nft -f /etc/nftables.conf
systemctl enable nftables

echo "== Wi-Fi sans mise en veille (pris en compte au redemarrage)"
cat > /etc/NetworkManager/conf.d/10-wifi-sans-veille.conf <<'EOF'
[connection]
wifi.powersave = 2
EOF

echo "== Bluetooth coupe"
systemctl disable --now bluetooth.service 2>/dev/null || true
systemctl disable --now hciuart.service 2>/dev/null || true
if ! grep -q '^dtoverlay=disable-bt' /boot/firmware/config.txt; then
    printf '\n[all]\ndtoverlay=disable-bt\n' >> /boot/firmware/config.txt
    REDEMARRAGE=1
fi

echo "== Journaux limites a 200 Mo"
mkdir -p /etc/systemd/journald.conf.d
cat > /etc/systemd/journald.conf.d/10-hydrovinci.conf <<'EOF'
[Journal]
SystemMaxUse=200M
EOF
systemctl restart systemd-journald

echo "== Serveur sol : collecteur"
# Code : copie propre, sans __pycache__ (remplace la version precedente)
install -d -m 0755 /opt/hydro-serveur
rm -rf /opt/hydro-serveur/hydro_serveur
cp -r "$ICI/hydro_serveur" /opt/hydro-serveur/hydro_serveur
find /opt/hydro-serveur/hydro_serveur -name __pycache__ -type d -prune -exec rm -rf {} +
chown -R root:root /opt/hydro-serveur/hydro_serveur
chmod -R u=rwX,go=rX /opt/hydro-serveur/hydro_serveur
# Page du bateau, pour la copie de son ecran dans la console
rm -rf /opt/hydro-serveur/ecran
cp -r "$ICI/../pi0/web" /opt/hydro-serveur/ecran
chown -R root:root /opt/hydro-serveur/ecran
chmod -R u=rwX,go=rX /opt/hydro-serveur/ecran
install -m 0644 -o root -g root "$ICI/requirements.txt" /opt/hydro-serveur/requirements.txt
install -m 0755 -o root -g root "$ICI/sauvegarder.sh" /opt/hydro-serveur/sauvegarder.sh
if [ ! -x /opt/hydro-serveur/venv/bin/python ]; then
    python3 -m venv /opt/hydro-serveur/venv
fi
/opt/hydro-serveur/venv/bin/pip install -r /opt/hydro-serveur/requirements.txt

# Configuration : jamais ecrasee, l'equipe peut l'avoir modifiee
install -d -m 0755 -o root -g root /etc/hydro-serveur
if [ ! -f "$CONF" ]; then
    install -m 0644 -o root -g root "$ICI/serveur.conf.exemple" "$CONF"
    sed -i "s|^flux *=.*|flux = http://$BATEAU_TS/flux|" "$CONF"
    if ! grep -qx "flux = http://$BATEAU_TS/flux" "$CONF"; then
        echo "La ligne flux de $CONF n'a pas pris l'adresse $BATEAU_TS : verifier serveur.conf.exemple" >&2
        exit 1
    fi
fi

# Donnees : le bit setgid (2 en tete) donne aux bases le groupe du dossier, lisible par
# la console et Grafana
D=/var/lib/hydro-serveur
install -d -m 0755 -o hydro-collecte -g hydro-collecte "$D"
install -d -m 2750 -o hydro-collecte -g hydro-complet "$D/complet" "$D/boite-noire" "$D/sauvegarde"
install -d -m 2750 -o hydro-collecte -g hydro-public "$D/public"
install -d -m 2770 -o hydro-collecte -g hydro-import "$D/import" "$D/import/refuses"
# Certaines versions d'install oublient le bit setgid : on le force
chmod 2750 "$D/complet" "$D/boite-noire" "$D/sauvegarde" "$D/public"
chmod 2770 "$D/import" "$D/import/refuses"
# Console : sa base (console.db) est a elle, le groupe hydro-console y donne la lecture a la
# sauvegarde ; cartes : deposees a la main par root, en lecture seule pour la console
install -d -m 2750 -o hydro-console -g hydro-console "$D/console"
chmod 2750 "$D/console"
install -d -m 0755 -o root -g root "$D/carte"

install -m 0644 -o root -g root "$ICI"/systemd/hydro-collecteur.service \
    "$ICI"/systemd/hydro-console.service "$ICI"/systemd/hydro-site.service "$ICI"/systemd/hydro-sauvegarde.service "$ICI"/systemd/hydro-sauvegarde.timer \
    /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now hydro-collecteur hydro-sauvegarde.timer
systemctl restart hydro-collecteur
systemctl enable hydro-site
systemctl restart hydro-site

echo "== Connexion au reseau Tailscale de l'equipe"
# --accept-dns=false : NetworkManager garde la main sur les DNS
if tailscale status --json 2>/dev/null | grep -q '"BackendState": *"Running"'; then
    tailscale set --hostname="$NOM" --accept-dns=false
else
    tailscale up --hostname="$NOM" --accept-dns=false --timeout=90s \
        || echo "(pas encore connecte : ouvrir le lien ci-dessus, la Pi rejoindra le reseau des que ce sera fait)"
fi

echo "== Serveur sol : console d'equipe"
# Apres Tailscale : la section [console] de serveur.conf prend le nom .ts.net de la Pi
NOM_TS=$(tailscale status --json 2>/dev/null | python3 -c '
import json, sys
try:
    print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))
except Exception:
    pass
' 2>/dev/null || true)
if [ -n "$NOM_TS" ] && ! printf '%s' "$NOM_TS" | grep -Eq '^[A-Za-z0-9.-]+$'; then
    NOM_TS=""
fi
# Placeholder ecrit quand Tailscale n'est pas encore connecte : la console demarre mais
# aucune connexion ne marche tant qu'il n'est pas remplace
PLACEHOLDER=A-REMPLIR.ts.net
CONSOLE_A_REMPLIR=0
CONSOLE_CONF_KO=0
# Etat de [console] (en-tete, cles, casse, espaces, CRLF et "cle: valeur" toleres comme par
# configparser) : en-tete present, origine non vide, rp_id non vide, origine = placeholder
read -r C_ENTETE C_ORIGINE C_RPID C_PLACEHOLDER < <(awk '
{ l = $0; gsub(/\r/, "", l); sub(/^[ \t]+/, "", l); sub(/[ \t]+$/, "", l) }
l ~ /^\[/ { s = l; if (s == "[console]") h = 1; next }
s == "[console]" {
    k = tolower(l); v = l; sub(/^[^=:]*[=:][ \t]*/, "", v)
    if (k ~ /^origine[ \t]*[=:]/ && v != "") { o = 1; if (v ~ /A-REMPLIR/) p = 1 }
    if (k ~ /^rp_id[ \t]*[=:]/ && v != "") r = 1
}
END { printf "%d %d %d %d\n", h, o, r, p }' "$CONF")
HOTE_CONSOLE=""
if [ "$C_ORIGINE" -eq 0 ]; then
    HOTE_CONSOLE=${NOM_TS:-$PLACEHOLDER}
    [ -n "$NOM_TS" ] || CONSOLE_A_REMPLIR=1
elif [ "$C_PLACEHOLDER" -eq 1 ]; then
    if [ -n "$NOM_TS" ]; then HOTE_CONSOLE=$NOM_TS; else CONSOLE_A_REMPLIR=1; fi
fi
if [ -n "$HOTE_CONSOLE" ]; then
    # Edition sur une copie, validee avec le vrai chargeur avant de remplacer serveur.conf (que
    # le collecteur lit aussi) ; le reste du fichier n'est pas touche. Une cle origine ou rp_id
    # vide est remplacee, jamais doublee.
    NOUVEAU=$(mktemp /etc/hydro-serveur/serveur.conf.XXXXXX)
    awk -v h="$C_ENTETE" -v o="$C_ORIGINE" -v r="$C_RPID" -v p="$C_PLACEHOLDER" \
        -v hote="$HOTE_CONSOLE" -v marque="$CONSOLE_A_REMPLIR" -v ph="$PLACEHOLDER" '
function cles() {
    if (marque == 1) print "# A REMPLIR : nom .ts.net de la Pi (tailscale status --json, Self.DNSName), origine et rp_id"
    if (!o) print "origine = https://" hote
    if (!r) print "rp_id = " hote
}
{ l = $0; gsub(/\r/, "", l); sub(/^[ \t]+/, "", l); sub(/[ \t]+$/, "", l) }
l ~ /^\[/ { s = l; print; if (s == "[console]") cles(); next }
s == "[console]" {
    k = tolower(l); v = l; sub(/^[^=:]*[=:][ \t]*/, "", v)
    if (k ~ /^(origine|rp_id)[ \t]*[=:]/) {
        if (v == "") next
        if (p && v ~ /A-REMPLIR/) { print (k ~ /^origine/ ? "origine = https://" hote : "rp_id = " hote); next }
    }
    if (p && l ~ /^# A REMPLIR : nom/) next
}
{ print }
END { if (!h) { print ""; print "[console]"; cles() } }' "$CONF" > "$NOUVEAU"
    if ERREUR=$(PYTHONPATH=/opt/hydro-serveur /opt/hydro-serveur/venv/bin/python -c '
import sys
from hydro_serveur.config import charger_console
charger_console(sys.argv[1])' "$NOUVEAU" 2>&1); then
        cat "$NOUVEAU" > "$CONF"
    else
        CONSOLE_CONF_KO=1
        echo "$ERREUR" >&2
        echo "ATTENTION : la section [console] de $CONF n'a pas pu etre completee (fichier conserve tel quel)" >&2
    fi
    rm -f "$NOUVEAU"
fi

# [bateau] hote : le bateau publie son tableau de bord par `tailscale serve`, qui ne repond
# qu'a son nom .ts.net (en-tete Host) ; collecteur et console visent son adresse IP (les noms
# Tailscale ne sont pas resolus ici, --accept-dns=false) et annoncent ce nom. Cle ajoutee
# seulement si elle manque ; une valeur deja ecrite par l'equipe est gardee.
HOTE_BATEAU=$(tailscale status --json 2>/dev/null | python3 -c '
import json, sys
try:
    for p in (json.load(sys.stdin).get("Peer") or {}).values():
        if sys.argv[1] in (p.get("TailscaleIPs") or []):
            print(p["DNSName"].rstrip("."))
            break
except Exception:
    pass
' "$BATEAU_TS" 2>/dev/null || true)
if [ -n "$HOTE_BATEAU" ] && ! printf '%s' "$HOTE_BATEAU" | grep -Eq '^[A-Za-z0-9.-]+$'; then
    HOTE_BATEAU=""
fi
A_HOTE=$(awk '
{ l = $0; gsub(/\r/, "", l); sub(/^[ \t]+/, "", l); sub(/[ \t]+$/, "", l) }
l ~ /^\[/ { s = l; next }
s == "[bateau]" && tolower(l) ~ /^hote[ \t]*[=:][ \t]*[^ \t]/ { n = 1 }
END { print n + 0 }' "$CONF")
if [ -n "$HOTE_BATEAU" ] && [ "$A_HOTE" -eq 0 ]; then
    NOUVEAU=$(mktemp /etc/hydro-serveur/serveur.conf.XXXXXX)
    awk -v hote="$HOTE_BATEAU" '
{ l = $0; gsub(/\r/, "", l); sub(/^[ \t]+/, "", l); sub(/[ \t]+$/, "", l) }
l ~ /^\[/ { s = l }
s == "[bateau]" && tolower(l) ~ /^hote[ \t]*[=:]/ { next }
{ print }
s == "[bateau]" && tolower(l) ~ /^flux[ \t]*[=:]/ { print "hote = " hote }' "$CONF" > "$NOUVEAU"
    if ERREUR=$(PYTHONPATH=/opt/hydro-serveur /opt/hydro-serveur/venv/bin/python -c '
import sys
from hydro_serveur.config import charger
assert charger(sys.argv[1]).hote_bateau == sys.argv[2], "hote absent apres edition"' \
            "$NOUVEAU" "$HOTE_BATEAU" 2>&1); then
        cat "$NOUVEAU" > "$CONF"
        systemctl restart hydro-collecteur
    else
        echo "$ERREUR" >&2
        echo "ATTENTION : [bateau] hote = $HOTE_BATEAU n'a pas pu etre ajoute a $CONF" >&2
    fi
    rm -f "$NOUVEAU"
elif [ "$A_HOTE" -eq 0 ]; then
    echo "ATTENTION : nom Tailscale du bateau ($BATEAU_TS) introuvable : ajouter a la main" >&2
    echo "  'hote = hydro-mebc.<reseau>.ts.net' sous [bateau] de $CONF, sinon le bateau repond 404" >&2
fi

if [ "$CONSOLE_CONF_KO" -eq 0 ]; then
    systemctl enable hydro-console
    systemctl restart hydro-console
fi

# Publication HTTPS sur le reseau Tailscale seulement (jamais "tailscale funnel")
SERVE_OK=0
if [ -n "$NOM_TS" ]; then
    if SERVE_SORTIE=$(timeout 30 tailscale serve --bg --https=443 http://127.0.0.1:8081 </dev/null 2>&1); then
        SERVE_OK=1
    else
        echo "$SERVE_SORTIE" >&2
    fi
fi

# Site public : meme publication, sur un autre port. "serve" refermerait un Funnel ouvert
# expres par ouverture.sh : dans ce cas on n'y touche pas
SITE_ETAT="pas encore publie : relancer sudo ./installer.sh une fois Tailscale connecte"
if [ -n "$NOM_TS" ]; then
    if tailscale serve status --json 2>/dev/null | python3 -c '
import json, sys
ouverts = (json.load(sys.stdin) or {}).get("AllowFunnel") or {}
sys.exit(not any(v and h.endswith(":8443") for h, v in ouverts.items()))' 2>/dev/null; then
        SITE_ETAT="https://$NOM_TS:8443, OUVERT a tout Internet (sudo ./ouverture.sh fin-essai pour fermer)"
    elif SERVE_SORTIE=$(timeout 30 tailscale serve --bg --https=8443 http://127.0.0.1:8082 </dev/null 2>&1); then
        SITE_ETAT="https://$NOM_TS:8443 depuis un appareil du reseau Tailscale"
    else
        echo "$SERVE_SORTIE" >&2
    fi
fi

if [ -d /opt/hydro-grafana ]; then
    "$ICI/grafana.sh" || echo "ATTENTION : Grafana n'a pas pu etre mis a jour (le reste du serveur l'est)" >&2
fi

[ -f /var/run/reboot-required ] && REDEMARRAGE=1

echo
echo "Termine."
echo "  SSH reseau local : ssh $UTILISATEUR@$NOM"
echo "  SSH Tailscale    : ssh $UTILISATEUR@$(tailscale ip -4 2>/dev/null || echo '<adresse Tailscale>')"
echo "  Collecteur       : systemctl status hydro-collecteur"
echo "  Commande         : PYTHONPATH=/opt/hydro-serveur /opt/hydro-serveur/venv/bin/python -m hydro_serveur.commande --config /etc/hydro-serveur/serveur.conf '{\"cmd\":\"etat\"}'"
echo "  Console          : systemctl status hydro-console"
echo "  Site public      : systemctl status hydro-site"
echo "                     $SITE_ETAT"
echo "                     (ouvrir sur Internet : ouverture.sh)"
[ -d /opt/hydro-grafana ] || echo "  Grafana          : pas installe (facultatif) : sudo ./grafana.sh"
echo "  $UTILISATEUR doit se reconnecter pour prendre ses nouveaux groupes (hydro-complet, hydro-commandes, hydro-import)"
echo
if [ "$CONSOLE_CONF_KO" -eq 1 ]; then
    echo "A FAIRE : corriger la section [console] de $CONF (origine = https://<nom>.ts.net, rp_id = <nom>.ts.net),"
    echo "  puis sudo systemctl enable --now hydro-console"
fi
if [ "$CONSOLE_A_REMPLIR" -eq 1 ]; then
    echo "A FAIRE : Tailscale n'est pas encore connecte, $CONF contient un nom a remplir."
    echo "  Ouvrir le lien de connexion Tailscale, puis relancer sudo ./installer.sh (le nom est alors"
    echo "  rempli tout seul), ou editer origine et rp_id dans la section [console] puis"
    echo "  sudo systemctl restart hydro-console"
fi
if [ "$SERVE_OK" -eq 1 ]; then
    echo "  Console (equipe) : https://$NOM_TS depuis un appareil du reseau Tailscale"
else
    echo "A FAIRE : la console n'est pas encore publiee sur le reseau Tailscale. Si le message ci-dessus"
    echo "  parle de certificats HTTPS : les activer dans la console d'administration Tailscale"
    echo "  (login.tailscale.com/admin/dns, section HTTPS Certificates), puis lancer :"
    echo "    sudo tailscale serve --bg --https=443 http://127.0.0.1:8081"
    echo "  Ne jamais utiliser tailscale funnel pour la console."
fi
echo
echo "Premiere passkey : creer l'invitation du premier membre (code a usage unique) :"
echo "  sudo -u hydro-console env PYTHONPATH=/opt/hydro-serveur /opt/hydro-serveur/venv/bin/python -m hydro_serveur.console.invitation --config $CONF --nom <prenom>"
echo
for nom in fond relief; do
    if [ ! -f "$D/carte/$nom.pmtiles" ]; then
        echo "A FAIRE : $D/carte/$nom.pmtiles absent (carte unie sans fond, 3D plate sans"
        echo "  relief). Le fabriquer ou le copier : INSTALLATION.md"
    fi
done
if [ "$REDEMARRAGE" -eq 1 ]; then
    echo "Redemarrage necessaire pour finir : sudo reboot"
fi
