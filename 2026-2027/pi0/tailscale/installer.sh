#!/bin/bash
# Acces a distance a la Pi par Internet (Wi-Fi a quai, 4G du SIM7600 en mer) :
#   - module SIM7600 en mode "carte reseau USB" (RNDIS -> interface usb0)
#   - 4G utilisee seulement quand le Wi-Fi n'est pas la
#   - Tailscale : la station au sol ouvre http://hydro-mebc/ (tableau de bord
#     + messages au pilote) et se connecte en SSH, sans partage de connexion
#
# Usage, depuis le depot :
#   cd ~/Hydrovinci_MEBC_SE_26-27/2026-2027/pi0
#   sudo ./tailscale/installer.sh
# Peut etre relance sans risque. A la premiere fois, ouvrir le lien de
# connexion affiche avec le compte Tailscale de l'equipe.
set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
    echo "A lancer avec sudo : sudo ./tailscale/installer.sh" >&2
    exit 1
fi

NOM=hydro-mebc
UTILISATEUR=${SUDO_USER:-hydro}
METRIQUE_4G=700        # IPv4 ; Wi-Fi : 600 -> le Wi-Fi passe avant la 4G quand il est la
METRIQUE_4G_IPV6=2000  # IPv6 ; Wi-Fi : 1024 (route posee par le noyau) -> idem en IPv6

echo "== Module SIM7600 en mode carte reseau USB (RNDIS)"
if lsusb | grep -qi "1e0e:9001"; then
    # Mode USB par defaut : AT sur if02 (pris par tableau_bord), if03 libre
    PORT=$(ls /dev/serial/by-id/*SimTech*-if03-port0 2>/dev/null | head -1 || true)
    if [ -z "$PORT" ]; then
        echo "Port AT if03 du SIM7600 introuvable : module branche ?" >&2
        exit 1
    fi
    python3 - "$PORT" <<'EOF'
import os, sys, termios, time
fd = os.open(sys.argv[1], os.O_RDWR | os.O_NOCTTY)
a = termios.tcgetattr(fd)
a[0] = a[1] = a[3] = 0
a[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
a[4] = a[5] = termios.B115200
a[6][termios.VMIN] = 0
a[6][termios.VTIME] = 2
termios.tcsetattr(fd, termios.TCSANOW, a)
os.write(fd, b"AT+CUSBPIDSWITCH=9011,1,1\r")
fin, r = time.time() + 6, b""
while time.time() < fin and b"OK" not in r and b"ERROR" not in r:
    r += os.read(fd, 256)
print(r.decode(errors="replace").strip())
sys.exit(0 if b"OK" in r else 1)
EOF
    echo "Le module redemarre (30 s environ)..."
    for _ in $(seq 1 30); do
        ip link show usb0 >/dev/null 2>&1 && break
        sleep 2
    done
elif lsusb | grep -qi "1e0e:9011"; then
    echo "deja en mode RNDIS"
else
    echo "SIM7600 absent de l'USB : la 4G sera configuree, active des qu'il sera branche"
fi

echo "== Connexion 4G (usb0), en secours du Wi-Fi"
nmcli connection delete sim7600-4g >/dev/null 2>&1 || true
nmcli connection add type ethernet ifname usb0 con-name sim7600-4g \
    connection.autoconnect yes connection.autoconnect-priority 10 \
    connection.metered yes \
    ipv4.method auto ipv4.route-metric "$METRIQUE_4G" \
    ipv6.method auto ipv6.route-metric "$METRIQUE_4G_IPV6" >/dev/null
nmcli connection up sim7600-4g >/dev/null 2>&1 || echo "(usb0 pas encore la : la connexion se fera toute seule)"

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
apt-get install -y tailscale

echo "== Reglages pour economiser les donnees"
# Pas d'envoi des journaux internes de Tailscale vers ses serveurs
if grep -q '^FLAGS=' /etc/default/tailscaled 2>/dev/null; then
    sed -i 's/^FLAGS=.*/FLAGS="--no-logs-no-support"/' /etc/default/tailscaled
else
    echo 'FLAGS="--no-logs-no-support"' >> /etc/default/tailscaled
fi
systemctl enable tailscaled
systemctl restart tailscaled

echo "== Connexion au reseau Tailscale de l'equipe"
# --accept-dns=false : la Pi garde ses DNS (rien a changer a la 4G)
tailscale up --hostname="$NOM" --accept-dns=false

echo "== Tableau de bord visible par la station au sol"
# Le tableau de bord reste sur 127.0.0.1 ; Tailscale le relaie sur le port 80,
# seulement pour les appareils du reseau Tailscale (chiffre par WireGuard)
tailscale serve --bg --http=80 http://127.0.0.1:8080

echo
echo "Termine. Depuis la station au sol (Tailscale installe, meme compte) :"
echo "  tableau de bord + messages : http://$NOM/"
echo "  SSH                        : ssh $UTILISATEUR@$NOM"
echo "Adresse Tailscale de la Pi : $(tailscale ip -4 2>/dev/null || echo '?')"
