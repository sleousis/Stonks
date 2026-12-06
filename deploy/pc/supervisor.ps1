# Keeps the Stonks deployer running (docs/design/auto-deploy.md section 9).
# The hidden task "Stonks deployer" starts it at sign-in and every 5 minutes
# ("do not start a new instance"). It changes only through install.ps1.
#
# - Runs `python -m stonks.autodeploy run` from the copy deployer.json names.
# - Exit code 3: a self-update; start the new copy at once.
# - Exit code 0: stopped on purpose.
# - A crash: start again with backoff. 3 crashes in 10 minutes put the
#   previous deployer.json back (when there is one) and queue an alert.
param(
    [string]$DeployHome = (Join-Path $env:LOCALAPPDATA 'StonksDeploy')
)
$ErrorActionPreference = 'Continue'
$logs = Join-Path $DeployHome 'logs'
New-Item -ItemType Directory -Force -Path $logs | Out-Null
$log = Join-Path $logs 'deployer.log'
$pointerFile = Join-Path $DeployHome 'deployer.json'

function Write-SupLog([string]$Text) {
    Add-Content -Encoding utf8 -Path (Join-Path $logs 'supervisor.log') -Value ("{0:u} {1}" -f (Get-Date).ToUniversalTime(), $Text)
}

$crashes = New-Object System.Collections.Generic.List[datetime]
$delays = @(5, 10, 30, 60)
while ($true) {
    $pointer = $null
    try { $pointer = Get-Content -Raw $pointerFile | ConvertFrom-Json } catch { }
    if (-not $pointer) {
        Write-SupLog "no deployer.json; run install.ps1"
        Start-Sleep -Seconds 60
        continue
    }
    $python = Join-Path $pointer.path '.venv\Scripts\python.exe'
    Set-Location -Path $pointer.path
    & $python -m stonks.autodeploy --home $DeployHome run *>> $log
    $code = $LASTEXITCODE
    if ($code -eq 3) {
        Write-SupLog "self-update to $((Get-Content -Raw $pointerFile | ConvertFrom-Json).sha)"
        $crashes.Clear()
        continue
    }
    if ($code -eq 0) { Write-SupLog "deployer stopped"; exit 0 }
    $now = Get-Date
    $crashes.Add($now)
    $recent = @($crashes | Where-Object { ($now - $_).TotalMinutes -le 10 })
    Write-SupLog "deployer exited with $code ($($recent.Count) crashes in 10 min)"
    if ($recent.Count -ge 3 -and $pointer.previous) {
        $back = [ordered]@{ sha = $pointer.previous.sha; path = $pointer.previous.path; previous = $null }
        $back | ConvertTo-Json | Set-Content -Encoding utf8 -Path "$pointerFile.tmp"
        Move-Item -Force -Path "$pointerFile.tmp" -Destination $pointerFile
        $outbox = Join-Path $DeployHome 'outbox'
        New-Item -ItemType Directory -Force -Path $outbox | Out-Null
        $notice = [ordered]@{
            deploy_id = "fallback-$($now.ToUniversalTime().ToString('yyyyMMddHHmmss'))"
            kind = 'deployer_fallback'; sha = $pointer.sha; critical = $true
            reason = "it crashed 3 times in 10 minutes"
            text = "The new deployer ($($pointer.sha.Substring(0,7))) crashed 3 times in 10 minutes. The previous one was put back."
        }
        $notice | ConvertTo-Json | Set-Content -Encoding utf8 -Path (Join-Path $outbox "$($notice.deploy_id).json")
        Write-SupLog "fell back to deployer $($pointer.previous.sha)"
        $crashes.Clear()
        continue
    }
    Start-Sleep -Seconds $delays[[Math]::Min($recent.Count - 1, $delays.Count - 1)]
}
