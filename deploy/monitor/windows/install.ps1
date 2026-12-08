#Requires -Version 5.1
<#
.SYNOPSIS
    Installs stonks-monitor outside the repo and outside the Stonks app, with
    no admin rights and no visible window (docs/monitoring.md).

.DESCRIPTION
    The monitor watches the host, the GPU, the WSL VM, the containers and the
    auto deployer, and serves a token-protected board on 127.0.0.1:8096 for
    the status page. It must outlive the app, so it never runs from the app's
    release folder:

      1. A small venv in <InstallDir>\venv from requirements.txt (pinned, no
         app libraries), built with uv.
      2. A copy of src\stonks\platform_monitor in <InstallDir>\app, swapped
         in only after its settings check passes.
      3. config\monitor.toml from monitor.example.toml the first time (never
         overwritten), pointing env_file at the main checkout's .env.
      4. The hidden task 'Stonks monitor': pythonw.exe (no console at all),
         current user, Limited; at startup when Windows allows it without
         admin rights, else at sign-in, like 'Stonks status'.

    It never touches the Stonks app, its task, its data folder, Gatus or
    Tailscale, never prompts, and never prints a secret. With -NewToken it
    adds STONKS_MONITOR_TOKEN to the .env when that key is missing (the
    value is not shown; Gatus reads the same key).

    Layout (default %LOCALAPPDATA%\StonksMonitor):
      venv\                 Python with psutil, pydantic, nvidia-ml-py
      app\stonks\...        the monitor package
      config\monitor.toml   settings (no secrets)
      data\history.sqlite   7 days of samples
      logs\monitor.log      JSON lines, 5 MB x 3

.PARAMETER DryRun
    Build the venv and the app copy, check the settings and print one
    reading, then stop: no task is registered or started. Use it with a
    scratch -InstallDir to test the install.

.PARAMETER Remove
    Stop and unregister the task. Files stay; delete the folder by hand.

.EXAMPLE
    pwsh -NoProfile -File deploy\monitor\windows\install.ps1 -NewToken
    pwsh -NoProfile -File deploy\monitor\windows\install.ps1 -DryRun -InstallDir $env:TEMP\monitor-test
    pwsh -NoProfile -File deploy\monitor\windows\install.ps1 -Remove
#>
[CmdletBinding()]
param(
    [string]$InstallDir = (Join-Path $env:LOCALAPPDATA 'StonksMonitor'),
    [string]$EnvFile = '',
    [string]$Python = '3.13',
    [switch]$NewToken,
    [switch]$DryRun,
    [switch]$NoStart,
    [switch]$Remove
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$ProgressPreference = 'SilentlyContinue'

$TaskName = 'Stonks monitor'
$Port = 8096
$Here = $PSScriptRoot
$Repo = (Resolve-Path (Join-Path $Here '..\..\..')).Path

function Write-Step { param([string]$Text) Write-Host "==> $Text" -ForegroundColor Cyan }

function Get-MainCheckout {
    # The main checkout holds .env, even when this runs from a worktree.
    $git = Get-Command git.exe -ErrorAction SilentlyContinue
    if ($git) {
        $common = & $git.Source -C $Here rev-parse --path-format=absolute --git-common-dir 2>$null
        if ($LASTEXITCODE -eq 0 -and $common) { return (Split-Path -Parent $common.Trim()) }
    }
    return $Repo
}

function Stop-Monitor {
    $existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if ($existing -and $existing.State -eq 'Running') {
        Write-Step "Stopping '$TaskName'"
        Stop-ScheduledTask -TaskName $TaskName
    }
    # Only this install's own monitor: the venv's pythonw is a launcher that
    # starts the real interpreter as a child, so match the command line.
    $toml = (Join-Path $InstallDir 'config\monitor.toml')
    Get-CimInstance Win32_Process -Filter "Name LIKE 'python%'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -like '*stonks.platform_monitor serve*' -and $_.CommandLine -like "*$toml*" } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Start-Sleep -Milliseconds 500
}

if ($env:OS -ne 'Windows_NT') { throw 'This installer is for Windows. On Linux run the compose monitoring profile.' }

if ($Remove) {
    Stop-Monitor
    if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
        Write-Host "Task '$TaskName' removed. Files stay in $InstallDir."
    } else {
        Write-Host "No task '$TaskName' to remove."
    }
    exit 0
}

if (-not $EnvFile) { $EnvFile = Join-Path (Get-MainCheckout) '.env' }
$uv = Get-Command uv.exe -ErrorAction SilentlyContinue
if (-not $uv) { throw 'uv is needed to build the monitor venv (pipx install uv).' }

$Venv = Join-Path $InstallDir 'venv'
$App = Join-Path $InstallDir 'app'
$Config = Join-Path $InstallDir 'config'
foreach ($d in @($InstallDir, $Config, (Join-Path $InstallDir 'data'), (Join-Path $InstallDir 'logs'))) {
    New-Item -ItemType Directory -Force -Path $d | Out-Null
}

# --- Token (never printed) --------------------------------------------------
if ($NewToken) {
    $present = (Test-Path -LiteralPath $EnvFile) -and
        (Select-String -LiteralPath $EnvFile -Pattern '^\s*(export\s+)?STONKS_MONITOR_TOKEN\s*=' -Quiet)
    if ($present) {
        Write-Host 'STONKS_MONITOR_TOKEN is already in the env file; left as it is.'
    } elseif ($DryRun) {
        Write-Host 'Dry run: the token would be added to the env file.'
    } else {
        $bytes = New-Object byte[] 36
        [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
        $token = [Convert]::ToBase64String($bytes).Replace('+', '-').Replace('/', '_').TrimEnd('=')
        Add-Content -LiteralPath $EnvFile -Value "STONKS_MONITOR_TOKEN=$token"
        Remove-Variable token
        Write-Host "Added STONKS_MONITOR_TOKEN to $EnvFile (value not shown)."
    }
}

# --- venv ---------------------------------------------------------------------
$req = Join-Path $Here 'requirements.txt'
$reqHash = (Get-FileHash -LiteralPath $req -Algorithm SHA256).Hash
$stamp = Join-Path $Venv 'requirements.sha256'
$pyw = Join-Path $Venv 'Scripts\pythonw.exe'
$py = Join-Path $Venv 'Scripts\python.exe'
$current = if (Test-Path -LiteralPath $stamp) { (Get-Content -LiteralPath $stamp -Raw).Trim() } else { '' }
if (-not (Test-Path -LiteralPath $py) -or $current -ne $reqHash) {
    Write-Step "Building the monitor venv in $Venv"
    if (-not $DryRun) { Stop-Monitor }
    & $uv.Source venv --quiet --allow-existing --python $Python $Venv
    if ($LASTEXITCODE -ne 0) { throw 'uv venv failed.' }
    & $uv.Source pip install --quiet --python $py -r $req
    if ($LASTEXITCODE -ne 0) { throw 'uv pip install failed.' }
    Set-Content -LiteralPath $stamp -Value $reqHash -NoNewline
} else {
    Write-Step 'The monitor venv is current'
}

# --- app copy, staged then swapped ------------------------------------------
Write-Step "Copying the monitor package to $App"
$stage = Join-Path $InstallDir 'app.new'
if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Recurse -Force }
$pkg = Join-Path $stage 'stonks'
New-Item -ItemType Directory -Force -Path $pkg | Out-Null
Copy-Item -LiteralPath (Join-Path $Repo 'src\stonks\__init__.py') -Destination $pkg
Copy-Item -LiteralPath (Join-Path $Repo 'src\stonks\platform_monitor') -Destination $pkg -Recurse
Get-ChildItem -LiteralPath $stage -Recurse -Directory -Filter '__pycache__' | Remove-Item -Recurse -Force

# --- settings -----------------------------------------------------------------
$toml = Join-Path $Config 'monitor.toml'
if (-not (Test-Path -LiteralPath $toml)) {
    Write-Step "Writing $toml"
    $text = Get-Content -LiteralPath (Join-Path $Here 'monitor.example.toml') -Raw
    $homeLine = "home = '$InstallDir'"
    $envLine = "env_file = '$EnvFile'"
    $text = $text.Replace("# env_file = 'C:\Git\Stonks\.env'", "$envLine`r`n$homeLine")
    Set-Content -LiteralPath $toml -Value $text -Encoding utf8
}

# The check runs the staged copy, so a broken package never replaces a working one.
Push-Location $stage
try {
    & $py -m stonks.platform_monitor check --config $toml
    if ($LASTEXITCODE -ne 0) { throw "The settings check failed; $App was left as it was." }
    if ($DryRun) {
        Write-Step 'One reading (dry run)'
        & $py -m stonks.platform_monitor once --config $toml
    }
} finally { Pop-Location }

if ($DryRun) {
    Write-Host "Dry run done: nothing registered. Staged copy in $stage."
    exit 0
}

Stop-Monitor
if (Test-Path -LiteralPath $App) { Remove-Item -LiteralPath $App -Recurse -Force }
Move-Item -LiteralPath $stage -Destination $App

# --- hidden task ----------------------------------------------------------------
$user = if ($env:USERDOMAIN) { "$env:USERDOMAIN\$env:USERNAME" } else { $env:USERNAME }
$taskSettings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -Hidden
# pythonw.exe has no console, so no window can appear. The working folder is
# the app copy, where "-m stonks.platform_monitor" finds the package.
$action = New-ScheduledTaskAction -Execute $pyw `
    -Argument "-m stonks.platform_monitor serve --config `"$toml`"" -WorkingDirectory $App
$description = 'stonks-monitor on 127.0.0.1:8096 (read only). See docs/monitoring.md.'
$startMode = 'startup'
try {
    $principal = New-ScheduledTaskPrincipal -UserId $user -LogonType S4U -RunLevel Limited
    $trigger = New-ScheduledTaskTrigger -AtStartup
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Principal $principal `
        -Settings $taskSettings -Description $description -Force -ErrorAction Stop | Out-Null
} catch {
    $startMode = 'sign-in'
    Write-Warning ('Could not register the task to run at startup without a sign-in. ' +
        'It runs at sign-in instead: after a reboot the monitor is back once you sign in.')
    $principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User $user
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Principal $principal `
        -Settings $taskSettings -Description $description -Force | Out-Null
}
Write-Host "Task '$TaskName' starts at $startMode."

if (-not $NoStart) {
    Write-Step "Starting '$TaskName'"
    Start-ScheduledTask -TaskName $TaskName
    $ok = $false
    foreach ($i in 1..30) {
        try {
            $r = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/health" -TimeoutSec 2
            if ($r.status -eq 'ok') { $ok = $true; break }
        } catch { }
        Start-Sleep -Seconds 1
    }
    if ($ok) {
        Write-Host "stonks-monitor is up: http://127.0.0.1:$Port/health" -ForegroundColor Green
    } else {
        Write-Warning "The monitor did not answer within 30 s. Read $InstallDir\logs\monitor.log."
    }
}
