#!/bin/bash
# Server di Claude Remote Control per il Pi "PI5" (lanciato da claude-pi5.service dentro tmux).
#
# - Il server fa comparire il Pi nell'app Claude e su claude.ai/code: le sessioni si aprono da li'
#   quando servono, nella cartella del progetto (--spawn=same-dir). Con --no-create-session-in-dir
#   all'avvio non ne crea nessuna: prima ogni riavvio del Pi apriva una sessione "PI5" nuova e la
#   teneva in memoria (circa 300 MB) anche se nessuno la usava.
# - Il Pi 5 non ha la batteria dell'orologio: all'avvio l'ora e' vecchia finche' NTP non la
#   corregge, e intanto remote-control fallisce con "certificate is not yet valid". Si aspetta
#   la sincronizzazione (al massimo 10 minuti).
# - Se il server esce subito (per esempio dopo un aggiornamento di Claude Code che non conosce
#   piu' un'opzione), riparte con il comando di prima, cosi' il Pi resta raggiungibile dall'app.
#   Le uscite finiscono nel journal: journalctl --user -t claude-pi5
CLAUDE="$HOME/.local/bin/claude"
cd "$HOME/pi5-kiosk" || exit 1

for _ in $(seq 120); do
    [ "$(timedatectl show -p NTPSynchronized --value 2>/dev/null)" = yes ] && break
    sleep 5
done

while true; do
    start=$(date +%s)
    "$CLAUDE" remote-control --name PI5 --spawn=same-dir --no-create-session-in-dir
    code=$?
    if [ $(( $(date +%s) - start )) -lt 20 ]; then
        logger -t claude-pi5 "remote-control uscito subito (codice $code): riparto con il comando di prima"
        "$CLAUDE" remote-control --name PI5 --spawn=same-dir
        code=$?
    fi
    logger -t claude-pi5 "remote-control terminato (codice $code): riparto tra 15 s"
    sleep 15
done
