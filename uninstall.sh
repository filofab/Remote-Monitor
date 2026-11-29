#!/usr/bin/env bash
# Rimette GNOME all'avvio al posto del kiosk PI5 (i file restano, si reinstalla con install.sh).
set -euo pipefail

[ "$(id -u)" = 0 ] || { echo "Lancialo con sudo: sudo $0"; exit 1; }
systemctl disable pi5-kiosk.service
systemctl enable gdm.service
echo "Fatto. Al prossimo riavvio parte GNOME."
echo "Per passare subito a GNOME senza riavviare: sudo systemctl start pi5-desktop.service"
