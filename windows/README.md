# Parte Windows: Apollo

Il PC Windows fa da *host*. [Apollo](https://github.com/ClassicOldSong/Apollo) (un fork di Sunshine) crea un **monitor virtuale** con la risoluzione e la frequenza chieste dal Pi, poi lo trasmette in HEVC a Moonlight. Per Windows è un normale secondo monitor, in modalità estesa. Il monitor virtuale compare quando parte lo stream e sparisce quando finisce.

## Script

| Script | A cosa serve |
|---|---|
| `installa-apollo-nuovo-pc.ps1` | installa e configura Apollo su un PC nuovo (`-SoloVerifica` per la sola diagnosi) |
| `imposta-gpu-apollo.ps1` | sceglie la GPU usata da Apollo (`-Gpu intel`, `nvidia` o `auto`) |
| `configura-rete-diretta.ps1` | prepara la scheda di rete per il cavo diretto col Pi (`-SoloVerifica` per la sola diagnosi) |
| `installa-controllo-hevc.ps1` | installa il controllo automatico che riavvia Apollo se perde HEVC dopo una sospensione (`-Disinstalla` per toglierlo) |
| `controllo-hevc-apollo.ps1` | il controllo vero e proprio, eseguito dall'attività pianificata (`-Prova` per vedere cosa farebbe) |

Tutti chiedono da soli l'UAC, scrivono un log accanto a sé stessi (escluso da git) e non contengono dati personali.

## Requisiti

- **Windows 10 o 11.** Il monitor virtuale di Apollo (driver SudoVDA) esiste solo su Windows.
- **Una GPU che codifica HEVC in hardware**: NVIDIA (NVENC), AMD (AMF) o Intel (Quick Sync).
  Il Pi 5 decodifica in hardware **solo HEVC a 8 bit**: niente H.264 in hardware, niente HDR o 10 bit, niente 4:4:4.
- **PC e Pi sulla stessa rete**: Wi-Fi a 5 GHz oppure cavo.

## Installazione rapida

Copia `installa-apollo-nuovo-pc.ps1` sul PC ed eseguilo da un PowerShell qualsiasi. La richiesta UAC compare da sola.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File ".\installa-apollo-nuovo-pc.ps1"
```

Lo script:

1. mostra le GPU e l'encoder HEVC atteso per ciascuna;
2. se Apollo manca, scarica la **v0.4.6** dalla release ufficiale e ne controlla dimensione e SHA256 (`42b2aefaacb3474511517a56b96ee9f0517f30ac38b5dd2fda9fd5b478f5021a`). Poi apre l'installer, che installa anche il driver SudoVDA;
3. controlla SudoVDA e segnala altri driver di monitor virtuale;
4. imposta *Device configuration = "Activate the display automatically"*, dopo aver fatto un backup di `sunshine.conf`;
5. controlla le regole del firewall e le crea solo se mancano; avvisa, senza cambiarle, se non valgono sulle reti *Pubbliche*;
6. riavvia il servizio e verifica nel log che ci sia un encoder HEVC;
7. mostra gli IP del PC e i passi manuali rimasti.

Con `-SoloVerifica` lo script non modifica nulla, si limita a diagnosticare un PC già configurato. In questa modalità non servono i permessi di amministratore.

## Impostazioni di Apollo che funzionano

| Impostazione | Valore |
|---|---|
| Versione | 0.4.6 |
| Audio/Video → Advanced display device options → **Device configuration** | **Activate the display automatically**. **Non** "...and make it a primary display": così il monitor fisico resta il principale. |
| Headless Mode | disattivata |
| Adapter Name | vuoto (GPU scelta in automatico) |
| Encoder | automatico |
| HEVC Support | automatico, in base all'encoder |
| Firewall | le regole "Apollo" create dall'installer bastano (programma `sunshine.exe`, TCP e UDP) |

Porte usate: TCP 47984, 47989, 48010, più 47990 per la web UI, che risponde anche agli altri dispositivi della rete (protetta da nome utente e password). UDP 47998-48000, 48002, 48010.

## Abbinamento del Pi

1. Apri `https://localhost:47990`. Il certificato è self-signed: scegli *Avanzate → Procedi*. Crea nome utente e password.
2. Apri la pagina del Pi (`http://pi5.local:8080`, si entra con il PIN a 6 cifre sullo schermo del Pi) e premi **Cerca PC in rete**. Accanto al PC premi **Abbina**: compare il PIN di abbinamento, diverso da quello della pagina. Se il PC non è nell'elenco usa **Abbina a mano** con il suo IP, e vedi [Il Pi non trova il PC](#il-pi-non-trova-il-pc).
3. In Apollo usa la scheda **PIN Pairing**: inserisci il PIN di abbinamento e un nome per il client.
   **Non usare "OTP Pairing"**: serve solo ai client Artemis. Se scrivi lì il PIN, crei un codice usa e getta e il Pi non viene abbinato.
4. Il **primo** client abbinato riceve tutti i permessi. Quelli successivi possono solo vedere gli stream e l'elenco delle app: per avviare app e usare mouse e tastiera vanno dati i permessi *Launch Apps*, *Mouse Input* e *Keyboard Input*.

### Il Pi non trova il PC

Il Pi cerca i PC via mDNS e provando la porta TCP 47989 sulla rete locale. Se il PC non compare:

- controlla che PC e Pi siano sulla stessa rete e che `ApolloService` sia in esecuzione;
- controlla il firewall con `installa-apollo-nuovo-pc.ps1 -SoloVerifica`. Sui Wi-Fi nuovi Windows sceglie spesso il profilo *Pubblica*: se le regole "Apollo" valgono solo per le reti private, lì il PC non risponde. L'installer di Apollo le crea per tutti i profili, ma possono essere state limitate dopo.

Se la rete è tua, la soluzione migliore è impostarla come *Privata*. Altrimenti estendi le regole, da PowerShell come amministratore:

```powershell
Set-NetFirewallRule -DisplayName 'Apollo' -Profile Any
```

Con le regole valide ovunque, su un Wi-Fi pubblico chiunque sia collegato a quella rete può raggiungere le porte di Apollo. Per usarlo servono comunque l'abbinamento o la password della web UI, che quindi deve essere robusta.

## Primo stream (solo la prima volta)

- Dal Pi avvia l'app **"Virtual Display"**, che Apollo crea da solo quando SudoVDA funziona.
- Al primo collegamento Windows installa il monitor nuovo e può metterlo in **duplicazione**. In quel caso Apollo non trova in tempo il nome del monitor e trasmette lo schermo fisico: nel log c'è `Virtual Display creation failed, or cannot get created display name in time!`. Per sistemare:
  1. premi **Win+P → Estendi**;
  2. chiudi lo stream;
  3. **riavvia il servizio di Apollo**. Il pulsante *Restart* della web UI non sempre funziona, meglio questo comando:
     ```powershell
     Start-Process powershell -Verb RunAs -ArgumentList '-NoProfile -Command Restart-Service ApolloService'
     ```
  4. riavvia lo stream.
- Basta una volta: Apollo dà al Pi un'identità fissa, quindi Windows ricorda la modalità estesa, la posizione e la frequenza.
- Sistema la posizione del monitor in *Impostazioni → Sistema → Schermo*.

## PC con due GPU (portatili)

- Senza altre impostazioni Apollo usa la GPU che pilota lo schermo, di solito quella integrata (per esempio `hevc_qsv` su Intel).
- Per usare la GPU dedicata il README di Apollo dice di impostare *Adapter Name* = nome della GPU dedicata, attivare la **Headless Mode** e riavviare il PC.
- Lo script `imposta-gpu-apollo.ps1` fa il cambio in un colpo solo: backup di `sunshine.conf`, impostazione di *Adapter Name* (ed eventualmente della Headless Mode), riavvio del servizio e controllo dell'encoder trovato.

  ```powershell
  # GPU dedicata NVIDIA, con Headless Mode (poi riavvia il PC)
  powershell -NoProfile -ExecutionPolicy Bypass -File ".\imposta-gpu-apollo.ps1" -Gpu nvidia -Headless
  # Ritorno alla GPU Intel, senza bisogno di riavviare
  powershell -NoProfile -ExecutionPolicy Bypass -File ".\imposta-gpu-apollo.ps1" -Gpu intel
  # Adapter Name vuoto, come dopo l'installazione
  powershell -NoProfile -ExecutionPolicy Bypass -File ".\imposta-gpu-apollo.ps1" -Gpu auto
  ```

### Esperienza reale: NVENC su un portatile Intel + NVIDIA

Su un portatile con Intel UHD (Tiger Lake), che pilota lo schermo, e NVIDIA RTX 3050 Laptop, **la GPU NVIDIA non ha funzionato**. Il problema si presentava sia con il solo *Adapter Name* sia con *Adapter Name* più Headless Mode e riavvio del PC:

- il log ripeteva `Failed to locate an output device` e poi `Fatal: Unable to find display or encoder during startup`;
- il monitor virtuale, anche quello temporaneo che Apollo crea per provare gli encoder, non compariva mai sulla scheda NVIDIA;
- risultato: nessun encoder disponibile e niente stream finché non si torna alla GPU Intel.

Per tornare indietro conviene `-Gpu intel` invece di `-Gpu auto`. Impostando esplicitamente la scheda Intel, Apollo riporta subito lì il monitor virtuale, senza riavviare il PC.

Con Intel Quick Sync la latenza di elaborazione sul PC è di circa 9 ms, più che sufficiente per un secondo schermo. Prima di provare la GPU dedicata conviene valutare se il guadagno vale il tempo.

## Dopo la sospensione: Apollo perde HEVC

**Sintomo**: dopo che il PC è andato in sospensione, lo schermo del Pi resta nero. Moonlight dice che il codec e la decodifica hardware non sono compatibili. Il `serverinfo` di Apollo (`http://<pc>:47989/serverinfo`) riporta `ServerCodecModeSupport` senza il bit `0x100` (per esempio `262145` = `0x40001`, solo H.264) e `MaxLumaPixelsHEVC=0`.

**Causa** (dal log e dagli eventi di Windows):

1. quando il PC entra in sospensione, il servizio di Apollo riavvia il programma;
2. il nuovo processo cerca gli encoder mentre lo schermo si sta spegnendo (`Failed to locate an output device`) e la ricerca resta sospesa col PC;
3. al risveglio lo schermo non è ancora pronto, l'encoder hardware risulta non disponibile e Apollo ripiega su `libx264 [software]`, che offre solo H.264;
4. da lì Apollo non riprova più l'hardware da solo.

**Rimedio immediato**: riavviare il servizio a schermo acceso.

```powershell
Start-Process powershell -Verb RunAs -ArgumentList '-NoProfile -Command Restart-Service ApolloService'
```

**Rimedio automatico**: `installa-controllo-hevc.ps1` crea l'attività pianificata *"Apollo - controllo HEVC"*. Gira come SYSTEM al risveglio, all'avvio e ogni 30 minuti, ed esegue `controllo-hevc-apollo.ps1`, che:

- legge `serverinfo` e non fa niente se HEVC c'è;
- non riavvia mai durante uno stream in corso;
- se HEVC manca, o Apollo non risponde da 2 minuti, riavvia `ApolloService` (al massimo 2 volte);
- annota tutto in `C:\Program Files\ApolloHevcCheck\controllo-hevc.log`.

Lo script viene copiato in `C:\Program Files\ApolloHevcCheck`, modificabile solo dagli amministratori: un'attività che gira come SYSTEM non deve eseguire file che un utente normale può cambiare.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File ".\installa-controllo-hevc.ps1"               # installa e fa una prima prova
powershell -NoProfile -ExecutionPolicy Bypass -File ".\installa-controllo-hevc.ps1" -Disinstalla  # toglie tutto
```

## Cavo diretto (facoltativo)

Al posto del Wi-Fi si può collegare il Pi al PC con un cavo ethernet, senza router in mezzo:

- sul Pi: `tools/rete-diretta.sh` crea il profilo `pc-diretto` (10.10.10.2/24, senza gateway);
- sul PC: `configura-rete-diretta.ps1` imposta 10.10.10.1/24 sulla scheda `Ethernet`, senza gateway né DNS, quindi internet resta sul Wi-Fi. Mette anche la velocità in autonegoziazione, disattiva il risparmio energetico della scheda e, appena c'è collegamento, imposta la rete come *Privata*. Per un'altra scheda usa `-Scheda "Nome"`.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File ".\configura-rete-diretta.ps1"
```

Poi nella pagina del Pi si usa **Abbina a mano** con l'indirizzo `10.10.10.1`.

> Nota: nelle prove lo script ha configurato la scheda senza errori, ma il cavo usato era guasto (LED della porta spenti), quindi il percorso completo col link attivo non è stato verificato. Se la velocità era forzata a 1 Gbps, l'autonegoziazione è il primo sospettato. Se il link manca anche dopo, il problema è il cavo o una porta.

## Frame rate

- Il monitor virtuale gira alla frequenza chiesta dal Pi, per esempio 120 Hz.
- Apollo invia un frame solo quando lo schermo cambia, con un minimo di circa *fps/10*. Il flusso è quindi dinamico: pochi fps quando lo schermo è fermo, fino al massimo quando qualcosa si muove.
- Valori misurati con 1080p120 in Wi-Fi a 5 GHz, 40 Mbps, `hevc_qsv` su Intel UHD (Tiger Lake):

  | Misura | Valore |
  |---|---|
  | Latenza di rete | 2 ms |
  | Frame persi | 0,03 % |
  | Elaborazione sul PC (cattura e codifica) | ~9 ms in media |
  | Decodifica sul Pi | ~2 ms |

## Diagnosi

- Log: `C:\Program Files\Apollo\config\sunshine.log`. Righe utili:
  - `Virtual Display created at \\.\DISPLAYnn`: il monitor virtuale è stato creato;
  - `Found HEVC encoder: hevc_...`: c'è un encoder hardware (gli errori `av1_qsv` durante la prova degli encoder sono normali);
  - `Offset : 1920x0` nella cattura: Apollo sta catturando il monitor virtuale. `0x0` vuol dire che sta catturando lo schermo principale.
- Altri driver di monitor virtuale (Splashtop Wired XDisplay, Duet Display, Parsec VDD...) possono creare conflitti. Se il monitor virtuale non compare, disattivali.

## Cosa non mettere mai nel repository

- `C:\Program Files\Apollo\config\`: contiene `sunshine_state.json`, con l'hash della password della web UI e i certificati dei client abbinati, e la cartella `credentials\`, con le chiavi del PC.
- I log (`*.log`), il nome utente e la password della web UI, i PIN di abbinamento.
