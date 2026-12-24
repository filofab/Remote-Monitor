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
4. il PC si cerca per nome (mDNS), agli indirizzi dell'ultima ricerca e a quelli salvati da
   Moonlight, controllando che l'UUID sia il suo; se non risponde, il Pi lo cerca nella rete
   (`app/discovery.py`): provando tutti gli indirizzi solo sulle reti dove ha già usato un PC, solo
   mDNS sulle reti nuove. Per ogni rete Wi-Fi ricorda il PC usato (`network_hosts` in config.json):
   su una rete senza PC ricordato, se quello scelto non c'è, passa a un altro PC già abbinato
   presente; su una rete che ha già il suo PC lo aspetta (un altro si sceglie dalla pagina);
5. se l'utente chiude lo stream (Ctrl+Alt+Shift+Q) non riparte finché non preme Riconnetti
   (sullo schermo o nella pagina), o finché il PC non sparisce e torna.

Pagina di configurazione: `http://pi5.local:8080/` (dall'hotspot: `http://10.42.0.1:8080/`; lo
schermo mostra anche l'IP, perché molti Android non aprono `.local`), protetta dal PIN a 6 cifre
mostrato sullo schermo (nuovo a ogni avvio). Gestisce: ricerca dei PC in rete con Abbina/Usa e
abbinamento a mano, risoluzione/fps/bitrate/V-Sync/frame pacing, audio (auto/pc/pi), Bluetooth,
Wi-Fi, passaggio a GNOME, riavvio.

## File
- `app/main.py`: avvio, alias mDNS pi5.local (Avahi, flag NO_REVERSE), thread controller e web
- `app/controller.py`: rete, hotspot, scelta e ricerca del PC (`find_host`), stream, abbinamento
  PC (`moonlight pair <ip> --pin NNNN`)
- `app/discovery.py`: PC con Apollo nella rete. mDNS `_nvstream._tcp` chiesto ad Avahi via D-Bus,
  più una connessione alla porta 47989 di ogni indirizzo delle reti locali (fino a /22, circa
  1,3 s per una /24), e conferma con `/serverinfo` (nome, UUID, HEVC)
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
  valid"), poi avvia il server `claude remote-control --name PI5 --spawn=same-dir
  --no-create-session-in-dir`: il Pi compare nell'app e le sessioni si aprono da lì, nessuna
  all'avvio (prima ogni riavvio ne apriva una, circa 300 MB fissi). Se il server esce entro 20 s
  riparte con il comando senza `--no-create-session-in-dir` (journal: `journalctl --user -t
  claude-pi5`). `--spawn=same-dir` serve: senza, al primo avvio resta fermo sulla domanda
  "Spawn mode [1/2]" e il Pi risulta offline. **Non riavviare `claude-pi5.service` da una
  sessione Claude**: la sessione è un processo figlio del server e verrebbe chiusa.
- Output completo dell'ultimo Moonlight: `~/.cache/pi5-kiosk/moonlight.log` (e `.1` per il precedente).
- Alimentazione: `journalctl -b -k | grep -c Undervoltage` (avvisi di sottotensione),
  `cat /sys/class/hwmon/hwmon*/in0_lcrit_alarm` (1 = sottotensione adesso) e
  `od -An -tu4 --endian=big /proc/device-tree/chosen/power/max_current` (corrente concordata con
  l'alimentatore: 5000 mA con l'alimentatore ufficiale da 27 W; 900 vuol dire niente USB-PD).
  `vcgencmd` senza sudo non funziona (`/dev/vcio`).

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
- **Portale GTK al riavvio del kiosk**: Moonlight (Flatpak) all'avvio interroga
  `xdg-desktop-portal`, che usa `xdg-desktop-portal-gtk`, un client Wayland del cage. Quando il
  kiosk riparte il portale muore con il vecchio cage e, se viene riattivato prima che esista il
  nuovo display, resta "failed" ("cannot open display"): le prime chiamate di Moonlight aspettano
  i timeout D-Bus da 25 s (24/12/2026: video dopo 88 s invece di 20). `realign_portal()` in
  `app/main.py`, prima del controller, imposta `WAYLAND_DISPLAY` nel systemd utente e fa
  `reset-failed` + `start` del portale. All'avvio del Pi il problema non c'è. Anche GTK
  interroga il portale quando si inizializza, e una volta (25/12/2026) l'avvio del kiosk è rimasto
  fermo 24 s su quella chiamata: `main.py` imposta `GDK_DEBUG=no-portals` prima di importare Gtk,
  visto che alla schermata i portali non servono.
- Moonlight scrive "Quit event received" sia quando l'utente chiude sia quando il kiosk lo
  termina (SIGTERM): il controller distingue con `killed_by_us`.
- **Capability ambient**: pam_systemd dà alla sessione del kiosk CAP_WAKE_ALARM nell'insieme ambient,
  che passa a tutti i figli. `bwrap` (sandbox di Flatpak, non setuid) allora si rifiuta di partire
  ("Unexpected capabilities but not setuid") e Moonlight esce con codice 1 dopo circa 3 s, prima di
  contattare il PC: schermo nero. `app/main.py` chiama `prctl(PR_CAP_AMBIENT_CLEAR_ALL)` all'avvio,
  prima di creare i thread. Quando Moonlight esce con errore, il controller scrive nel log le sue
  ultime righe (`moonlight> ...`).
- **Ricerca dei PC** (`app/discovery.py`): parte da sola quando il PC da usare non risponde
  (ogni 45 s, ogni 3 minuti se manca da oltre 10 minuti) e dal pulsante della pagina; su una rete
  nuova riparte subito. In automatico prova tutti gli indirizzi (`full=True`) solo sulle reti in
  `network_hosts`; sulle altre solo mDNS, perché in un hotel o in ufficio una scansione sembrerebbe
  sospetta (osservazione di Paolo, 25/12/2026). Il pulsante della pagina fa sempre la ricerca
  completa, anche subito dopo una automatica. In Avahi `ServiceBrowserPrepare` sta
  sull'interfaccia `Server2`: si usa `ServiceBrowserNew` su `Server`, iscrivendosi ai segnali
  prima di creare il browser, e i segnali si leggono in un `GLib.MainContext` del thread (non in
  quello di GTK). La scansione TCP serve quando il multicast è bloccato (reti per ospiti, Windows
  con rete "Pubblica").
  `find_host` accetta un indirizzo solo se `/serverinfo` ha l'UUID salvato da Moonlight.
- **Collegamento Wi-Fi dalla pagina**: fino al 24/12/2026 la modalità restava "connecting_wifi"
  anche a collegamento riuscito, e il ciclo principale (che controllava la modalità) non cercava
  più il PC: kiosk fermo su "Collegamento a ...". Ora il ciclo aspetta il flag `wifi_busy`.
- Wi-Fi: risparmio energetico disattivato (`/etc/NetworkManager/conf.d/99-pi5-wifi.conf`).
- Reti con lo stesso nome su 2,4 e 5 GHz (o più access point): il router può chiedere al Pi di
  cambiare banda (802.11v, "WNM: Preferred List Available" nel journal di `wpa_supplicant`) e il
  passaggio fallire, con circa 30 s senza rete. Rimedio: `nmcli connection modify "<rete>"
  802-11-wireless.band a`.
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
- Il PC si trova via mDNS come `<nome-pc>.local` e, se non risponde, con la ricerca nella rete
  (per UUID): l'IP DHCP può cambiare e non serve un indirizzo fisso.
- `tools/rete-diretta.sh` crea il profilo `pc-diretto` su eth0 (10.10.10.2/24, senza gateway)
  per un cavo diretto col PC (10.10.10.1); `tools/secondo-schermo.sh` avvia lo stream da GNOME.

Dati specifici di questa installazione (rete, nome del PC, problemi noti): `CLAUDE.local.md`,
fuori dal repo.

## Sicurezza (da rispettare in ogni modifica)
- La pagina web non deve mai eseguire comandi arbitrari: solo azioni fisse con argomenti
  validati, processi senza shell. Non deve leggere o mostrare file di Claude o credenziali.
- Accesso solo con il PIN a schermo; POST richiedono l'intestazione `X-PI5: 1` e il cookie
  SameSite=Strict; blocco di 60 s dopo 5 PIN sbagliati.
- La ricerca dei PC prova solo la porta 47989 delle reti locali (al massimo una /22), una ricerca
  alla volta; in automatico solo sulle reti dove si è già usato un PC, altrove solo dal pulsante.
  Nomi e indirizzi arrivano dalla rete: nella pagina solo `textContent`, sullo schermo
  solo testo semplice o markup con escape. "Usa" accetta solo l'UUID di un PC già abbinato.
- La regola polkit permette all'utente solo di avviare `pi5-kiosk.service` e `pi5-desktop.service`.
