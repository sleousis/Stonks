#Requires -Version 5.1
<#
.SYNOPSIS
    Installs the Stonks status page (Gatus) outside the repo and outside the
    Stonks app, with no admin rights and no visible window, and publishes it
    with Tailscale Funnel on port 8443.

.DESCRIPTION
    Gatus publishes no Windows download, so this script builds the pinned
    official release from source once:

      1. Downloads the official Go toolchain zip (pinned version) from go.dev
         and checks its SHA-256 against the value pinned below.
      2. Downloads the Gatus module at the pinned tag through the Go module
         proxy, which checks it against the public checksum database
         (sum.golang.org), and checks the module hash against the value
         pinned below as well.
      3. Builds gatus.exe (pure Go, no C compiler) into the install folder,
         then deletes the toolchain unless -KeepToolchain is given.

    Then it copies the config and the start script, writes settings.json,
    registers the hidden scheduled task 'Stonks status' (current user,
    Limited; at startup when Windows allows it without admin rights, else at
    sign-in like 'Stonks app'), publishes the page
    with tailscale-serve.ps1 (Funnel on 8443, or tailnet only until the owner
    enables Funnel) and starts the task. It is safe to run again: a second
    run skips the build when the pinned version is in place and refreshes
    everything else.

    It never touches the Stonks app, its task, its 443 route or its data
    folder, and never prompts. Without STONKS_STATUS_TOKEN the page starts
    with the in-app checks off (never 18 red rows) until the token is set. Secrets stay in the environment or the repo
    .env, which the start script reads at run time.

    Layout (default %LOCALAPPDATA%\StonksStatus):
      bin\gatus.exe, bin\run-gatus.ps1, bin\gatus.version
      config\gatus.yaml, config\settings.json
      data\gatus.db          Gatus history (SQLite)
      logs\                  gatus.log, gatus.out.log, run-gatus.log

.PARAMETER ConfigOnly
    Copy gatus.yaml again and stop there. Gatus reloads the config on
    change, so this is how a new incident or check goes live.

.EXAMPLE
    pwsh -NoProfile -File deploy\status\install.ps1
    pwsh -NoProfile -File deploy\status\install.ps1 -ConfigOnly
    pwsh -NoProfile -File deploy\status\install.ps1 -TailnetOnly
#>
[CmdletBinding()]
param(
    [string]$InstallDir = (Join-Path $env:LOCALAPPDATA 'StonksStatus'),
    [string]$AppUrl = 'http://127.0.0.1:8001',
    [string]$BoardPath = '/api/status/components',
    [string]$EnvFile = '',
    [ValidateSet(8443, 10000)]
    [int]$HttpsPort = 8443,
    [switch]$ConfigOnly,
    [switch]$SkipTailscale,
    [switch]$TailnetOnly,
    [switch]$NoOllama,
    [switch]$NoStart,
    [switch]$KeepToolchain
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$ProgressPreference = 'SilentlyContinue'

# --- Pinned versions. Change all four together. --------------------------
# Go: https://go.dev/dl/?mode=json, file go1.26.11.windows-amd64.zip
$GoVersion = '1.26.11'
$GoZipSha256 = '71ae086f0137e665f855a811cc119152b6a783e0bbc1b906e709f46d80141eb0'
# Gatus: https://github.com/TwiN/gatus/releases/tag/v5.38.0 (Apache-2.0).
# Module hash from https://sum.golang.org/lookup/github.com/!twi!n/gatus/v5@v5.38.0
$GatusVersion = 'v5.38.0'
$GatusModuleSum = 'h1:AdoFN5QkRR+0Z0W6QUuHomNZPuvloJj5lvv2KLz6xNc='
$GatusModule = 'github.com/TwiN/gatus/v5'
# ---------------------------------------------------------------------------

$TaskName = 'Stonks status'
$GatusPort = 8090
$Here = $PSScriptRoot

function Write-Step { param([string]$Text) Write-Host "==> $Text" -ForegroundColor Cyan }

function Get-MainCheckout {
    # The main checkout holds .env, even when this runs from a worktree.
    $git = Get-Command git.exe -ErrorAction SilentlyContinue
    if ($git) {
        $common = & $git.Source -C $Here rev-parse --path-format=absolute --git-common-dir 2>$null
        if ($LASTEXITCODE -eq 0 -and $common) { return (Split-Path -Parent $common.Trim()) }
    }
    return (Resolve-Path (Join-Path $Here '..\..')).Path
}

function Find-Exe {
    param([string]$Name, [string]$Fallback = '')
    $cmd = Get-Command $Name -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    if ($Fallback -and (Test-Path -LiteralPath $Fallback)) { return $Fallback }
    return $null
}

if ($env:OS -ne 'Windows_NT') { throw 'This installer is for Windows.' }
if (-not $EnvFile) { $EnvFile = Join-Path (Get-MainCheckout) '.env' }

$Bin = Join-Path $InstallDir 'bin'
$Config = Join-Path $InstallDir 'config'
$Data = Join-Path $InstallDir 'data'
$Logs = Join-Path $InstallDir 'logs'
foreach ($d in @($InstallDir, $Bin, $Config, $Data, $Logs)) { New-Item -ItemType Directory -Force -Path $d | Out-Null }

# --- Config -----------------------------------------------------------------
Write-Step "Copying the config to $Config"
Copy-Item -LiteralPath (Join-Path $Here 'gatus.yaml') -Destination (Join-Path $Config 'gatus.yaml') -Force
if ($ConfigOnly) { Write-Host 'Config refreshed. Gatus picks it up within a few seconds.'; exit 0 }

# --- Build gatus.exe from the pinned release --------------------------------
$exe = Join-Path $Bin 'gatus.exe'
$versionFile = Join-Path $Bin 'gatus.version'
$installed = if (Test-Path -LiteralPath $versionFile) { (Get-Content -LiteralPath $versionFile -Raw).Trim() } else { '' }

# Stop a running page first: Windows locks a running gatus.exe, so a rebuild
# could not replace it, and the start below would join the old run.
$existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if ($existing -and $existing.State -eq 'Running') {
    Write-Step "Stopping '$TaskName' to update it"
    Stop-ScheduledTask -TaskName $TaskName
}
# Stopping the task ends the wrapper; end its gatus.exe too.
Get-Process -Name gatus -ErrorAction SilentlyContinue |
    Where-Object { $_.Path -and $_.Path -ieq $exe } | Stop-Process -Force -ErrorAction SilentlyContinue
if ((Test-Path -LiteralPath $exe) -and $installed -eq $GatusVersion) {
    Write-Step "Gatus $GatusVersion is already built; skipping the build"
} else {
    $tool = Join-Path $InstallDir 'toolchain'
    New-Item -ItemType Directory -Force -Path $tool | Out-Null
    $zip = Join-Path $tool "go$GoVersion.windows-amd64.zip"
    $goExe = Join-Path $tool 'go\bin\go.exe'

    if (-not (Test-Path -LiteralPath $goExe)) {
        Write-Step "Downloading Go $GoVersion (about 75 MB)"
        Invoke-WebRequest -UseBasicParsing -Uri "https://go.dev/dl/go$GoVersion.windows-amd64.zip" -OutFile $zip
        $hash = (Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($hash -ne $GoZipSha256) {
            Remove-Item -LiteralPath $zip -Force
            throw "Go zip checksum mismatch: got $hash, expected $GoZipSha256. Nothing was installed."
        }
        Write-Step 'Go checksum OK; unpacking'
        Expand-Archive -LiteralPath $zip -DestinationPath $tool -Force
        Remove-Item -LiteralPath $zip -Force
    }

    # Keep every Go file inside the toolchain folder; never use the network
    # toolchain switcher; verify modules against sum.golang.org.
    $env:GOROOT = Join-Path $tool 'go'
    $env:GOPATH = Join-Path $tool 'gopath'
    $env:GOMODCACHE = Join-Path $tool 'gopath\pkg\mod'
    $env:GOCACHE = Join-Path $tool 'gocache'
    $env:GOBIN = $Bin
    $env:GOTOOLCHAIN = 'local'
    $env:CGO_ENABLED = '0'
    foreach ($v in 'GONOSUMDB', 'GONOSUMCHECK', 'GOINSECURE', 'GOPRIVATE', 'GOPROXY', 'GOFLAGS') { Remove-Item "Env:$v" -ErrorAction SilentlyContinue }
    $env:GOSUMDB = 'sum.golang.org'

    Write-Step "Downloading Gatus $GatusVersion source and checking its hash"
    $info = (& $goExe mod download -json "$GatusModule@$GatusVersion") -join "`n" | ConvertFrom-Json
    if ($LASTEXITCODE -ne 0) { throw "go mod download failed: $($info.Error)" }
    if ($info.Sum -ne $GatusModuleSum) {
        throw "Gatus module hash mismatch: got $($info.Sum), expected $GatusModuleSum. Nothing was installed."
    }

    Write-Step 'Building gatus.exe (a few minutes the first time)'
    & $goExe install -trimpath -ldflags '-s -w' "$GatusModule@$GatusVersion"
    if ($LASTEXITCODE -ne 0) { throw "go install failed with exit code $LASTEXITCODE" }
    if (-not (Test-Path -LiteralPath $exe)) { throw "The build finished but $exe is missing." }
    Set-Content -LiteralPath $versionFile -Value $GatusVersion -NoNewline

    if (-not $KeepToolchain) {
        Write-Step 'Removing the Go toolchain (pass -KeepToolchain to keep it)'
        & $goExe clean -modcache 2>$null | Out-Null
        Remove-Item -LiteralPath $tool -Recurse -Force -ErrorAction SilentlyContinue
    }
    foreach ($v in 'GOROOT', 'GOPATH', 'GOMODCACHE', 'GOCACHE', 'GOBIN', 'GOTOOLCHAIN', 'CGO_ENABLED', 'GOFLAGS', 'GOSUMDB') {
        Remove-Item "Env:$v" -ErrorAction SilentlyContinue
    }
}
Copy-Item -LiteralPath (Join-Path $Here 'run-gatus.ps1') -Destination (Join-Path $Bin 'run-gatus.ps1') -Force

# --- Publish with Tailscale (Funnel on 8443, never 443) ---------------------
$tsExe = Find-Exe -Name 'tailscale.exe' -Fallback (Join-Path $env:ProgramFiles 'Tailscale\tailscale.exe')
$tailnetUrl = ''
if ($tsExe -and -not $SkipTailscale) {
    try {
        $self = (& $tsExe status --json 2>$null | Out-String | ConvertFrom-Json).Self
        if ($self -and $self.DNSName) { $tailnetUrl = 'https://' + $self.DNSName.TrimEnd('.') }
    } catch { Write-Warning "Could not read the tailnet name: $($_.Exception.Message)" }
}

$routeMode = 'none'
if ($tailnetUrl -and -not $SkipTailscale) {
    Write-Step "Publishing the status page on port $HttpsPort"
    $tsArgs = @{ HttpsPort = $HttpsPort; GatusPort = $GatusPort }
    if ($TailnetOnly) { $tsArgs.TailnetOnly = $true }
    & (Join-Path $Here 'tailscale-serve.ps1') @tsArgs
    switch ($LASTEXITCODE) {
        0 { $routeMode = 'public' }
        3 { $routeMode = 'tailnet' }
        1 { throw 'The Tailscale step reported a change on port 443. Stopped; read the message above.' }
        default { $routeMode = 'none' }
    }
}

# --- settings.json, read by run-gatus.ps1 (no secrets) ----------------------
$settings = [ordered]@{
    app_url         = $AppUrl.TrimEnd('/')
    board_path      = $BoardPath
    gatus_url       = "http://127.0.0.1:$GatusPort"
    env_file        = $EnvFile
    install_dir     = $InstallDir
    tailnet_url     = $tailnetUrl
    tailnet_enabled = [bool]$tailnetUrl
    public_url      = $(if ($tailnetUrl -and $routeMode -ne 'none') { "$($tailnetUrl):$HttpsPort" } else { '' })
    public_enabled  = ($routeMode -ne 'none')
    route_mode      = $routeMode
    https_port      = $HttpsPort
    ollama_enabled  = -not $NoOllama
    gatus_version   = $GatusVersion
}
$settings | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $Config 'settings.json')

# --- Scheduled task (same principal style as 'Stonks app') ------------------
$pwsh = Find-Exe -Name 'pwsh.exe'
if (-not $pwsh) { $pwsh = (Get-Command powershell.exe).Source }
$conhost = Join-Path $env:SystemRoot 'System32\conhost.exe'
# Qualified (PC\user): a bare name is ambiguous when the PC and the user
# share it, and Task Scheduler then refuses the task.
$user = if ($env:USERDOMAIN) { "$env:USERDOMAIN\$env:USERNAME" } else { $env:USERNAME }
$taskSettings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -Hidden

Write-Step "Registering the hidden task '$TaskName'"
$runner = Join-Path $Bin 'run-gatus.ps1'
$action = New-ScheduledTaskAction -Execute $conhost `
    -Argument "--headless `"$pwsh`" -NoProfile -NonInteractive -ExecutionPolicy Bypass -File `"$runner`"" `
    -WorkingDirectory $InstallDir
$description = 'Stonks status page (Gatus) on 127.0.0.1:8090. See docs/status-page.md.'
# Best: run at startup whether or not anyone is signed in (S4U needs no
# stored password). Windows lets only admins register that, so a refusal
# falls back to sign-in, like 'Stonks app' (docs/status-page.md, Limits).
$startMode = 'startup'
try {
    $principal = New-ScheduledTaskPrincipal -UserId $user -LogonType S4U -RunLevel Limited
    $trigger = New-ScheduledTaskTrigger -AtStartup
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Principal $principal `
        -Settings $taskSettings -Description $description -Force -ErrorAction Stop | Out-Null
} catch {
    $startMode = 'sign-in'
    Write-Warning ("Could not register the task to run at startup without a sign-in ($($_.Exception.Message.Trim())). " +
        'It runs at sign-in instead: after a reboot the page is back once you sign in.')
    $principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User $user
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Principal $principal `
        -Settings $taskSettings -Description $description -Force | Out-Null
}
Write-Host "Task '$TaskName' starts at $startMode."

# --- Start and check --------------------------------------------------------
if (-not $NoStart) {
    Write-Step "Starting '$TaskName'"
    Start-ScheduledTask -TaskName $TaskName
    $ok = $false
    foreach ($i in 1..30) {
        try {
            $r = Invoke-RestMethod -Uri "http://127.0.0.1:$GatusPort/health" -TimeoutSec 2
            if ($r.status -eq 'UP') { $ok = $true; break }
        } catch { }
        Start-Sleep -Seconds 1
    }
    if ($ok) {
        Write-Host "Gatus is up: http://127.0.0.1:$GatusPort/" -ForegroundColor Green
        switch ($routeMode) {
            'public' { Write-Host "Public page: $($tailnetUrl):$HttpsPort/" -ForegroundColor Green }
            'tailnet' { Write-Host "Tailnet only for now: $($tailnetUrl):$HttpsPort/ (enable Funnel, see above)" -ForegroundColor Yellow }
            default { Write-Host 'Not published yet: run deploy\status\tailscale-serve.ps1.' -ForegroundColor Yellow }
        }
    } else {
        Write-Warning "Gatus did not answer within 30 s. Read $Logs\gatus.log and $Logs\run-gatus.log."
    }
}
