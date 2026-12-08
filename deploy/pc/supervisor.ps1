# Keeps the Stonks deployer running (docs/design/auto-deploy.md section 9).
# The hidden task "Stonks deployer" starts it at sign-in and every 5 minutes
# ("do not start a new instance"). It changes only through install.ps1.
#
# - Runs `python -m stonks.autodeploy run` from the copy deployer.json names.
# - Exit code 3: a self-update; start the new copy at once.
# - Exit code 0: stopped on purpose.
# - Exit code 4: another deployer already runs; wait and look again (not a
#   crash).
# - A crash: start again with backoff. 3 crashes in 10 minutes put the
#   previous deployer.json back (when there is one) and queue an alert.
# Files are written as UTF-8 without a BOM (Python reads them); the log is
# cut at 50 MB with one older copy kept.
param(
    [string]$DeployHome = (Join-Path $env:LOCALAPPDATA 'StonksDeploy')
)
$ErrorActionPreference = 'Continue'
$logs = Join-Path $DeployHome 'logs'
New-Item -ItemType Directory -Force -Path $logs | Out-Null
$log = Join-Path $logs 'deployer.log'
$pointerFile = Join-Path $DeployHome 'deployer.json'
$utf8 = New-Object System.Text.UTF8Encoding($false)

function Write-Text([string]$Path, [string]$Text) {
    [System.IO.File]::WriteAllText($Path, $Text, $utf8)
}

function Limit-Log([string]$Path) {
    if ((Test-Path $Path) -and ((Get-Item $Path).Length -gt 50MB)) {
        Move-Item -Force -Path $Path -Destination "$Path.1"
    }
}

function Write-SupLog([string]$Text) {
    $path = Join-Path $logs 'supervisor.log'
    Limit-Log $path
    [System.IO.File]::AppendAllText($path, ("{0:u} {1}`r`n" -f (Get-Date).ToUniversalTime(), $Text), $utf8)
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
    Limit-Log $log
    & $python -m stonks.autodeploy --home $DeployHome run *>> $log
    $code = $LASTEXITCODE
    if ($code -eq 4) {
        Write-SupLog "another deployer runs; looking again in 60 s"
        Start-Sleep -Seconds 60
        continue
    }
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
        Write-Text "$pointerFile.tmp" ($back | ConvertTo-Json)
        Move-Item -Force -Path "$pointerFile.tmp" -Destination $pointerFile
        $outbox = Join-Path $DeployHome 'outbox'
        New-Item -ItemType Directory -Force -Path $outbox | Out-Null
        $notice = [ordered]@{
            deploy_id = "fallback-$($now.ToUniversalTime().ToString('yyyyMMddHHmmss'))"
            kind = 'deployer_fallback'; sha = $pointer.sha; critical = $true
            reason = "it crashed 3 times in 10 minutes"
            text = "The new deployer ($($pointer.sha.Substring(0,7))) crashed 3 times in 10 minutes. The previous one was put back."
        }
        Write-Text (Join-Path $outbox "$($notice.deploy_id).json") ($notice | ConvertTo-Json)
        Write-SupLog "fell back to deployer $($pointer.previous.sha)"
        $crashes.Clear()
        continue
    }
    Start-Sleep -Seconds $delays[[Math]::Min($recent.Count - 1, $delays.Count - 1)]
}
