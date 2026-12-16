<#
.SYNOPSIS
  Test di accettazione dell'Iterazione 1 (ROADMAP step 1.7).

.DESCRIPTION
  1. avvia lo stack (mosquitto, influxdb, telegraf, grafana);
  2. esegue in sequenza gli scenari baseline, fan_fault e stress_test, ciascuno con
     RUN_ID = <prefix>-<scenario>, accelerato di SIM_SPEEDUP, fino alla durata dichiarata
     nel file YAML (duration_s), leggendo il tempo simulato raggiunto da InfluxDB;
  3. lancia pytest tests/integration nel container `tests`, che verifica i criteri
     di accettazione sui dati in InfluxDB;
  4. riporta i servizi alla configurazione di default.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File tools\run_acceptance.ps1
  powershell -ExecutionPolicy Bypass -File tools\run_acceptance.ps1 -Speedup 30
#>
param(
    [double]$Speedup = 20,
    [string]$Prefix = "acc-" + (Get-Date -Format "yyyyMMdd-HHmmss"),
    [string[]]$Scenarios = @("baseline", "fan_fault", "stress_test")
)

# NB: not "Stop": in Windows PowerShell 5.1 the progress lines that docker compose writes on
# stderr would become terminating NativeCommandError records. Exit codes are checked explicitly.
$ErrorActionPreference = "Continue"
Set-Location (Split-Path -Parent $PSScriptRoot)

function Invoke-Compose([string[]]$ComposeArgs) {
    & docker compose --progress quiet @ComposeArgs 2>$null | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "docker compose $($ComposeArgs -join ' ') failed (exit $LASTEXITCODE)" }
}

function Invoke-Flux([string]$Query) {
    # The query travels base64-encoded in the arguments, NOT on stdin: when run with
    # `powershell -File`, Windows PowerShell 5.1 prepends a UTF-8 BOM to text piped to native
    # programs, which Flux rejects ("invalid statement"). Base64 is plain ASCII: no encoding issue.
    $b64 = [Convert]::ToBase64String([System.Text.Encoding]::UTF8.GetBytes($Query))
    $cmd = "echo $b64 | base64 -d > /tmp/acc.flux && influx query --org thermoshift --token `"`$DOCKER_INFLUXDB_INIT_ADMIN_TOKEN`" -f /tmp/acc.flux --raw"
    $out = @(docker compose exec -T influxdb sh -c $cmd 2>&1)
    $errors = @($out | Where-Object { $_ -is [System.Management.Automation.ErrorRecord] -or "$_" -match '^Error:' })
    if ($errors) { Write-Host "   [influx] $($errors[0])" -ForegroundColor Yellow }
    $out | Where-Object { $_ -isnot [System.Management.Automation.ErrorRecord] } | ForEach-Object { "$_" } |
        Where-Object { $_ -notmatch '^#' -and $_ -notmatch '^Error:' -and $_.Trim() -ne '' }
}

function Get-SimTime([string]$RunId) {
    $q = "from(bucket: `"telemetry`") |> range(start: -2h) |> filter(fn: (r) => r.run_id == `"$RunId`" and r._measurement == `"facility`" and r._field == `"sim_time`") |> last() |> keep(columns: [`"_value`"])"
    $lines = @(Invoke-Flux $q)
    if ($lines.Count -lt 2) { return 0.0 }
    return [double](($lines[-1] -split ',')[-1])
}

function Get-Duration([string]$Scenario) {
    $m = Select-String -Path "config/scenarios/$Scenario.yaml" -Pattern '^duration_s:\s*([0-9.]+)'
    if (-not $m) { throw "duration_s missing in config/scenarios/$Scenario.yaml" }
    return [double]$m.Matches[0].Groups[1].Value
}

Write-Host "== ThermoShift DC - acceptance test Iterazione 1 | prefix=$Prefix speedup=${Speedup}x" -ForegroundColor Cyan
Invoke-Compose @("up", "-d", "mosquitto", "influxdb", "telegraf", "grafana")

$exitCode = 1
try {
    foreach ($scenario in $Scenarios) {
        $duration = Get-Duration $scenario
        $runId = "$Prefix-$scenario"
        $env:RUN_ID = $runId; $env:SCENARIO = $scenario; $env:SIM_SPEEDUP = "$Speedup"
        Write-Host "-- $scenario : run_id=$runId, $duration s simulati (~$([math]::Ceiling($duration / $Speedup)) s reali)"
        Invoke-Compose @("up", "-d", "--force-recreate", "sim-datacenter", "sim-uncertainty", "master-ap")

        $deadline = (Get-Date).AddSeconds($duration / $Speedup * 2 + 120)
        do {
            Start-Sleep -Seconds 10
            $t = Get-SimTime $runId
            Write-Host ("   sim_time = {0,6:N0} / {1} s" -f $t, $duration)
            if ((Get-Date) -gt $deadline) { throw "timeout: $scenario reached only $t s" }
        } while ($t -lt $duration)
    }

    Write-Host "-- verifica dei criteri di accettazione (pytest tests/integration)" -ForegroundColor Cyan
    & docker compose --progress quiet --profile test run --rm -e "ACCEPTANCE_RUN_PREFIX=$Prefix" tests pytest tests/integration -v -rA 2>$null
    $exitCode = $LASTEXITCODE
}
catch {
    Write-Host "ERRORE: $_" -ForegroundColor Red
    $exitCode = 2
}
finally {
    Remove-Item Env:RUN_ID, Env:SCENARIO, Env:SIM_SPEEDUP -ErrorAction SilentlyContinue
    Write-Host "-- ripristino della configurazione di default (baseline, tempo reale)"
    Invoke-Compose @("up", "-d", "--force-recreate", "sim-datacenter", "sim-uncertainty", "master-ap")
}

if ($exitCode -eq 0) { Write-Host "== ACCETTAZIONE SUPERATA (prefix $Prefix)" -ForegroundColor Green }
else { Write-Host "== ACCETTAZIONE FALLITA (exit code $exitCode)" -ForegroundColor Red }
exit $exitCode
