<#
  Sceglie la GPU che Apollo usa per creare il monitor virtuale e codificare lo stream.

    -Gpu nvidia   Adapter Name = GPU NVIDIA  (encoder atteso hevc_nvenc)
    -Gpu intel    Adapter Name = GPU Intel   (encoder atteso hevc_qsv)
    -Gpu auto     Adapter Name vuoto: scelta automatica, come dopo l'installazione
    -Headless     attiva anche la Headless Mode (senza questo switch viene disattivata)

  Fa un backup di sunshine.conf, riavvia il servizio di Apollo e mostra l'encoder trovato.
  Uso (chiede da solo l'UAC):
    powershell -NoProfile -ExecutionPolicy Bypass -File ".\imposta-gpu-apollo.ps1" -Gpu nvidia
#>
param(
    [ValidateSet('nvidia', 'intel', 'auto')][string]$Gpu = 'nvidia',
    [switch]$Headless,
    [switch]$Elevato
)

$ErrorActionPreference = 'Stop'
$ServiceName = 'ApolloService'

function Stop-Script([string]$Text) {
    Write-Host ''; Write-Host "ERRORE: $Text" -ForegroundColor Red
    exit 1
}

# --- Permessi di amministratore
$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin) {
    if ($Elevato) { Stop-Script 'Non è stato possibile ottenere i permessi di amministratore.' }
    $argList = "-NoProfile -ExecutionPolicy Bypass -NoExit -File `"$PSCommandPath`" -Gpu $Gpu -Elevato"
    if ($Headless) { $argList += ' -Headless' }
    Start-Process powershell -Verb RunAs -ArgumentList $argList
    exit
}

# --- Percorsi di Apollo ricavati dal servizio
$svcInfo = Get-CimInstance Win32_Service -Filter "Name='$ServiceName'"
if (-not $svcInfo) { Stop-Script 'Servizio Apollo non trovato: Apollo non è installato.' }
$root  = Split-Path (Split-Path $svcInfo.PathName.Trim('"') -Parent) -Parent
$conf  = Join-Path $root 'config\sunshine.conf'
$apLog = Join-Path $root 'config\sunshine.log'

# --- Nome della GPU scelta
$adapter = ''
if ($Gpu -ne 'auto') {
    $pattern = @{ nvidia = 'NVIDIA'; intel = 'Intel' }[$Gpu]
    $adapter = Get-CimInstance Win32_VideoController |
        Where-Object { $_.PNPDeviceID -like 'PCI*' -and $_.Name -match $pattern } |
        Select-Object -First 1 -ExpandProperty Name
    if (-not $adapter) { Stop-Script "Nessuna GPU $pattern trovata su questo PC." }
}

# --- Modifica di sunshine.conf (con backup)
function Set-ConfValue([System.Collections.Generic.List[string]]$List, [string]$Key, [string]$Value) {
    $idx = -1
    for ($i = $List.Count - 1; $i -ge 0; $i--) {
        if ($List[$i] -match "^\s*$Key\s*=") {
            if ($idx -lt 0) { $idx = $i } else { $List.RemoveAt($i); $idx-- }
        }
    }
    if ([string]::IsNullOrEmpty($Value)) { if ($idx -ge 0) { $List.RemoveAt($idx) } }
    elseif ($idx -ge 0) { $List[$idx] = "$Key = $Value" }
    else { $List.Add("$Key = $Value") }
}

$lines = New-Object System.Collections.Generic.List[string]
if (Test-Path $conf) {
    foreach ($l in [IO.File]::ReadAllLines($conf)) { $lines.Add($l) }
    $backup = "$conf.bak-$(Get-Date -Format 'yyyyMMdd-HHmmss')"
    Copy-Item $conf $backup
    Write-Host "Backup: $backup"
}
Set-ConfValue $lines 'adapter_name' $adapter
$headlessValue = ''
if ($Headless) { $headlessValue = 'enabled' }
Set-ConfValue $lines 'headless_mode' $headlessValue
[IO.File]::WriteAllLines($conf, $lines.ToArray(), (New-Object Text.UTF8Encoding($false)))

Write-Host ''
Write-Host '== Nuovo sunshine.conf' -ForegroundColor Cyan
$lines | ForEach-Object { Write-Host "   $_" }

# --- Riavvio del servizio e lettura del nuovo log
Write-Host ''
Write-Host '== Riavvio di Apollo' -ForegroundColor Cyan
$t0 = Get-Date
Restart-Service $ServiceName -Force
$content = $null
$deadline = (Get-Date).AddSeconds(90)
while ((Get-Date) -lt $deadline) {
    Start-Sleep -Seconds 2
    if (-not (Test-Path $apLog)) { continue }
    $first = Get-Content $apLog -TotalCount 1 -ErrorAction SilentlyContinue
    if ($first -notmatch '^\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})') { continue }
    $start = [datetime]::ParseExact($Matches[1], 'yyyy-MM-dd HH:mm:ss', $null)
    if ($start -lt $t0.AddSeconds(-2)) { continue }
    $content = @(Get-Content $apLog -ErrorAction SilentlyContinue)
    if ($content | Select-String 'Configuration UI available') { break }
}

Write-Host "Servizio: $((Get-Service $ServiceName).Status)"
if (-not $content) { Stop-Script "Il log di Apollo non si è aggiornato entro 90 secondi ($apLog)." }
$content | Select-String 'adapter_name|headless_mode|temporary virtual display|Found H.264 encoder|Found HEVC encoder|Fatal' |
    ForEach-Object { Write-Host "   $($_.Line)" }

$hevc = $content | Select-String 'Found HEVC encoder' | Select-Object -Last 1
$expected = @{ nvidia = 'hevc_nvenc'; intel = 'hevc_qsv'; auto = '' }[$Gpu]
Write-Host ''
if (-not $hevc) {
    Write-Host 'Nessun encoder HEVC trovato. Per tornare alla configurazione automatica:' -ForegroundColor Red
    Write-Host '   powershell -NoProfile -ExecutionPolicy Bypass -File ".\imposta-gpu-apollo.ps1" -Gpu auto'
} elseif ($expected -and $hevc.Line -notmatch $expected) {
    Write-Host "Encoder trovato diverso da quello atteso ($expected)." -ForegroundColor Yellow
} else {
    Write-Host 'Fatto. Riavvia lo stream dal Pi per usare la nuova GPU.' -ForegroundColor Green
}
