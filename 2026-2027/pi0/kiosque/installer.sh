#!/bin/bash
# Installe tout ce qu'il faut sur la Pi (Raspberry Pi OS Lite) :
#   - UART materiel pour l'ESP32 (sans console serie, Bluetooth coupe)
#   - module 4G/GPS SIM7600 en USB laisse a tableau_bord (pas a ModemManager)
#   - compile tableau_bord et le lance au demarrage (service systemd)
#   - laisse tableau_bord choisir la priorite Wi-Fi / 4G (regle polkit)
#   - Wi-Fi sans mise en veille ni saut d'une borne a l'autre
#   - affiche la page en plein ecran sur le HDMI des la mise sous tension
#     (connexion automatique sur tty1 + cage + Chromium)
#
# Usage, depuis le depot :
#   cd ~/Hydrovinci_MEBC_SE_26-27/2026-2027/pi0
#   sudo ./kiosque/installer.sh
# Peut etre relance sans risque (met a jour l'installation).
set -euo pipefail

if [ "$(id -u)" -ne 0 ] || [ -z "${SUDO_USER:-}" ] || [ "$SUDO_USER" = root ]; then
    echo "A lancer avec sudo depuis ton utilisateur : sudo ./kiosque/installer.sh" >&2
    exit 1
fi

UTILISATEUR="$SUDO_USER"
MAISON=$(getent passwd "$UTILISATEUR" | cut -d: -f6)
PI0=$(cd "$(dirname "$0")/.." && pwd)
KIOSQUE="$PI0/kiosque"

echo "== UART pour l'ESP32"
raspi-config nonint do_serial_cons 1   # pas de console Linux sur le port serie
raspi-config nonint do_serial_hw 0     # port serie materiel active
CONFIG=/boot/firmware/config.txt
[ -f "$CONFIG" ] || CONFIG=/boot/config.txt
if ! grep -q "^dtoverlay=disable-bt" "$CONFIG"; then
    # Le Bluetooth rend l'UART PL011 (ttyAMA0) aux broches 8 / 10
    printf '\n[all]\ndtoverlay=disable-bt\n' >> "$CONFIG"
fi
systemctl disable hciuart.service 2>/dev/null || true

echo "== Paquets"
apt-get update
if apt-cache show chromium >/dev/null 2>&1; then CHROMIUM=chromium; else CHROMIUM=chromium-browser; fi
apt-get install -y --no-install-recommends build-essential cage "$CHROMIUM" fonts-dejavu-core

echo "== Reglages imposes a Chromium (kiosque)"
# Politique d'entreprise : prioritaire sur tout le reste, aucun bandeau ne
# peut reapparaitre (traduction, mots de passe, plantage precedent...)
mkdir -p /etc/chromium/policies/managed
cat > /etc/chromium/policies/managed/kiosque-hydrovinci.json <<'EOF'
{
  "TranslateEnabled": false,
  "PasswordManagerEnabled": false,
  "AutofillAddressEnabled": false,
  "AutofillCreditCardEnabled": false,
  "BrowserSignin": 0,
  "MetricsReportingEnabled": false,
  "SpellcheckEnabled": false
}
EOF

echo "== Module 4G/GPS SIM7600 (USB)"
# ModemManager (s'il est installe) ne doit pas prendre les ports du module :
# c'est tableau_bord qui lui parle. 1e0e = SimTech.
cat > /etc/udev/rules.d/77-hydrovinci-sim7600.rules <<'EOF'
ATTRS{idVendor}=="1e0e", ENV{ID_MM_DEVICE_IGNORE}="1"
EOF
udevadm control --reload-rules || true

echo "== Priorite Wi-Fi / 4G choisie depuis le tableau de bord"
# tableau_bord passe la 4G devant ou derriere le Wi-Fi (nmcli device modify
# usb0 ipv4.route-metric ...) : NetworkManager le permet a son utilisateur
# sans mot de passe, et rien d'autre (pas de modification des profils).
mkdir -p /etc/polkit-1/rules.d
cat > /etc/polkit-1/rules.d/50-hydrovinci-reseau.rules <<EOF
// tableau_bord ($UTILISATEUR) : priorite Wi-Fi / 4G (voir pi0/src/reseau.h)
polkit.addRule(function(action, subject) {
    if (action.id == "org.freedesktop.NetworkManager.network-control" &&
        subject.user == "$UTILISATEUR") {
        return polkit.Result.YES;
    }
});
EOF
chmod 644 /etc/polkit-1/rules.d/50-hydrovinci-reseau.rules

echo "== Wi-Fi stable"
# La puce Wi-Fi saute d'elle-meme d'une borne a l'autre, et sa mise en veille
# ajoute des pertes : la liaison avec le serveur sol tombait sans arret.
mkdir -p /etc/NetworkManager/conf.d
printf '[connection]\nwifi.powersave=2\n' > /etc/NetworkManager/conf.d/50-hydrovinci-wifi.conf
echo 'options brcmfmac roamoff=1' > /etc/modprobe.d/hydrovinci-wifi.conf   # au prochain demarrage

echo "== Demarrage plus rapide"
# cloud-init n'a servi qu'au premier demarrage (reglages de Raspberry Pi
# Imager) mais tourne a chaque demarrage (~5 s) ; personne n'a besoin
# d'attendre que le reseau soit en ligne (NetworkManager-wait-online).
if [ -d /etc/cloud ]; then touch /etc/cloud/cloud-init.disabled; fi
systemctl disable NetworkManager-wait-online.service 2>/dev/null || true

echo "== Compilation"
sudo -u "$UTILISATEUR" make -C "$PI0" tableau_bord test_protocole test_pi
sudo -u "$UTILISATEUR" "$PI0/test_protocole" >/dev/null
sudo -u "$UTILISATEUR" "$PI0/test_pi" >/dev/null

echo "== Service tableau-bord"
sed -e "s|@UTILISATEUR@|$UTILISATEUR|g" -e "s|@PI0@|$PI0|g" \
    "$KIOSQUE/tableau-bord.service" > /etc/systemd/system/tableau-bord.service
for groupe in dialout video render input; do
    if getent group "$groupe" >/dev/null; then usermod -a -G "$groupe" "$UTILISATEUR"; fi
done
systemctl daemon-reload
systemctl enable tableau-bord.service
systemctl restart tableau-bord.service

echo "== Affichage au demarrage (connexion auto sur tty1)"
chmod +x "$KIOSQUE/lancer_kiosque.sh"
raspi-config nonint do_boot_behaviour B2
PROFILE="$MAISON/.bash_profile"
touch "$PROFILE"
chown "$UTILISATEUR": "$PROFILE"
# On remplace le bloc s'il existe deja
sed -i '/# >>> kiosque hydrovinci >>>/,/# <<< kiosque hydrovinci <<</d' "$PROFILE"
cat >> "$PROFILE" <<EOF
# >>> kiosque hydrovinci >>>
# bash ignore ~/.profile des que ~/.bash_profile existe : on le recharge
if [ -f "\$HOME/.profile" ]; then . "\$HOME/.profile"; fi
# Sur l'ecran HDMI (tty1) uniquement, pas en SSH. exec : le script remplace
# le shell, aucun terminal ne reste ouvert sur l'ecran.
if [ -z "\${WAYLAND_DISPLAY:-}" ] && [ "\$(tty)" = /dev/tty1 ]; then
    exec "$KIOSQUE/lancer_kiosque.sh"
fi
# <<< kiosque hydrovinci <<<
EOF

if ! grep -q "^dtoverlay=vc4-kms-v3d" "$CONFIG"; then
    echo "ATTENTION : dtoverlay=vc4-kms-v3d absent de $CONFIG (pilote graphique)"
fi

echo
echo "Termine. Redemarrer pour lancer l'affichage : sudo reboot"
echo "Etat du serveur : systemctl status tableau-bord   |   journal : journalctl -u tableau-bord -f"
