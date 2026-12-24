<#
  Installa e configura Apollo 0.4.6 su un PC Windows per usare il Raspberry Pi 5
  (Moonlight) come secondo monitor esteso.

  Uso (in un PowerShell qualsiasi, lo script chiede da solo l'UAC):
    powershell -NoProfile -ExecutionPolicy Bypass -File ".\installa-apollo-nuovo-pc.ps1"

  Solo controllo, senza installare o modificare nulla (non serve l'amministratore):
    powershell -NoProfile -ExecutionPolicy Bypass -File ".\installa-apollo-nuovo-pc.ps1" -SoloVerifica

  Cosa fa:
    1. mostra le GPU e l'encoder HEVC che ci si aspetta
    2. se Apollo non c'è: lo scarica dalla release ufficiale GitHub, verifica dimensione
       e SHA256, e avvia l'installer (opzioni predefinite, incluso il driver SudoVDA)
    3. controlla il driver SudoVDA e segnala altri driver di monitor virtuale
    4. imposta "Activate the display automatically" (dd_configuration_option = ensure_active),
       facendo prima un backup di sunshine.conf; il monitor principale non viene toccato
    5. controlla le regole firewall di Apollo e le crea solo se mancano
    6. riavvia il servizio e verifica nel log che ci sia un encoder HEVC hardware
    7. mostra gli IP del PC e i passi manuali rimasti (credenziali, PIN, primo stream)
#>
param(
    [switch]$SoloVerifica,
    [switch]$Elevato
)

$ErrorActionPreference = 'Stop'
$ApolloVersion = '0.4.6'
$ApolloUrl     = "https://github.com/ClassicOldSong/Apollo/releases/download/v$ApolloVersion/Apollo-$ApolloVersion.exe"
$ApolloSha256  = '42b2aefaacb3474511517a56b96ee9f0517f30ac38b5dd2fda9fd5b478f5021a'
$ApolloSize    = 17529901
$ServiceName   = 'ApolloService'
$RestartCmd    = "Start-Process powershell -Verb RunAs -ArgumentList '-NoProfile -Command Restart-Service $ServiceName'"

function Write-Step([string]$Text) { Write-Host ''; Write-Host "== $Text" -ForegroundColor Cyan }
function Write-Ok([string]$Text)   { Write-Host "   OK  $Text" -ForegroundColor Green }
function Write-Warn([string]$Text) { Write-Host "   !!  $Text" -ForegroundColor Yellow }
function Write-Info([string]$Text) { Write-Host "       $Text" }
function Stop-Setup([string]$Text) {
    Write-Host ''; Write-Host "ERRORE: $Text" -ForegroundColor Red
    try { Stop-Transcript | Out-Null } catch {}
    exit 1
}

# --- 0. Permessi di amministratore (non servono per -SoloVerifica)
$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $SoloVerifica -and -not $isAdmin) {
    if ($Elevato) { Stop-Setup 'Non e'' stato possibile ottenere i permessi di amministratore.' }
    Write-Host 'Servono i permessi di amministratore: approva la richiesta UAC che sta per comparire.'
    Start-Process powershell -Verb RunAs -ArgumentList "-NoProfile -ExecutionPolicy Bypass -NoExit -File `"$PSCommandPath`" -Elevato"
    exit
}

# --- Log della sessione accanto allo script (o in TEMP se la cartella non è scrivibile)
$logPath = Join-Path $PSScriptRoot 'installa-apollo.log'
try { Start-Transcript -Path $logPath -Force | Out-Null }
catch { $logPath = Join-Path $env:TEMP 'installa-apollo.log'; Start-Transcript -Path $logPath -Force | Out-Null }

if ($SoloVerifica) { Write-Host 'Modalità SOLO VERIFICA: nessuna modifica al sistema.' -ForegroundColor Cyan }

# --- 1. GPU
Write-Step '1. Schede video'
$gpus = @(Get-CimInstance Win32_VideoController | Where-Object { $_.PNPDeviceID -like 'PCI*' })
foreach ($g in $gpus) {
    $enc = 'encoder HEVC: sconosciuto'
    if ($g.Name -match 'NVIDIA')           { $enc = 'encoder atteso: hevc_nvenc' }
    elseif ($g.Name -match 'AMD|Radeon')   { $enc = 'encoder atteso: hevc_amf' }
    elseif ($g.Name -match 'Intel')        { $enc = 'encoder atteso: hevc_qsv' }
    $date = ''
    if ($g.DriverDate) { $date = ', ' + $g.DriverDate.ToString('yyyy-MM-dd') }
    Write-Info "$($g.Name)  (driver $($g.DriverVersion)$date)  -> $enc"
}
if ($gpus.Count -gt 1) {
    Write-Warn 'PC con due GPU: Apollo userà quella che pilota lo schermo (di solito la integrata).'
    Write-Info 'Per provare la dedicata: imposta-gpu-apollo.ps1 -Gpu nvidia -Headless, poi riavvio del PC.'
    Write-Info 'Su alcuni portatili non funziona: si torna indietro con imposta-gpu-apollo.ps1 -Gpu intel.'
}

# --- 2. Installazione
Write-Step "2. Apollo $ApolloVersion"
$svc = Get-Service $ServiceName -ErrorAction SilentlyContinue
if ($svc) {
    Write-Ok "Apollo è già installato (servizio $($svc.Status)): salto il download."
} elseif ($SoloVerifica) {
    Write-Warn 'Apollo non è installato.'
} else {
    $dlDir = Join-Path $env:TEMP ('apollo-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $dlDir | Out-Null
    $exe = Join-Path $dlDir "Apollo-$ApolloVersion.exe"
    Write-Info "Scarico $ApolloUrl"
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $ProgressPreference = 'SilentlyContinue'
    Invoke-WebRequest -UseBasicParsing -Uri $ApolloUrl -OutFile $exe
    $size = (Get-Item $exe).Length
    $hash = (Get-FileHash $exe -Algorithm SHA256).Hash.ToLower()
    if ($size -ne $ApolloSize -or $hash -ne $ApolloSha256) {
        Remove-Item $dlDir -Recurse -Force -ErrorAction SilentlyContinue
        Stop-Setup "Il file scaricato non corrisponde alla release ufficiale (dimensione $size, sha256 $hash). Non lo installo."
    }
    Write-Ok 'Download verificato (dimensione e SHA256 della release ufficiale).'
    Write-Info 'Si apre l''installer: lascia le opzioni predefinite e conferma il driver SudoVDA se Windows lo chiede.'
    $p = Start-Process -FilePath $exe -Wait -PassThru
    Write-Info "Installer terminato (codice $($p.ExitCode))."
    Remove-Item $dlDir -Recurse -Force -ErrorAction SilentlyContinue
    $svc = Get-Service $ServiceName -ErrorAction SilentlyContinue
    if (-not $svc) { Stop-Setup 'Dopo l''installazione il servizio Apollo non esiste. Installazione annullata o fallita.' }
    Write-Ok 'Apollo installato.'
}

if (-not $svc) {
    Write-Host ''; Write-Host 'Apollo non è installato: il resto della verifica non è applicabile.' -ForegroundColor Yellow
    Stop-Transcript | Out-Null
    exit 0
}

# Cartella di installazione ricavata dal servizio (...\tools\sunshinesvc.exe)
$svcPath  = (Get-CimInstance Win32_Service -Filter "Name='$ServiceName'").PathName.Trim('"')
$root     = Split-Path (Split-Path $svcPath -Parent) -Parent
$conf     = Join-Path $root 'config\sunshine.conf'
$apLog    = Join-Path $root 'config\sunshine.log'
Write-Info "Cartella: $root"

# --- 3. Driver del monitor virtuale
Write-Step '3. Driver SudoVDA'
$displays = @(Get-PnpDevice -Class Display -ErrorAction SilentlyContinue)
$vda = $displays | Where-Object { $_.FriendlyName -match 'SudoMaker|SudoVDA' } | Select-Object -First 1
if ($vda -and $vda.Status -eq 'OK') { Write-Ok "$($vda.FriendlyName) presente e funzionante." }
elseif ($vda) { Write-Warn "$($vda.FriendlyName) presente ma con stato $($vda.Status). Prova a reinstallare Apollo." }
else { Write-Warn 'SudoVDA non trovato: senza di esso non si crea il monitor virtuale. Reinstalla Apollo.' }
$others = $displays | Where-Object { $_.InstanceId -notlike 'PCI*' -and $_.FriendlyName -notmatch 'SudoMaker|SudoVDA' }
foreach ($o in $others) {
    Write-Warn "Altro driver di monitor virtuale: $($o.FriendlyName) (stato $($o.Status))."
    Write-Info 'Apollo consiglia di non averne altri: se il monitor virtuale non compare, disattiva questo.'
}

# --- 4. Configurazione
Write-Step '4. Configurazione di Apollo'
$key  = 'dd_configuration_option'
$want = "$key = ensure_active"
$lines = @()
if (Test-Path $conf) { $lines = @([IO.File]::ReadAllLines($conf)) }
$current = $lines | Where-Object { $_ -match "^\s*$key\s*=" } | Select-Object -First 1
if ($current -and ($current -replace '\s', '') -eq ($want -replace '\s', '')) {
    Write-Ok 'Device configuration è già "Activate the display automatically".'
} elseif ($SoloVerifica) {
    if ($current) { Write-Warn "Impostazione attuale: $current (attesa: $want)" }
    else { Write-Warn "Device configuration non impostata (attesa: $want)" }
} else {
    if (Test-Path $conf) { Copy-Item $conf "$conf.bak-$(Get-Date -Format 'yyyyMMdd-HHmmss')" }
    $out = New-Object System.Collections.Generic.List[string]
    $done = $false
    foreach ($l in $lines) {
        if ($l -match "^\s*$key\s*=") { if (-not $done) { $out.Add($want); $done = $true } }
        else { $out.Add($l) }
    }
    if (-not $done) { $out.Insert(0, $want) }
    [IO.File]::WriteAllLines($conf, $out.ToArray(), (New-Object Text.UTF8Encoding($false)))
    Write-Ok 'Impostato Device configuration = "Activate the display automatically" (backup di sunshine.conf creato).'
}
$other = $lines | Where-Object { $_ -match '^\s*(headless_mode|adapter_name|encoder|hevc_mode)\s*=' }
foreach ($o in $other) { Write-Info "Nota, impostazione non predefinita presente: $o" }

# --- 5. Firewall
Write-Step '5. Firewall'
# Per ogni protocollo, i profili di rete (Any, Domain, Private, Public) su cui Apollo è consentito
function Get-ApolloFirewall {
    $found = @{}
    foreach ($r in @(Get-NetFirewallRule -DisplayName 'Apollo' -ErrorAction SilentlyContinue)) {
        if ("$($r.Enabled)" -eq 'True' -and "$($r.Direction)" -eq 'Inbound' -and "$($r.Action)" -eq 'Allow') {
            $proto = "$(($r | Get-NetFirewallPortFilter).Protocol)"
            $found[$proto] = @($found[$proto]) + "$($r.Profile)" | Where-Object { $_ }
        }
    }
    return $found
}
$fw = Get-ApolloFirewall
if (-not ($fw['TCP'] -and $fw['UDP']) -and -not $SoloVerifica) {
    Write-Info 'Regole mancanti: le creo con lo script ufficiale di Apollo.'
    & cmd.exe /c "`"$(Join-Path $root 'scripts\add-firewall-rule.bat')`""
    $fw = Get-ApolloFirewall
}
if (-not ($fw['TCP'] -and $fw['UDP'])) {
    Write-Warn 'Regole firewall di Apollo mancanti o incomplete.'
} else {
    # Sui Wi-Fi nuovi Windows sceglie spesso il profilo Pubblica: le regole devono valere anche lì
    $noPublic = @('TCP', 'UDP') | Where-Object { "$($fw[$_])" -notmatch 'Any|Public' }
    if (-not $noPublic) {
        Write-Ok 'Regole "Apollo" in ingresso presenti per TCP e UDP, anche sulle reti Pubbliche.'
    } else {
        Write-Warn "Regole `"Apollo`" presenti, ma non valide sulle reti Pubbliche ($($noPublic -join ' e '))."
        Write-Info 'Su un Wi-Fi che Windows considera "Pubblica" il Pi non troverà questo PC. Due rimedi:'
        Write-Info '- se la rete è tua, impostala come Privata (Impostazioni -> Rete e Internet -> Wi-Fi -> Proprietà);'
        Write-Info '- oppure estendi le regole a tutte le reti (PowerShell come amministratore):'
        Write-Info "  Set-NetFirewallRule -DisplayName 'Apollo' -Profile Any"
    }
}

# --- 6. Riavvio e controllo dell'encoder
Write-Step '6. Servizio ed encoder'
function Read-ApolloLog([Nullable[datetime]]$Since) {
    if (-not (Test-Path $apLog)) { return $null }
    $first = Get-Content $apLog -TotalCount 1 -ErrorAction SilentlyContinue
    if ($first -notmatch '^\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})') { return $null }
    $start = [datetime]::ParseExact($Matches[1], 'yyyy-MM-dd HH:mm:ss', $null)
    if ($Since -and $start -lt $Since.Value.AddSeconds(-2)) { return $null }
    return @(Get-Content $apLog -ErrorAction SilentlyContinue)
}
$content = $null
if ($SoloVerifica) {
    $content = Read-ApolloLog $null
} else {
    $t0 = Get-Date
    Restart-Service $ServiceName -Force
    $deadline = (Get-Date).AddSeconds(60)
    while ((Get-Date) -lt $deadline) {
        Start-Sleep -Seconds 2
        $content = Read-ApolloLog $t0
        if ($content -and ($content | Select-String 'Configuration UI available')) { break }
    }
}
$svc = Get-Service $ServiceName
if ($svc.Status -eq 'Running') { Write-Ok 'Servizio Apollo in esecuzione.' } else { Write-Warn "Servizio Apollo: $($svc.Status)" }
if ($content) {
    $hevc = $content | Select-String 'Found HEVC encoder' | Select-Object -Last 1
    if ($hevc) { Write-Ok ($hevc.Line -replace '^\[[^\]]+\]:\s*Info:\s*', '') }
    else { Write-Warn 'Nessun encoder HEVC trovato: il Pi 5 decodifica in hardware solo HEVC. Aggiorna i driver della GPU.' }
    $fatal = $content | Select-String 'Fatal:'
    foreach ($f in $fatal) { Write-Warn $f.Line }
} else {
    Write-Warn "Non riesco a leggere il log di Apollo ($apLog)."
}

# --- 7. Riepilogo e passi manuali
Write-Step '7. Indirizzi di questo PC (servono solo per "Abbina a mano" sul Pi)'
Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
    Where-Object { $_.IPAddress -notlike '169.254.*' -and $_.IPAddress -ne '127.0.0.1' } |
    ForEach-Object { Write-Info "$($_.InterfaceAlias): $($_.IPAddress)" }

Write-Step 'Passi manuali rimasti'
Write-Info '1. Apri https://localhost:47990 nel browser (avviso certificato: Avanzate -> Procedi).'
Write-Info '   Crea tu nome utente e password.'
Write-Info '2. Apri la pagina del Pi (http://pi5.local:8080, PIN sullo schermo del Pi) e premi'
Write-Info '   "Cerca PC in rete", poi "Abbina" accanto a questo PC. Se non compare: "Abbina a mano" con l''IP.'
Write-Info '3. In Apollo apri la scheda "PIN Pairing" (NON "OTP Pairing"): PIN di abbinamento del Pi + nome.'
Write-Info '4. Dal Pi avvia l''app "Virtual Display".'
Write-Info '   Solo la prima volta, se lo schermo viene duplicato: Win+P -> Estendi, chiudi lo stream'
Write-Info '   e riavvia il servizio con questo comando, poi riavvia lo stream:'
Write-Info "   $RestartCmd"
Write-Info '5. Posiziona il nuovo monitor in Impostazioni -> Schermo. Windows lo ricorderà.'

Stop-Transcript | Out-Null
Write-Host ''
Write-Host "Log salvato in $logPath"
