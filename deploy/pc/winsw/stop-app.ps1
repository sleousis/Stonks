# Stops the Stonks Windows service through the app's drain (REQ-OPS-DEP-26,
# docs/design/auto-deploy.md section 12). WinSW runs it on Stop-Service and
# waits for it and for service-host.ps1 without a time limit.
#
# 1. Marks the stop (service folder 'stopping') and holds the launcher
#    (control\hold in the deploy home), so it does not start the app again.
# 2. Asks the app to drain: running work reaches a safe point, new work is
#    held. A refused or expired drain is asked again a minute later; work is
#    never cut off. An app without the drain API (an older release) is
#    stopped the way the scheduled task was.
# 3. Once drained, asks the app to exit and waits for its port to free.
# The token is the deploy token (STONKS_DEPLOY_TOKEN), else the admin API
# token (STONKS_API_TOKEN), read from the env file and never printed.
# WinSW appends the main arguments to these; they are ignored ($args).
$ErrorActionPreference = 'Continue'
. (Join-Path $PSScriptRoot 'common.ps1')
$cfg = $ServiceConfig
$port = [int]$cfg.port
$base = "http://127.0.0.1:$port"
$retrySeconds = [int]$(if ($cfg.drain_retry_seconds) { $cfg.drain_retry_seconds } else { 60 })

Set-Content -Encoding utf8 -LiteralPath $StoppingFile -Value (Get-Date).ToUniversalTime().ToString('o')
if (-not (Test-Path -LiteralPath $HoldFile)) {
    New-Item -ItemType Directory -Force -Path $ControlDir | Out-Null
    Set-Content -Encoding utf8 -LiteralPath $HoldFile -Value $ServiceHoldText
}
if (-not (Test-AppPort $port)) {
    Write-ServiceLog 'the app is not running'
    exit 0
}

$token = Get-EnvFileValue $cfg.env_file @('STONKS_DEPLOY_TOKEN', 'STONKS_API_TOKEN')
$headers = @{}
if ($token) { $headers['Authorization'] = "Bearer $token" }
$body = @{
    origin = 'service'
    reason = 'Windows service stop'
    deadline_s = [int]$(if ($cfg.drain_deadline_s) { $cfg.drain_deadline_s } else { 600 })
    expiry_s = [int]$(if ($cfg.drain_expiry_s) { $cfg.drain_expiry_s } else { 900 })
} | ConvertTo-Json

function Get-StatusCode($ErrorRecord) {
    try { return [int]$ErrorRecord.Exception.Response.StatusCode } catch { return 0 }
}

function Stop-WithoutDrain {
    # An older release has no drain: end the app as Stop-ScheduledTask did.
    Write-ServiceLog 'this release has no drain API; stopping the app process'
    if ($env:OS -eq 'Windows_NT') {
        $owners = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue |
            Select-Object -ExpandProperty OwningProcess -Unique
        foreach ($owner in $owners) { & taskkill.exe /PID $owner /T /F | Out-Null }
    }
}

$exited = $false
while (-not $exited) {
    try {
        Invoke-RestMethod -Method Post -Uri "$base/api/ops/drain" -Headers $headers `
            -ContentType 'application/json' -Body $body -TimeoutSec 30 | Out-Null
    } catch {
        $status = Get-StatusCode $_
        if ($status -eq 404) { Stop-WithoutDrain; break }
        if (-not (Test-AppPort $port)) { Write-ServiceLog 'the app stopped'; break }
        Write-ServiceLog "the drain was refused ($status): $($_.ErrorDetails.Message); asking again in $retrySeconds s"
        Start-Sleep -Seconds $retrySeconds
        continue
    }
    Write-ServiceLog 'draining'
    while ($true) {
        try {
            $drain = Invoke-RestMethod -Method Get -Uri "$base/api/ops/drain" -Headers $headers -TimeoutSec 30
        } catch {
            if (-not (Test-AppPort $port)) { $exited = $true; break }
            Start-Sleep -Seconds 2
            continue
        }
        if ($drain.state -eq 'drained') {
            Write-ServiceLog 'drained; asking the app to exit'
            try {
                Invoke-RestMethod -Method Post -Uri "$base/api/ops/drain/exit" -Headers $headers `
                    -ContentType 'application/json' -Body '{}' -TimeoutSec 30 | Out-Null
            } catch {
                Write-ServiceLog "the exit request ended early: $($_.Exception.Message)"
            }
            $exited = $true
            break
        }
        if ($drain.state -ne 'draining') {
            Write-ServiceLog "the drain ended as $($drain.state); asking again in $retrySeconds s"
            Start-Sleep -Seconds $retrySeconds
            break
        }
        Start-Sleep -Seconds 2
    }
}

$waited = 0
while (Test-AppPort $port) {
    if ($waited % 30 -eq 0 -and $waited -gt 0) { Write-ServiceLog "waiting for the app to exit ($waited s)" }
    Start-Sleep -Seconds 1
    $waited += 1
}
Write-ServiceLog 'the app exited'
exit 0
