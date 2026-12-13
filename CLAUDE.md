# PI5: Raspberry Pi 5 come secondo schermo di un PC Windows

Questa cartella è il progetto della sessione Claude "PI5" (Remote Control), che serve a fare
manutenzione a distanza. L'utente scrive in italiano: rispondi in italiano.

## Cosa fa il Pi
Al boot parte un kiosk senza GNOME: `cage` (compositor Wayland a finestra unica) avvia
`app/main.py`, che:
1. aspetta fino a 30 s una rete con internet; se non c'è, accende l'hotspot **PI5-Setup**
   (WPA2, password in `~/.config/pi5-kiosk/config.json`, IP 10.42.0.1);
2. mostra una schermata con stato, PIN della pagina e QR (Wi-Fi dell'hotspot + URL pagina);
3. appena il PC scelto risponde, avvia Moonlight a tutto schermo sull'app **"Virtual Display"**
   di Apollo e riprova da solo se la connessione cade o se il PC si riaccende;
4. se l'utente chiude lo stream (Ctrl+Alt+Shift+Q) non riparte finché non preme Riconnetti
   (sullo schermo o nella pagina), o finché il PC non sparisce e torna.

Pagina di configurazione: `http://pi5.local:8080/` (dall'hotspot: `http://10.42.0.1:8080/`),
protetta dal PIN a 6 cifre mostrato sullo schermo (nuovo a ogni avvio). Gestisce: PC e abbinamento,
risoluzione/fps/bitrate/V-Sync/frame pacing, audio (auto/pc/pi), Bluetooth, Wi-Fi, passaggio a GNOME,
riavvio.

## File
- `app/main.py`: avvio, alias mDNS pi5.local (Avahi, flag NO_REVERSE), thread controller e web
- `app/controller.py`: rete, hotspot, ricerca PC (mDNS `<nome>.local` + indirizzi salvati in
  Moonlight), stream, abbinamento PC (`moonlight pair <ip> --pin NNNN`)
- `app/web.py`: API HTTP; `app/bt.py`: BlueZ via D-Bus con agente KeyboardDisplay;
  `app/network.py`: nmcli; `app/screen.py`: schermata GTK4 con QR; `app/config.py`
- `web/index.html`: pagina (niente innerHTML con dati esterni: solo textContent)
- `system/`: unit systemd, regola polkit, conf NetworkManager; `install.sh` / `uninstall.sh`
- Config: `~/.config/pi5-kiosk/config.json`. Moonlight: Flatpak `com.moonlight_stream.Moonlight`
  (dati in `~/.var/app/com.moonlight_stream.Moonlight/`)

## Comandi utili
- Log del kiosk: `journalctl -b _COMM=python3 -f`. `journalctl -u pi5-kiosk` mostra solo le righe
  di systemd: con `PAMName=login` pam_systemd sposta il processo nella session scope. All'avvio il
  log contiene "avvio; PIN della pagina: NNNNNN".
- Riavvia il kiosk: `systemctl restart pi5-kiosk` (permesso senza password dalla regola polkit)
- Passa a GNOME per manutenzione: `systemctl start pi5-desktop.service`
  (dalla GNOME si torna al kiosk con `systemctl start pi5-kiosk.service`)
- GNOME di nuovo all'avvio: `sudo ~/pi5-kiosk/uninstall.sh`; kiosk all'avvio: `sudo ~/pi5-kiosk/install.sh`
- Prova dentro GNOME senza stream: `python3 app/main.py --windowed --no-stream`
- Questa sessione: servizio utente `claude-pi5.service` (tmux, sessione `pi5`: `tmux attach -t pi5`)
  che lancia `tools/claude-pi5.sh`: aspetta l'ora sincronizzata (il Pi non ha la batteria
  dell'orologio, all'avvio l'ora è vecchia e remote-control fallisce con "certificate is not yet
  valid"), poi prova `--continue` e solo se fallisce subito crea una sessione nuova (ogni avvio di
  remote-control crea una sessione "PI5"). La sessione nuova passa `--spawn=same-dir`: senza,
  al primo avvio resta ferma sulla domanda "Spawn mode [1/2]" e la sessione risulta offline.
- Output completo dell'ultimo Moonlight: `~/.cache/pi5-kiosk/moonlight.log` (e `.1` per il precedente).

## Scelte tecniche e motivi
- **HEVC 8 bit obbligatorio**: il Pi 5 decodifica in hardware solo HEVC (`hevc_v4l2request`,
  `rpi-hevc-dec`, formato Nc12). Niente H.264 hw, niente HDR/10 bit, niente YUV 4:4:4.
  Rendering EGL/GLES con backend DRM, senza copie: Moonlight usa circa il 13% di un core a 1080p120.
- Monitor del Pi: 1920x1080, fino a 144 Hz. Il kiosk imposta con `wlr-randr` la frequenza più
  vicina agli fps scelti (120 → 119.982 Hz). Per questo Moonlight scrive "Disabling V-sync because
  refresh rate limit exceeded": non è un errore.
- `--absolute-mouse` per mouse Bluetooth collegati al Pi; `--quit-after` così chiudendo lo stream
  Apollo rimuove il monitor virtuale.
- **cage 0.2.1**: la schermata GTK non deve chiamare `fullscreen()` (crash: assert in
  `wlr_xdg_surface_schedule_configure`); Moonlight va avviato con `--display-mode borderless`,
  perché con `fullscreen` dentro cage EGL fallisce e ripiega sulla decodifica software.
- **Il PC deve offrire HEVC**: se l'encoder HEVC della GPU non è disponibile, Apollo
  dichiara solo H.264 (`ServerCodecModeSupport` senza il bit 0x100 in
  `http://<pc>:47989/serverinfo`). Moonlight negozia H.264, scrive "Unable to find working decoder
  for format: 1" e mostra "La selezione del codec e della decodifica hardware non sono compatibili".
  Il kiosk lo controlla prima di avviare Moonlight e mostra "non offre HEVC" (modalità `no_hevc`):
  sul PC si riavvia `ApolloService`.
- Moonlight parte in un proprio gruppo di processi e il kiosk termina l'intero gruppo: il SIGTERM
  al solo `flatpak run` lasciava vivi `bwrap` e `moonlight`, e lo stream successivo trovava decoder
  e schermo occupati (due stream verso il PC).
- Moonlight scrive "Quit event received" sia quando l'utente chiude sia quando il kiosk lo
  termina (SIGTERM): il controller distingue con `killed_by_us`.
- **Capability ambient**: pam_systemd dà alla sessione del kiosk CAP_WAKE_ALARM nell'insieme ambient,
  che passa a tutti i figli. `bwrap` (sandbox di Flatpak, non setuid) allora si rifiuta di partire
  ("Unexpected capabilities but not setuid") e Moonlight esce con codice 1 dopo circa 3 s, prima di
  contattare il PC: schermo nero. `app/main.py` chiama `prctl(PR_CAP_AMBIENT_CLEAR_ALL)` all'avvio,
  prima di creare i thread. Quando Moonlight esce con errore, il controller scrive nel log le sue
  ultime righe (`moonlight> ...`).
- Wi-Fi: risparmio energetico disattivato (`/etc/NetworkManager/conf.d/99-pi5-wifi.conf`).
- Audio "auto": sul Pi se l'uscita predefinita di PipeWire è Bluetooth (`wpctl inspect`),
  altrimenti resta sul PC; cambiando uscita lo stream riparte.

## Lato PC (Windows)
- **Apollo 0.4.6** (fork di Sunshine) con driver SudoVDA: crea un monitor virtuale "PI5"
  alla risoluzione/fps chiesti dal Pi, esteso accanto allo schermo del PC (che resta primario).
  Device configuration = "Activate the display automatically" (ensure_active).
- **Abbinamento**: il PIN va nella scheda **"PIN Pairing"** di Apollo, NON in "OTP Pairing"
  (errore già successo).
- Prima connessione su un PC nuovo: Windows può mettere il monitor in duplicazione e Apollo non
  trovare il nome del display in tempo → Win+P "Estendi", poi riavviare il servizio Apollo una volta.
- **Il Pi mostra una copia dello schermo del PC anche dopo Win+P "Estendi"** (13/12/2026): Apollo
  aveva scelto lo schermo da catturare a inizio sessione e Moonlight la riprende (`<resume>1</resume>`
  nel log). Si risolve riavviando `ApolloService`, poi Riconnetti sul Pi.
- Installazione e verifica del PC: `windows/` in questo repo (`installa-apollo-nuovo-pc.ps1`,
  con `-SoloVerifica` per la sola diagnosi). Scelta della GPU: `imposta-gpu-apollo.ps1`. Rete per il
  cavo diretto: `configura-rete-diretta.ps1`.
- **Dopo una sospensione del PC Apollo può restare senza HEVC** (successo il 02/12/2026): Apollo
  riavvia sunshine.exe al cambio di sessione e prova gli encoder a schermo spento. Quick Sync
  fallisce e Apollo ripiega su libx264 (solo H.264), senza riprovare l'hardware da solo. Il kiosk
  mostra "non offre HEVC"; si risolve riavviando `ApolloService`.
- Per riavviare Apollo si riavvia il servizio `ApolloService`: il pulsante Restart della web UI
  in una prova non ha avuto effetto.
- Su un portatile Intel + NVIDIA la GPU NVIDIA non ha funzionato (monitor virtuale mai creato sulla
  scheda, "Failed to locate an output device", anche con Headless e riavvio). Si resta su Intel
  Quick Sync (`hevc_qsv`, circa 9 ms di elaborazione sul PC).
- Se lo stream non parte, prima di sospettare il PC: nel log di Apollo
  (`C:\Program Files\Apollo\config\sunshine.log`) una richiesta del Pi compare come
  "Display mode for client [...] requested to". Se manca, Moonlight si è fermato prima, sul Pi.

## Rete
- Il PC si trova via mDNS come `<nome-pc>.local`, quindi l'IP DHCP può cambiare.
- `tools/rete-diretta.sh` crea il profilo `pc-diretto` su eth0 (10.10.10.2/24, senza gateway)
  per un cavo diretto col PC (10.10.10.1); `tools/secondo-schermo.sh` avvia lo stream da GNOME.

Dati specifici di questa installazione (rete, nome del PC, problemi noti): `CLAUDE.local.md`,
fuori dal repo.

## Sicurezza (da rispettare in ogni modifica)
- La pagina web non deve mai eseguire comandi arbitrari: solo azioni fisse con argomenti
  validati, processi senza shell. Non deve leggere o mostrare file di Claude o credenziali.
- Accesso solo con il PIN a schermo; POST richiedono l'intestazione `X-PI5: 1` e il cookie
  SameSite=Strict; blocco di 60 s dopo 5 PIN sbagliati.
- La regola polkit permette all'utente solo di avviare `pi5-kiosk.service` e `pi5-desktop.service`.
