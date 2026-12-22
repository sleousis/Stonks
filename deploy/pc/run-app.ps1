# The Stonks app launcher for auto deploy (docs/deploy.md, "Local PC without
# Docker"; docs/design/auto-deploy.md section 12.4). The hidden task
# "Stonks app" runs it after the cutover.
#
# - Runs `stonks serve` from the release that current.json names, in a loop.
# - Exit code 75 is a drained restart: start again at once (after `hold`).
# - Any other non-zero code is a crash: start again with backoff.
# - Exit code 0 is a deliberate stop: the loop ends.
# - control\hold present (the deployer is swapping): wait, at most 30 min.
# - control\stop present (failed-down): wait without a limit.
# - retired-native next to the data folder (moved to Compose): wait.
# - control\launcher.json tells the deployer what the launcher is doing.
# Secrets are read from the env file into this process only, never printed.
# The keys come from bin\app-env.json "env_keys" (empty: every key in the
# file, as `load_dotenv` gave the app in the dev checkout), and keys removed
# from the file are cleared again on the next start.
# Files are written as UTF-8 without a BOM: Python reads them.
param(
    [string]$DeployHome = (Join-Path $env:LOCALAPPDATA 'StonksDeploy')
)
$ErrorActionPreference = 'Continue'
$control = Join-Path $DeployHome 'control'
$launcherFile = Join-Path $control 'launcher.json'
$holdFile = Join-Path $control 'hold'
$stopFile = Join-Path $control 'stop'
New-Item -ItemType Directory -Force -Path $control | Out-Null
$utf8 = New-Object System.Text.UTF8Encoding($false)
# The app writes app.log itself and rotates it by size, 10 files of 50 MB
# (STONKS_LOG_FILE, REQ-OPS-OBS-7). What it prints outside its log (a crash
# trace, db init) goes to app.log.console, cut at this size at each start
# with one older copy kept (review finding 23).
$maxLogBytes = 50MB

function Write-Text([string]$Path, [string]$Text) {
    [System.IO.File]::WriteAllText($Path, $Text, $utf8)
}

function Write-Launcher([string]$Phase, [string]$Sha, [int]$Count, $Code) {
    $data = [ordered]@{
        phase = $Phase; sha = $Sha; start_count = $Count; last_exit_code = $Code
        at = (Get-Date).ToUniversalTime().ToString('o')
    }
    $tmp = "$launcherFile.$PID.tmp"
    Write-Text $tmp ($data | ConvertTo-Json)
    Move-Item -Force -Path $tmp -Destination $launcherFile
}

function Limit-Log([string]$Log) {
    # No line older than 90 days either (REQ-QUAL-PRIV-5). The first dated
    # line says when the file was started, else the file itself.
    foreach ($file in @($Log, "$Log.1")) {
        if (-not (Test-Path $file)) { continue }
        $day = (Get-Item -LiteralPath $file).CreationTimeUtc.ToString('yyyy-MM-dd')
        foreach ($line in (Get-Content -LiteralPath $file -TotalCount 200)) {
            if ($line -match '"timestamp": ?"(\d{4}-\d{2}-\d{2})') { $day = $Matches[1]; break }
        }
        $limit = (Get-Date).ToUniversalTime().AddDays(-90).ToString('yyyy-MM-dd')
        if ([string]::CompareOrdinal($day, $limit) -lt 0) { Remove-Item -Force -LiteralPath $file }
    }
    if ((Test-Path $Log) -and ((Get-Item $Log).Length -gt $maxLogBytes)) {
        Move-Item -Force -Path $Log -Destination "$Log.1"
    }
}

function Write-AppLog([string]$Log, [string]$Text) {
    [System.IO.File]::AppendAllText($Log, ("==== {0:u} {1}`r`n" -f (Get-Date).ToUniversalTime(), $Text), $utf8)
}

$script:imported = @()
function Import-EnvFile([string]$Path, $Allowed) {
    # KEY=VALUE lines into this process; values are never written out.
    foreach ($name in $script:imported) {
        [Environment]::SetEnvironmentVariable($name, $null, 'Process')
    }
    $script:imported = @()
    foreach ($line in [System.IO.File]::ReadAllLines($Path, $utf8)) {
        if ($line -match '^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$') {
            $name = $Matches[1]
            if ($Allowed -and $Allowed.Count -gt 0 -and -not ($Allowed -contains $name)) { continue }
            $value = $Matches[2]
            if ($value.Length -ge 2 -and (($value.StartsWith('"') -and $value.EndsWith('"')) -or ($value.StartsWith("'") -and $value.EndsWith("'")))) {
                $value = $value.Substring(1, $value.Length - 2)
            }
            [Environment]::SetEnvironmentVariable($name, $value, 'Process')
            $script:imported += $name
        }
    }
}

$count = 0
if (Test-Path $launcherFile) {
    try { $count = [int](Get-Content -Raw $launcherFile | ConvertFrom-Json).start_count } catch { $count = 0 }
}
$backoff = 5
while ($true) {
    $current = $null
    try { $current = Get-Content -Raw (Join-Path $DeployHome 'current.json') | ConvertFrom-Json } catch { }
    $sha = if ($current) { [string]$current.sha } else { '' }

    while (Test-Path $stopFile) {
        Write-Launcher 'waiting_stop' $sha $count $null
        Start-Sleep -Seconds 15
    }
    $holdSince = Get-Date
    while (Test-Path $holdFile) {
        if (((Get-Date) - $holdSince).TotalMinutes -ge 30) { break }
        Write-Launcher 'waiting_hold' $sha $count $null
        Start-Sleep -Seconds 2
    }
    # Read the pointer again: the deployer switched it while we waited.
    try { $current = Get-Content -Raw (Join-Path $DeployHome 'current.json') | ConvertFrom-Json } catch { $current = $null }
    $appEnv = $null
    try { $appEnv = Get-Content -Raw (Join-Path $DeployHome 'bin\app-env.json') | ConvertFrom-Json } catch { }
    if (-not $current -or -not $appEnv) {
        Start-Sleep -Seconds 30
        continue
    }
    $sha = [string]$current.sha
    # The data moved to Docker Compose (docs/runbooks/pc-compose-cutover.md):
    # a second app on the old copy would run every job twice. Wait until the
    # marker next to the data folder is gone.
    $dataDir = [string]$appEnv.env.STONKS_DATA_DIR
    if ($dataDir -and (Test-Path (Join-Path (Split-Path -Parent $dataDir) 'control\retired-native'))) {
        Write-Launcher 'waiting_stop' $sha $count $null
        Start-Sleep -Seconds 15
        continue
    }
    $log = [string]$appEnv.log
    $consoleLog = "$log.console"
    Limit-Log $consoleLog
    $allowed = @()
    if ($appEnv.env_keys) { $allowed = @($appEnv.env_keys) }
    if (Test-Path $appEnv.env_file) { Import-EnvFile $appEnv.env_file $allowed }
    foreach ($p in $appEnv.env.PSObject.Properties) {
        [Environment]::SetEnvironmentVariable($p.Name, [string]$p.Value, 'Process')
    }
    $env:STONKS_LOG_FILE = $log
    $env:STONKS_RELEASE_SHA = $sha
    $env:STONKS_RELEASE_DIR = [string]$current.path
    $env:STONKS_DEPLOY_HOME = $DeployHome
    if ($current.await_release) {
        $env:STONKS_DEPLOY_AWAIT_RELEASE = [string]$current.await_release
    } else {
        Remove-Item Env:STONKS_DEPLOY_AWAIT_RELEASE -ErrorAction SilentlyContinue
    }
    $exe = Join-Path $current.path '.venv\Scripts\stonks.exe'
    Set-Location -Path $current.path
    $count += 1
    $started = Get-Date

    Write-Launcher 'db_init' $sha $count $null
    Write-AppLog $log "start $sha (db init)"
    & $exe db init 2>&1 | Out-File -FilePath $consoleLog -Append -Encoding utf8
    $code = $LASTEXITCODE
    if ($code -eq 0) {
        Write-Launcher 'serving' $sha $count $null
        Write-AppLog $log "serve $sha on $($appEnv.host):$($appEnv.port)"
        & $exe serve --host $appEnv.host --port $appEnv.port 2>&1 | Out-File -FilePath $consoleLog -Append -Encoding utf8
        $code = $LASTEXITCODE
    }
    Write-AppLog $log "exit $code"
    Write-Launcher 'exited' $sha $count $code
    if ($code -eq 75) { $backoff = 5; continue }
    if ($code -eq 0) { exit 0 }
    if (((Get-Date) - $started).TotalMinutes -ge 10) { $backoff = 5 }
    Write-Launcher 'backoff' $sha $count $code
    Start-Sleep -Seconds $backoff
    $backoff = [Math]::Min($backoff * 2, 300)
}
