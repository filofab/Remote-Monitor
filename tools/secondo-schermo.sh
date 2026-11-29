#!/usr/bin/env bash
# Mostra a schermo intero il monitor virtuale che Apollo crea sul PC Windows.
# Uso:   ./secondo-schermo.sh <pc>       (nome o IP del PC; col cavo diretto: 10.10.10.1)
# Opz.:  FPS=60 BITRATE=80000 ./secondo-schermo.sh
# Durante lo streaming: Ctrl+Alt+Shift+S statistiche, Ctrl+Alt+Shift+Q chiude.
#
# HEVC 8 bit perche' e' l'unico codec che il Pi 5 decodifica in hardware
# (niente H.264 hw, niente HDR/10 bit, niente 4:4:4).
set -euo pipefail

HOST=${1:?Indica nome o IP del PC}
FPS=${FPS:-120}
BITRATE=${BITRATE:-50000}   # Kbps

exec flatpak run com.moonlight_stream.Moonlight stream "$HOST" "Virtual Display" \
    --resolution 1920x1080 --fps "$FPS" --bitrate "$BITRATE" \
    --display-mode fullscreen \
    --video-codec HEVC --video-decoder hardware --no-hdr --no-yuv444 \
    --audio-on-host --no-game-optimization --quit-after \
    --vsync --no-frame-pacing --keep-awake \
    --capture-system-keys never
