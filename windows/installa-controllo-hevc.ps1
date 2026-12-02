<#
  Installa (o rimuove) il controllo automatico di HEVC per Apollo: un'attività pianificata
  di Windows che esegue controllo-hevc-apollo.ps1 come SYSTEM
    - al risveglio dalla sospensione,
    - all'avvio del PC (dopo 1 minuto),
    - ogni 30 minuti.
  Il controllo riavvia ApolloService solo se Apollo non offre HEVC e non c'è uno stream in corso.

  Uso (in un PowerShell qualsiasi, lo script chiede da solo l'UAC):
    powershell -NoProfile -ExecutionPolicy Bypass -File ".\installa-controllo-hevc.ps1"
    powershell -NoProfile -ExecutionPolicy Bypass -File ".\installa-controllo-hevc.ps1" -Disinstalla

  Lo script di controllo viene copiato in "C:\Program Files\ApolloHevcCheck", una cartella
  modificabile solo dagli amministratori: un'attività che gira come SYSTEM non deve mai
  eseguire file che un utente normale può cambiare. Il log è in quella stessa cartella
  (controllo-hevc.log), leggibile da tutti.
#>
param(
    [switch]$Disinstalla,
    [switch]$Elevato
)

$ErrorActionPreference = 'Stop'
$TaskName = 'Apollo - controllo HEVC'
$Dir      = Join-Path $env:ProgramFiles 'ApolloHevcCheck'
$Script   = Join-Path $Dir 'controllo-hevc-apollo.ps1'
$LogPath  = Join-Path $Dir 'controllo-hevc.log'

$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin) {
    if ($Elevato) { Write-Host 'ERRORE: non è stato possibile ottenere i permessi di amministratore.' -ForegroundColor Red; exit 1 }
    $argList = "-NoProfile -ExecutionPolicy Bypass -NoExit -File `"$PSCommandPath`" -Elevato"
    if ($Disinstalla) { $argList += ' -Disinstalla' }
    Start-Process powershell -Verb RunAs -ArgumentList $argList
    exit
}

if ($Disinstalla) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
    Remove-Item $Dir -Recurse -Force -ErrorAction SilentlyContinue
    Write-Host "Controllo HEVC rimosso (attività '$TaskName' e cartella $Dir)." -ForegroundColor Green
    exit 0
}

if (-not (Get-Service ApolloService -ErrorAction SilentlyContinue)) {
    Write-Host 'ERRORE: Apollo non è installato su questo PC.' -ForegroundColor Red; exit 1
}
$source = Join-Path $PSScriptRoot 'controllo-hevc-apollo.ps1'
if (-not (Test-Path $source)) { Write-Host "ERRORE: manca $source" -ForegroundColor Red; exit 1 }

# --- Cartella protetta: SYSTEM e amministratori in scrittura, gli altri solo lettura
New-Item -ItemType Directory -Force -Path $Dir | Out-Null
& icacls.exe $Dir /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' '*S-1-5-32-545:(OI)(CI)RX' | Out-Null
Copy-Item $source $Script -Force
Write-Host "Script copiato in $Script"

# --- Attività pianificata
$action = New-ScheduledTaskAction -Execute 'powershell.exe' `
    -Argument "-NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$Script`""

$atBoot = New-ScheduledTaskTrigger -AtStartup
$atBoot.Delay = 'PT1M'

$eventClass = Get-CimClass -Namespace 'Root/Microsoft/Windows/TaskScheduler' -ClassName 'MSFT_TaskEventTrigger'
$onWake = New-CimInstance -CimClass $eventClass -ClientOnly
$onWake.Enabled = $true
$onWake.Subscription = @'
<QueryList><Query Id="0" Path="System"><Select Path="System">*[System[(Provider[@Name='Microsoft-Windows-Power-Troubleshooter'] and EventID=1) or (Provider[@Name='Microsoft-Windows-Kernel-Power'] and (EventID=107 or EventID=507))]]</Select></Query></QueryList>
'@

$every30 = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(5) -RepetitionInterval (New-TimeSpan -Minutes 30)

$principal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
$settings  = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
                -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 15)

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger @($atBoot, $onWake, $every30) `
    -Principal $principal -Settings $settings -Force `
    -Description 'Riavvia ApolloService se Apollo non offre HEVC (es. dopo una sospensione). Vedi controllo-hevc.log.' | Out-Null
Write-Host "Attività pianificata '$TaskName' registrata (avvio, risveglio, ogni 30 minuti)." -ForegroundColor Green

# --- Prima esecuzione di prova
$before = if (Test-Path $LogPath) { @(Get-Content $LogPath).Count } else { 0 }
Start-ScheduledTask -TaskName $TaskName
Write-Host 'Prima esecuzione in corso (circa 30 secondi)...'
$deadline = (Get-Date).AddSeconds(90)
do { Start-Sleep -Seconds 3; $now = if (Test-Path $LogPath) { @(Get-Content $LogPath).Count } else { 0 } }
while ($now -le $before -and (Get-Date) -lt $deadline)
if ($now -gt $before) {
    Write-Host 'Esito:' -ForegroundColor Cyan
    Get-Content $LogPath | Select-Object -Last ($now - $before) | ForEach-Object { Write-Host "   $_" }
} else {
    Write-Host "Nessuna riga nel log entro 90 secondi: controlla l'attività in Utilità di pianificazione." -ForegroundColor Yellow
}
