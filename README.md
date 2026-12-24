# Remote-monitor

Un Raspberry Pi 5 con un monitor collegato diventa un **secondo schermo esteso** di un PC Windows,
via rete. Windows lo vede come un monitor vero: ci trascini le finestre e lo imposti nelle
Impostazioni schermo come qualsiasi altro.

- **Sul PC**: [Apollo](https://github.com/ClassicOldSong/Apollo) (fork di Sunshine) crea un monitor
  virtuale alla risoluzione e frequenza del Pi, lo codifica in HEVC con la GPU e lo trasmette.
  Installazione e impostazioni: [`windows/README.md`](windows/README.md).
- **Sul Pi**: un kiosk senza desktop avvia [Moonlight](https://moonlight-stream.org) a tutto schermo,
  con decodifica HEVC hardware. Se qualcosa non va, mostra una schermata con QR code e una pagina di
  configurazione da usare dal telefono.

Misure su Wi-Fi 5 GHz, 1920x1080 a 120 Hz: latenza di rete 2 ms, frame persi 0,03%,
decodifica 2 ms per frame, Moonlight al 5-13% di un core.

## Come si comporta il Pi

1. All'avvio aspetta fino a 30 s una rete Wi-Fi con internet.
2. Se non la trova, accende l'hotspot **PI5-Setup**. Sullo schermo compaiono due QR: uno per entrare
   nella rete del Pi e uno per aprire la pagina di configurazione.
3. Appena il PC risponde, parte lo stream dell'app **Virtual Display** di Apollo. Se la connessione
   cade, o il PC si spegne e si riaccende, riprova da solo.
4. Se il PC ha cambiato indirizzo o rete, il Pi lo ritrova da solo: lo cerca per nome (mDNS) e,
   se non risponde, nella rete, riconoscendolo dall'identificativo di Apollo. Sulle reti dove hai
   già usato un PC prova tutti gli indirizzi; su una rete nuova (hotel, ufficio) chiede solo ai PC
   che si annunciano, perché provare ogni indirizzo lì sembrerebbe una scansione sospetta. La prova
   di tutti gli indirizzi parte quando premi *Cerca PC in rete*.
5. Il Pi ricorda quale PC usi su ogni rete Wi-Fi (casa, ufficio...). Su una rete nuova, se il PC
   scelto non c'è, passa da solo a un altro PC già abbinato. Su una rete dove ha già un PC lo
   aspetta: un PC diverso si sceglie dalla pagina.
6. Se chiudi lo stream con **Ctrl+Alt+Shift+Q**, non riparte finché non premi *Riconnetti*
   (sullo schermo, con Invio, o dalla pagina). **Ctrl+Alt+Shift+S** mostra le statistiche.

### Pagina di configurazione

`http://pi5.local:8080/`, oppure `http://10.42.0.1:8080/` dall'hotspot. Lo schermo del Pi mostra
anche l'indirizzo IP, per i telefoni che non aprono i nomi `.local` (molti Android). Si entra con
il PIN a 6 cifre mostrato sullo schermo del Pi, nuovo a ogni avvio. La pagina permette di:

- trovare i PC con Apollo nella rete (**Cerca PC in rete**) e, con un tocco, abbinarne uno nuovo
  o scegliere quello da usare, senza scrivere indirizzi. Il PIN va nella scheda **PIN Pairing** di
  Apollo, non in OTP Pairing. Resta possibile abbinare a mano con l'indirizzo IP o il nome;
- impostare risoluzione, fps (cambia anche la frequenza del monitor), bitrate, V-Sync, frame pacing;
- scegliere dove esce l'audio: sul PC, sul Pi, o *automatico* (sul Pi quando sono collegate cuffie o
  casse Bluetooth);
- abbinare tastiere, mouse e cuffie Bluetooth (tastiera e mouse comandano il PC tramite Moonlight);
- collegare il Pi a un'altra rete Wi-Fi;
- aprire il desktop GNOME per manutenzione, o riavviare il Pi.

## Requisiti

- Raspberry Pi 5 con Ubuntu 26.04 desktop (GNOME, NetworkManager, BlueZ, PipeWire, Avahi).
  Il Pi 5 decodifica in hardware **solo HEVC 8 bit**: niente H.264 hardware, HDR o YUV 4:4:4.
- PC Windows 10/11 con GPU in grado di codificare HEVC (NVIDIA, AMD o Intel Quick Sync).
- Rete locale, meglio Wi-Fi a 5 GHz o un cavo diretto tra Pi e PC.

## Installazione sul Pi

```bash
git clone https://github.com/filofab/Remote-monitor.git ~/pi5-kiosk
sudo ~/pi5-kiosk/install.sh
```

`install.sh` installa `cage`, `wlr-randr`, `python3-qrcode`, `tmux`, Flatpak e Moonlight, poi:

- crea i servizi `pi5-kiosk` (il kiosk) e `pi5-desktop` (torna a GNOME);
- disattiva il risparmio energetico del Wi-Fi, che causa scatti nello stream;
- aggiunge una regola polkit che permette all'utente **solo** di passare tra kiosk e desktop;
- dal riavvio successivo avvia il kiosk al posto di GNOME (che resta installato).

Prima del primo stream abbina il PC: dalla pagina di configurazione (*Cerca PC in rete* →
*Abbina*), oppure da GNOME con `flatpak run com.moonlight_stream.Moonlight pair <ip-del-pc>`.

Per tornare a GNOME all'avvio: `sudo ~/pi5-kiosk/uninstall.sh`. Per passarci al volo:
`systemctl start pi5-desktop.service` (e `systemctl start pi5-kiosk.service` per tornare).

### Manutenzione da remoto con Claude Code (facoltativa)

`system/claude-pi5.service` tiene acceso il server di [Claude Code](https://code.claude.com)
Remote Control: il Pi compare nell'app Claude e su claude.ai/code, e da lì apri una sessione quando
serve (lavora in `~/pi5-kiosk`, con il contesto di `CLAUDE.md`). All'avvio non apre nessuna
sessione, così non occupa memoria e non riempie l'elenco quando non la usi.

```bash
curl -fsSL https://claude.ai/install.sh | bash      # poi login con `claude`
cd ~/pi5-kiosk && claude remote-control --name PI5 --spawn=same-dir   # una volta, per le conferme
# il servizio lancia tools/claude-pi5.sh (attende l'ora NTP, poi avvia il server senza sessioni)
cp system/claude-pi5.service ~/.config/systemd/user/
systemctl --user enable --now claude-pi5.service
```

## Sicurezza

- La pagina esegue solo azioni predefinite, con argomenti validati e senza shell; non legge file di
  Claude né credenziali.
- Serve il PIN mostrato sullo schermo; dopo 5 tentativi sbagliati si blocca per un minuto.
  Le richieste che modificano qualcosa vogliono un'intestazione dedicata e un cookie
  `SameSite=Strict`, così un altro sito aperto sul telefono non può comandare il Pi.
- L'hotspot usa WPA2 con una password casuale generata al primo avvio
  (`~/.config/pi5-kiosk/config.json`, fuori dal repository).
- Il PIN della pagina, quello di abbinamento e la password dell'hotspot sono generati a caso sul Pi:
  nel repository non ci sono password, chiavi o dati della rete di casa. I dati specifici
  dell'installazione stanno in `CLAUDE.local.md`, escluso da `.gitignore`.
- La pagina è in HTTP semplice: PIN e password Wi-Fi viaggiano in chiaro sulla rete locale.
  Usala dall'hotspot del Pi o da una rete di cui ti fidi.

## Problemi noti e soluzioni

- **Dopo una sospensione del PC lo stream non parte** (sul Pi: "il PC non offre HEVC"): Apollo ha
  perso l'encoder HEVC (serverinfo senza il bit 0x100) e usa quello software, solo H.264, che il Pi
  non decodifica in hardware. Rimedio: riavviare `ApolloService` a schermo acceso; per farlo in
  automatico `windows/installa-controllo-hevc.ps1` (vedi `windows/README.md`).
- **Lo stream mostra una copia dello schermo del PC, non il monitor esteso** (anche dopo Win+P →
  *Estendi*): Apollo ha scelto lo schermo da catturare all'inizio della sessione, quando il monitor
  virtuale era in duplicazione o non ancora pronto, e Moonlight riprende quella stessa sessione
  (`<resume>1</resume>` nel log del kiosk). Cambiare modalità in Windows non basta: riavvia il servizio
  `ApolloService` sul PC (`Restart-Service ApolloService` da PowerShell come amministratore) e poi
  premi Riconnetti sul Pi. Se Windows rimette il monitor in duplicazione, Win+P → *Estendi*.
  Successo il 13/12/2026: è bastato il riavvio di Apollo.
- **"Disabling V-sync because refresh rate limit exceeded"** nel log: il monitor va a 119,98 Hz
  contro i 120 fps richiesti. Non è un errore.
- **Schermo nero, Moonlight si chiude dopo 3 s con codice 1**: la sandbox di Flatpak (`bwrap`)
  rifiuta di partire se il processo ha capability "ambient", che `pam_systemd` dà alla sessione del
  kiosk. Il kiosk le azzera all'avvio (`prctl(PR_CAP_AMBIENT_CLEAR_ALL)` in `app/main.py`). Se si
  ripresenta, il log mostra le righe `moonlight> ...` con l'errore vero.
- **Il Pi non trova il PC**: nella pagina premi *Cerca PC in rete*. Se non compare niente, il PC
  è spento, è su un'altra rete o Apollo non è avviato. Anche le reti per ospiti spesso isolano i
  dispositivi tra loro. Il pulsante prova la porta 47989 di tutti gli indirizzi della rete (fino a
  una /22): funziona anche quando Windows considera la rete "Pubblica" e blocca mDNS, purché la regola
  del firewall di Apollo valga su tutti i profili (è così con l'installazione standard, e
  `installa-apollo-nuovo-pc.ps1 -SoloVerifica` lo controlla). Controlli da fare sul PC:
  [`windows/README.md`](windows/README.md#il-pi-non-trova-il-pc).
- **Wi-Fi che cade per circa 30 s ogni tanto** (nel log del kiosk `mDNS: pi5.local -> None`, e lo
  stream riparte): con lo stesso nome di rete su 2,4 e 5 GHz, o con più access point, il router
  può chiedere al Pi di cambiare banda (richieste "WNM" di 802.11v nel journal di
  `wpa_supplicant`), e il passaggio fallisce. Successo il 24/12/2026 su una rete TP-Link a più
  access point. Rimedio: legare quella rete ai 5 GHz,
  `nmcli connection modify "<nome rete>" 802-11-wireless.band a`, attivo dal collegamento
  successivo. Per tornare indietro: `802-11-wireless.band ""`.
- **Nell'app il Pi c'è ma non ha sessioni aperte**: è voluto, il servizio avvia il server di Remote
  Control con `--no-create-session-in-dir`. Apri una sessione nuova dal dispositivo nell'app. Se un
  aggiornamento di Claude Code non accetta più l'opzione, lo script riparte da solo con il comando
  di prima (`journalctl --user -t claude-pi5`).
- **La sessione Claude "PI5" risulta offline**: `claude remote-control` al primo avvio chiede la
  "Spawn mode" e resta fermo in attesa. Il servizio passa già `--spawn=same-dir`; su un'installazione
  vecchia: `tmux send-keys -t pi5 1 Enter`.
- **Dopo un riavvio del kiosk lo stream impiegava un minuto e mezzo a partire**: il portale GTK
  di sistema, interrogato da Moonlight, moriva con la vecchia sessione e restava bloccato. Il
  kiosk ora lo rimette in piedi all'avvio (`realign_portal()` in `app/main.py`), e la schermata
  del kiosk non lo usa più (`GDK_DEBUG=no-portals`).
- **cage 0.2.1**: la schermata non deve chiamare `fullscreen()` (crash di cage) e Moonlight va
  avviato in modalità `borderless`; con `fullscreen` perde la decodifica hardware.
- **GPU dedicata NVIDIA su un portatile Intel + NVIDIA**: in una prova reale Apollo non è riuscito a
  creare il monitor virtuale sulla NVIDIA. Dettagli e come tornare indietro in
  [`windows/README.md`](windows/README.md).
- **"Undervoltage detected!" nel log del kernel** (`journalctl -b -k | grep Undervoltage`):
  l'alimentatore non regge il Pi 5, che vuole 5 V / 5 A con USB-PD. La sottotensione può causare
  rallentamenti, cadute del Wi-Fi ed errori sulla scheda. Con
  `od -An -tu4 --endian=big /proc/device-tree/chosen/power/max_current` si vede la corrente
  concordata: 5000 con l'alimentatore ufficiale da 27 W, 900 con un caricatore senza USB-PD o
  con un cavo da USB-A. Rimedio: l'alimentatore ufficiale da 27 W, o uno USB-C PD da 5 V / 5 A,
  con il suo cavo.
- **Log del kiosk**: `journalctl -b _COMM=python3 -f`. Con `journalctl -u pi5-kiosk` si vedono solo
  le righe di systemd, perché `pam_systemd` sposta il kiosk nella sessione di login. Il PIN della
  pagina è nella riga "avvio; PIN della pagina", utile se lo schermo non lo mostra.

## Struttura

| Percorso | Contenuto |
|---|---|
| `app/` | kiosk in Python: controller, ricerca dei PC (mDNS e porta 47989), schermata GTK 4 con QR, pagina web, Bluetooth (BlueZ D-Bus), Wi-Fi (nmcli) |
| `web/index.html` | pagina di configurazione |
| `system/` | servizi systemd, regola polkit, configurazione NetworkManager |
| `tools/` | stream da GNOME (`secondo-schermo.sh`) e profilo per il cavo diretto (`rete-diretta.sh`) |
| `windows/` | lato PC: installazione e verifica di Apollo, scelta della GPU, rete per il cavo diretto |
| `CLAUDE.md` | note tecniche per la sessione Claude di manutenzione |

Licenza: [MIT](LICENSE).
