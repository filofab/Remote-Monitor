#!/usr/bin/env bash
# Installa il kiosk PI5: al prossimo avvio il Pi parte direttamente come secondo schermo.
# Uso: sudo ./install.sh          Per tornare a GNOME all'avvio: sudo ./uninstall.sh
set -euo pipefail

[ "$(id -u)" = 0 ] || { echo "Lancialo con sudo: sudo $0"; exit 1; }
USER_NAME=${SUDO_USER:?Lancialo con sudo dal tuo utente, non da root}
HOME_DIR=$(getent passwd "$USER_NAME" | cut -d: -f6)
USER_UID=$(id -u "$USER_NAME")
DIR="$(cd "$(dirname "$0")" && pwd)"

echo "== Pacchetti"
apt-get install -y cage wlr-randr python3-qrcode tmux flatpak

echo "== Moonlight (Flatpak, con decoder HEVC hardware per il Pi 5)"
sudo -u "$USER_NAME" flatpak remote-add --user --if-not-exists flathub \
    https://dl.flathub.org/repo/flathub.flatpakrepo
sudo -u "$USER_NAME" flatpak install --user -y --noninteractive flathub com.moonlight_stream.Moonlight

echo "== Servizi di sistema"
sed "s|@USER@|$USER_NAME|g; s|@UID@|$USER_UID|g; s|@DIR@|$DIR|g" \
    "$DIR/system/pi5-kiosk.service" > /etc/systemd/system/pi5-kiosk.service
install -m 644 "$DIR/system/pi5-desktop.service" /etc/systemd/system/pi5-desktop.service
sed "s|@USER@|$USER_NAME|g" "$DIR/system/50-pi5-kiosk.rules" > /etc/polkit-1/rules.d/50-pi5-kiosk.rules
install -m 644 "$DIR/system/99-pi5-wifi.conf" /etc/NetworkManager/conf.d/99-pi5-wifi.conf
systemctl daemon-reload
systemctl reload NetworkManager

echo "== Sessione utente sempre attiva (serve alla sessione Claude PI5)"
loginctl enable-linger "$USER_NAME"

echo "== Avvio: kiosk al posto di GNOME"
systemctl disable gdm.service
systemctl enable pi5-kiosk.service

echo
echo "Fatto. Al prossimo riavvio parte il kiosk."
echo "Per tornare a GNOME all'avvio:  sudo $DIR/uninstall.sh"
