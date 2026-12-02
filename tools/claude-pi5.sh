#!/bin/bash
# Avvia Claude Remote Control per la sessione "PI5" (lanciato da claude-pi5.service dentro tmux).
#
# - Il Pi 5 non ha la batteria dell'orologio: all'avvio l'ora e' vecchia finche' NTP non la
#   corregge, e intanto remote-control fallisce con "certificate is not yet valid". Si aspetta
#   la sincronizzazione (al massimo 10 minuti).
# - Ogni avvio di remote-control crea una nuova sessione "PI5": prima si prova a riprendere
#   l'ultima (--continue, funziona se registrata nelle ultime ~4 ore) e solo se fallisce subito
#   se ne crea una nuova.
CLAUDE="$HOME/.local/bin/claude"
cd "$HOME/pi5-kiosk" || exit 1

for _ in $(seq 120); do
    [ "$(timedatectl show -p NTPSynchronized --value 2>/dev/null)" = yes ] && break
    sleep 5
done

while true; do
    start=$(date +%s)
    "$CLAUDE" remote-control --name PI5 --continue
    if [ $(( $(date +%s) - start )) -lt 20 ]; then
        # niente da riprendere (o errore immediato): sessione nuova
        "$CLAUDE" remote-control --name PI5 --spawn=same-dir
    fi
    sleep 15
done
