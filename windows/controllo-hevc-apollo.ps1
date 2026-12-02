<#
  Controlla che Apollo offra HEVC e, se manca, riavvia il servizio ApolloService.

  Perché serve: quando il PC va in sospensione il servizio di Apollo riavvia il programma.
  Se la ricerca degli encoder capita mentre lo schermo è spento, al risveglio Apollo ripiega
  sull'encoder software (solo H.264). Il Raspberry Pi decodifica solo HEVC, quindi lo stream
  non parte e lo schermo del Pi resta nero finché qualcuno non riavvia Apollo.

  Di solito lo avvia l'attività pianificata creata da installa-controllo-hevc.ps1 (come SYSTEM,
  al risveglio, all'avvio e ogni 30 minuti). A mano:
    powershell -NoProfile -ExecutionPolicy Bypass -File ".\controllo-hevc-apollo.ps1" -Prova
  Con -Prova controlla e scrive cosa farebbe, senza riavviare niente (non serve l'amministratore).

  Regole:
    - se Apollo offre HEVC (bit 0x100 di ServerCodecModeSupport) non fa niente;
    - se c'è uno stream in corso non riavvia mai;
    - se HEVC manca, o Apollo non risponde da 2 minuti, riavvia il servizio (al massimo 2 volte).
#>
param(
    [int]$Attesa = 20,
    [switch]$Prova
)

$ServiceName = 'ApolloService'
$Url         = 'http://localhost:47989/serverinfo'
$HevcBit     = 0x100

# --- Log accanto allo script (o in TEMP se la cartella non è scrivibile), tenuto corto
$logPath = Join-Path $PSScriptRoot 'controllo-hevc.log'
try { [IO.File]::AppendAllText($logPath, '') } catch { $logPath = Join-Path $env:TEMP 'controllo-hevc.log' }
function Write-Log([string]$Text) {
    $line = '{0}  {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Text
    Write-Host $line
    try {
        Add-Content -Path $logPath -Value $line -Encoding UTF8
        $all = @(Get-Content $logPath -Encoding UTF8)
        if ($all.Count -gt 500) { Set-Content -Path $logPath -Value $all[-400..-1] -Encoding UTF8 }
    } catch {}
}

function Get-ApolloInfo {
    try {
        $resp = Invoke-WebRequest -UseBasicParsing -Uri $Url -TimeoutSec 10
        $txt = if ($resp.Content -is [byte[]]) { [Text.Encoding]::UTF8.GetString($resp.Content) } else { $resp.Content }
        $r = ([xml]$txt).root
        return [pscustomobject]@{ Mode = [long]$r.ServerCodecModeSupport; State = "$($r.state)" }
    } catch { return $null }
}

function Test-Hevc($Info) { return ($Info -and (($Info.Mode -band $HevcBit) -ne 0)) }

$svc = Get-Service $ServiceName -ErrorAction SilentlyContinue
if (-not $svc) { Write-Log 'Apollo non è installato: niente da controllare.'; exit 0 }

Start-Sleep -Seconds $Attesa      # dopo il risveglio lo schermo ha bisogno di qualche secondo

# Apollo risponde solo dopo aver finito di cercare gli encoder: aspetto fino a 2 minuti
$info = $null
for ($i = 0; $i -lt 12 -and -not $info; $i++) {
    $info = Get-ApolloInfo
    if (-not $info) { Start-Sleep -Seconds 10 }
}

if (Test-Hevc $info) { Write-Log ('ok: Apollo offre HEVC (0x{0:X})' -f $info.Mode); exit 0 }
if ($info -and $info.State -match 'BUSY') { Write-Log 'HEVC assente ma c''è uno stream in corso: non riavvio.'; exit 0 }

$reason = if ($info) { 'HEVC assente (ServerCodecModeSupport 0x{0:X})' -f $info.Mode }
          else { "Apollo non risponde da 2 minuti (servizio: $((Get-Service $ServiceName).Status))" }

if ($Prova) { Write-Log "PROVA: $reason -> riavvierei $ServiceName."; exit 0 }

for ($n = 1; $n -le 2; $n++) {
    Write-Log "${reason}: riavvio $ServiceName (tentativo $n di 2)"
    try { Restart-Service $ServiceName -Force -ErrorAction Stop }
    catch { Write-Log "riavvio non riuscito: $($_.Exception.Message)" }
    for ($i = 0; $i -lt 24; $i++) {          # fino a 2 minuti per ripartire e trovare gli encoder
        Start-Sleep -Seconds 5
        $info = Get-ApolloInfo
        if (Test-Hevc $info) { Write-Log ('ok dopo il riavvio: Apollo offre HEVC (0x{0:X})' -f $info.Mode); exit 0 }
    }
    $reason = if ($info) { 'HEVC ancora assente (0x{0:X})' -f $info.Mode } else { 'Apollo ancora non risponde' }
    Start-Sleep -Seconds 30
}
Write-Log "ERRORE: $reason dopo 2 riavvii. Controlla C:\Program Files\Apollo\config\sunshine.log"
exit 1
