#!/usr/bin/env bash
# Collegamento diretto Raspberry <-> PC Windows con cavo ethernet.
# Raspberry: 10.10.10.2   PC Windows: 10.10.10.1   (rete /24, nessun gateway)
# Il profilo non diventa mai la rotta di default: internet resta sul Wi-Fi.
set -euo pipefail

CON=pc-diretto
IFACE=eth0

if nmcli -t -f NAME con show | grep -qx "$CON"; then
    echo "Il profilo '$CON' esiste gia', lo aggiorno."
else
    nmcli con add type ethernet ifname "$IFACE" con-name "$CON"
fi

nmcli con modify "$CON" \
    ipv4.method manual ipv4.addresses 10.10.10.2/24 ipv4.never-default yes \
    ipv6.method link-local \
    connection.autoconnect yes connection.autoconnect-priority 100 \
    ethernet.wake-on-lan ignore

# Attiva subito se il cavo e' gia' collegato
nmcli con up "$CON" 2>/dev/null || echo "Cavo non collegato: il profilo si attivera' da solo quando lo colleghi."

echo
nmcli -f GENERAL.STATE,IP4.ADDRESS dev show "$IFACE" || true
echo
echo "Per tornare alla configurazione precedente:  nmcli con delete $CON"
