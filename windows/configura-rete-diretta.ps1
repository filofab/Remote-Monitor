<#
  Configura la scheda di rete del PC per il cavo diretto col Raspberry Pi
  (lato Pi: tools/rete-diretta.sh, profilo "pc-diretto" con 10.10.10.2/24 e nessun gateway).

  Uso (in un PowerShell qualsiasi, lo script chiede da solo l'UAC):
    powershell -NoProfile -ExecutionPolicy Bypass -File ".\configura-rete-diretta.ps1"
    powershell -NoProfile -ExecutionPolicy Bypass -File ".\configura-rete-diretta.ps1" -Scheda "Ethernet 2"

  Solo controllo, senza modificare nulla (non serve l'amministratore):
    powershell -NoProfile -ExecutionPolicy Bypass -File ".\configura-rete-diretta.ps1" -SoloVerifica

  Cosa fa, solo sulla scheda indicata (il Wi-Fi e la rotta verso internet non vengono toccati):
    - velocità in autonegoziazione se era forzata (il gigabit senza autonegoziazione può non dare link)
    - risparmio energetico della scheda disattivato, se il driver lo prevede (meno latenza)
    - DHCP disattivato, IP statico 10.10.10.1/24 senza gateway e senza DNS
    - profilo di rete "Privata" appena il cavo è collegato
    - ping al Pi (10.10.10.2)
#>
param(
    [string]$Scheda = 'Ethernet',
    [string]$Indirizzo = '10.10.10.1',
    [int]$Prefisso = 24,
    [string]$IndirizzoPi = '10.10.10.2',
    [switch]$SoloVerifica,
    [switch]$Elevato
)

$ErrorActionPreference = 'Stop'

function Write-Step([string]$Text) { Write-Host ''; Write-Host "== $Text" -ForegroundColor Cyan }
function Write-Ok([string]$Text)   { Write-Host "   OK  $Text" -ForegroundColor Green }
function Write-Warn([string]$Text) { Write-Host "   !!  $Text" -ForegroundColor Yellow }
function Write-Info([string]$Text) { Write-Host "       $Text" }

# --- Permessi di amministratore (non servono per -SoloVerifica)
$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $SoloVerifica -and -not $isAdmin) {
    if ($Elevato) { Write-Host 'ERRORE: non è stato possibile ottenere i permessi di amministratore.' -ForegroundColor Red; exit 1 }
    $argList = "-NoProfile -ExecutionPolicy Bypass -NoExit -File `"$PSCommandPath`" -Scheda `"$Scheda`" -Indirizzo $Indirizzo -Prefisso $Prefisso -IndirizzoPi $IndirizzoPi -Elevato"
    Start-Process powershell -Verb RunAs -ArgumentList $argList
    exit
}

$logPath = Join-Path $PSScriptRoot 'configura-rete-diretta.log'
try { Start-Transcript -Path $logPath -Force | Out-Null }
catch { $logPath = Join-Path $env:TEMP 'configura-rete-diretta.log'; Start-Transcript -Path $logPath -Force | Out-Null }
if ($SoloVerifica) { Write-Host 'Modalità SOLO VERIFICA: nessuna modifica al sistema.' -ForegroundColor Cyan }

$adapter = Get-NetAdapter -Name $Scheda -ErrorAction SilentlyContinue
if (-not $adapter) {
    Write-Host "ERRORE: la scheda '$Scheda' non esiste. Schede presenti:" -ForegroundColor Red
    Get-NetAdapter | ForEach-Object { Write-Info "$($_.Name)  ($($_.InterfaceDescription), $($_.Status))" }
    Stop-Transcript | Out-Null
    exit 1
}
Write-Info "Scheda: $($adapter.Name) - $($adapter.InterfaceDescription)"

# --- 1. Impostazioni del driver (valori di registro standard, indipendenti dalla lingua)
Write-Step '1. Impostazioni della scheda'
$wanted = [ordered]@{
    '*SpeedDuplex'        = 'velocità e duplex: autonegoziazione'
    '*EEE'                = 'Energy-Efficient Ethernet: disattivato'
    'EnableGreenEthernet' = 'Green Ethernet: disattivato'
    'PowerSavingMode'     = 'Power Saving Mode: disattivato'
}
$props = @(Get-NetAdapterAdvancedProperty -Name $Scheda -ErrorAction SilentlyContinue)
$changed = $false
foreach ($kw in $wanted.Keys) {
    $p = $props | Where-Object { $_.RegistryKeyword -eq $kw } | Select-Object -First 1
    if (-not $p) { continue }
    if ("$($p.RegistryValue)" -eq '0') { Write-Ok "$($wanted[$kw]) (già così)"; continue }
    if ($SoloVerifica) { Write-Warn "$($p.DisplayName) = $($p.DisplayValue) (consigliato: $($wanted[$kw]))"; continue }
    Set-NetAdapterAdvancedProperty -Name $Scheda -RegistryKeyword $kw -RegistryValue 0
    Write-Ok "$($p.DisplayName): $($p.DisplayValue) -> $($wanted[$kw])"
    $changed = $true
}
if ($changed) {
    # la scheda si riavvia dopo il cambio: aspetto che torni prima di toccare l'IP
    $deadline = (Get-Date).AddSeconds(20)
    do { Start-Sleep -Seconds 1; $st = (Get-NetAdapter -Name $Scheda -ErrorAction SilentlyContinue).Status }
    while ((-not $st -or $st -eq 'Disabled') -and (Get-Date) -lt $deadline)
    Start-Sleep -Seconds 2
}

# --- 2. IP statico senza gateway né DNS
Write-Step "2. Indirizzo $Indirizzo/$Prefisso"
if ($SoloVerifica) {
    $ipIf = Get-NetIPInterface -InterfaceAlias $Scheda -AddressFamily IPv4
    $ips  = @(Get-NetIPAddress -InterfaceAlias $Scheda -AddressFamily IPv4 -ErrorAction SilentlyContinue | ForEach-Object { "$($_.IPAddress)/$($_.PrefixLength)" })
    Write-Info "DHCP: $($ipIf.Dhcp)   indirizzi: $($ips -join ', ')"
    if ($ips -contains "$Indirizzo/$Prefisso" -and "$($ipIf.Dhcp)" -eq 'Disabled') { Write-Ok 'Indirizzo statico già impostato.' }
    else { Write-Warn 'Indirizzo statico non impostato (o DHCP ancora attivo).' }
} else {
    for ($i = 0; $i -lt 3; $i++) {
        Set-NetIPInterface -InterfaceAlias $Scheda -AddressFamily IPv4 -Dhcp Disabled
        Start-Sleep -Seconds 1
        if ("$((Get-NetIPInterface -InterfaceAlias $Scheda -AddressFamily IPv4).Dhcp)" -eq 'Disabled') { break }
    }
    if (-not (Get-NetIPAddress -InterfaceAlias $Scheda -IPAddress $Indirizzo -ErrorAction SilentlyContinue)) {
        New-NetIPAddress -InterfaceAlias $Scheda -IPAddress $Indirizzo -PrefixLength $Prefisso | Out-Null
    }
    Set-DnsClientServerAddress -InterfaceAlias $Scheda -ResetServerAddresses
    Get-NetRoute -InterfaceAlias $Scheda -DestinationPrefix '0.0.0.0/0' -ErrorAction SilentlyContinue | Remove-NetRoute -Confirm:$false
    $dhcp = "$((Get-NetIPInterface -InterfaceAlias $Scheda -AddressFamily IPv4).Dhcp)"
    if ($dhcp -eq 'Disabled') { Write-Ok "IP statico $Indirizzo/$Prefisso, DHCP disattivato, nessun gateway né DNS." }
    else { Write-Warn "IP impostato, ma il DHCP risulta ancora '$dhcp'. Col cavo diretto funziona lo stesso." }
}

# --- 3. Collegamento e profilo di rete
Write-Step '3. Collegamento del cavo e profilo di rete'
$deadline = (Get-Date).AddSeconds($(if ($SoloVerifica) { 0 } else { 30 }))
do { $ad = Get-NetAdapter -Name $Scheda; if ($ad.Status -eq 'Up') { break }; Start-Sleep -Seconds 1 } while ((Get-Date) -lt $deadline)
if ($ad.Status -ne 'Up') {
    Write-Warn "Nessun collegamento sul cavo (stato: $($ad.Status))."
    Write-Info 'Controlla che il Pi sia acceso e il cavo inserito: con il link attivo i LED della porta si accendono.'
    Write-Info 'Se anche dopo l''autonegoziazione non c''è link, il problema è il cavo o una delle porte.'
} else {
    Write-Ok "Collegamento attivo a $($ad.LinkSpeed)."
    $prof = $null
    for ($i = 0; $i -lt 20 -and -not $prof; $i++) {
        $prof = Get-NetConnectionProfile -InterfaceAlias $Scheda -ErrorAction SilentlyContinue
        if (-not $prof) { Start-Sleep -Seconds 1 }
    }
    if (-not $prof) { Write-Warn 'Profilo di rete non ancora disponibile.' }
    elseif ("$($prof.NetworkCategory)" -eq 'Private') { Write-Ok 'Profilo di rete: Privata.' }
    elseif ($SoloVerifica) { Write-Warn "Profilo di rete: $($prof.NetworkCategory) (consigliato: Privata)." }
    else { Set-NetConnectionProfile -InterfaceAlias $Scheda -NetworkCategory Private; Write-Ok 'Profilo di rete impostato su Privata.' }
}

# --- 4. Riepilogo
Write-Step '4. Riepilogo'
$routes = @(Get-NetRoute -DestinationPrefix '0.0.0.0/0' -ErrorAction SilentlyContinue | ForEach-Object { $_.InterfaceAlias })
Write-Info "Rotta verso internet su: $($routes -join ', ')"
if ($routes -contains $Scheda) { Write-Warn "La scheda $Scheda ha una rotta di default: col cavo diretto non dovrebbe averla." }
if ($ad.Status -eq 'Up') {
    if (Test-Connection $IndirizzoPi -Count 2 -Quiet) { Write-Ok "Il Pi ($IndirizzoPi) risponde al ping." }
    else { Write-Warn "Il Pi ($IndirizzoPi) non risponde: controlla il profilo pc-diretto sul Pi (tools/rete-diretta.sh)." }
}

Stop-Transcript | Out-Null
Write-Host ''
Write-Host "Log salvato in $logPath"
