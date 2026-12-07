#Requires -Version 5.1
<#
.SYNOPSIS
    Starts the Stonks status page (Gatus) with its environment and keeps it
    running. The scheduled task 'Stonks status' runs this hidden at sign-in.

.DESCRIPTION
    install.ps1 copies this script to %LOCALAPPDATA%\StonksStatus\bin. It
    reads settings.json written by the installer, takes the few secrets it
    needs from the process environment or the repo .env (never from the
    repo's YAML), sets the variables gatus.yaml expects, then runs gatus.exe.
    When Gatus exits, it waits 10 seconds and starts it again, so the page
    never stays down because of one crash. It never waits for the Stonks
    app: the page must work while the app is down or starting.

    It reads only these keys from .env:
      STONKS_TELEGRAM_BOT_TOKEN, STONKS_STATUS_TELEGRAM_CHAT_ID,
      STONKS_STATUS_TOKEN, STONKS_MONITOR_TOKEN
    It never reads or writes the Stonks data folder.
#>
[CmdletBinding()]
param(
    # Run Gatus once and return its exit code (for a manual test).
    [switch]$Once
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$Root = Split-Path -Parent $PSScriptRoot
$SettingsPath = Join-Path $Root 'config\settings.json'
$ConfigPath = Join-Path $Root 'config\gatus.yaml'
$Exe = Join-Path $Root 'bin\gatus.exe'
$LogDir = Join-Path $Root 'logs'
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

function Write-WrapperLog {
    param([string]$Message)
    $log = Join-Path $LogDir 'run-gatus.log'
    if ((Test-Path -LiteralPath $log) -and (Get-Item -LiteralPath $log).Length -gt 1MB) {
        Move-Item -LiteralPath $log -Destination "$log.1" -Force
    }
    $stamp = (Get-Date).ToString('yyyy-MM-ddTHH:mm:ssK')
    Add-Content -LiteralPath $log -Value "$stamp $Message"
}

function Read-DotEnvKeys {
    param([string]$Path, [string[]]$Keys)
    $found = @{}
    if (-not $Path -or -not (Test-Path -LiteralPath $Path)) { return $found }
    foreach ($line in Get-Content -LiteralPath $Path) {
        $t = $line.Trim()
        if (-not $t -or $t.StartsWith('#')) { continue }
        if ($t.StartsWith('export ')) { $t = $t.Substring(7).Trim() }
        $eq = $t.IndexOf('=')
        if ($eq -lt 1) { continue }
        $k = $t.Substring(0, $eq).Trim()
        if ($Keys -notcontains $k) { continue }
        $v = $t.Substring($eq + 1).Trim()
        if ($v.Length -ge 2 -and (($v[0] -eq '"' -and $v[-1] -eq '"') -or ($v[0] -eq "'" -and $v[-1] -eq "'"))) {
            $v = $v.Substring(1, $v.Length - 2)
        }
        $found[$k] = $v
    }
    return $found
}

if (-not (Test-Path -LiteralPath $Exe)) { Write-WrapperLog "gatus.exe missing at $Exe; run install.ps1"; exit 2 }
if (-not (Test-Path -LiteralPath $ConfigPath)) { Write-WrapperLog "config missing at $ConfigPath; run install.ps1"; exit 2 }

$settings = [pscustomobject]@{}
if (Test-Path -LiteralPath $SettingsPath) {
    $settings = Get-Content -LiteralPath $SettingsPath -Raw | ConvertFrom-Json
}
function Get-Setting {
    param([string]$Name, $Default)
    if ($settings.PSObject.Properties.Name -contains $Name -and $null -ne $settings.$Name -and "$($settings.$Name)" -ne '') {
        return $settings.$Name
    }
    return $Default
}
function ConvertTo-YamlBool { param($Value) if ([bool]$Value) { 'true' } else { 'false' } }

# Secrets: the process environment wins, then the repo .env. A missing one
# becomes an empty string, so the YAML always expands.
$secretKeys = @('STONKS_TELEGRAM_BOT_TOKEN', 'STONKS_STATUS_TELEGRAM_CHAT_ID', 'STONKS_STATUS_TOKEN', 'STONKS_MONITOR_TOKEN')
$dotenv = Read-DotEnvKeys -Path ([string](Get-Setting 'env_file' '')) -Keys $secretKeys
foreach ($k in $secretKeys) {
    if (-not [Environment]::GetEnvironmentVariable($k, 'Process')) {
        $value = if ($dotenv.ContainsKey($k)) { $dotenv[$k] } else { '' }
        [Environment]::SetEnvironmentVariable($k, $value, 'Process')
    }
}

# Addresses. A disabled route still needs a valid URL for Gatus to parse.
$tailnetUrl = ([string](Get-Setting 'tailnet_url' '')).TrimEnd('/')
$tailnetEnabled = [bool](Get-Setting 'tailnet_enabled' $false) -and $tailnetUrl
$publicUrl = ([string](Get-Setting 'public_url' '')).TrimEnd('/')
$publicEnabled = [bool](Get-Setting 'public_enabled' $false) -and $publicUrl
if (-not $tailnetEnabled) { $tailnetUrl = 'https://tailnet.invalid' }
if (-not $publicEnabled) { $publicUrl = 'https://status.invalid' }

$env:STONKS_STATUS_APP_URL = ([string](Get-Setting 'app_url' 'http://127.0.0.1:8001')).TrimEnd('/')
$env:STONKS_STATUS_BOARD_PATH = [string](Get-Setting 'board_path' '/api/status/components')
$env:STONKS_STATUS_DB = (Join-Path $Root 'data\gatus.db') -replace '\\', '/'
$env:STONKS_STATUS_TAILNET_URL = $tailnetUrl
$env:STONKS_STATUS_TAILNET_ENABLED = ConvertTo-YamlBool $tailnetEnabled
$env:STONKS_STATUS_PUBLIC_URL = $publicUrl
$env:STONKS_STATUS_PUBLIC_ENABLED = ConvertTo-YamlBool $publicEnabled
$env:STONKS_STATUS_OLLAMA_ENABLED = ConvertTo-YamlBool (Get-Setting 'ollama_enabled' $true)
# Without the status token every board check would get 401 and the public
# page would show the whole platform failing. Turn them off and say so.
$hasToken = [bool][Environment]::GetEnvironmentVariable('STONKS_STATUS_TOKEN', 'Process')
$env:STONKS_STATUS_BOARD_ENABLED = ConvertTo-YamlBool $hasToken
if (-not $hasToken) {
    Write-WrapperLog 'WARNING: STONKS_STATUS_TOKEN is not set; the in-app component checks are off until it is (docs/status-page.md, Install).'
}
# The platform monitor (stonks-monitor) on loopback. Its token is created
# when the monitor is installed, so no token means no monitor yet: keep the
# Platform parts it feeds off rather than red.
$env:STONKS_STATUS_MONITOR_URL = ([string](Get-Setting 'monitor_url' 'http://127.0.0.1:8096')).TrimEnd('/')
$env:STONKS_STATUS_MONITOR_BOARD_PATH = [string](Get-Setting 'monitor_board_path' '/board')
$hasMonitorToken = [bool][Environment]::GetEnvironmentVariable('STONKS_MONITOR_TOKEN', 'Process')
$env:STONKS_STATUS_MONITOR_ENABLED = ConvertTo-YamlBool ($hasMonitorToken -and [bool](Get-Setting 'monitor_enabled' $true))
if (-not $hasMonitorToken) {
    Write-WrapperLog 'STONKS_MONITOR_TOKEN is not set; the Platform parts from the monitor are off until it is (docs/status-page.md, Platform parts).'
}
$env:GATUS_CONFIG_PATH = $ConfigPath
# WARN keeps the log small: INFO writes a line per check, about 5 MB a day.
if (-not $env:GATUS_LOG_LEVEL) { $env:GATUS_LOG_LEVEL = 'WARN' }
New-Item -ItemType Directory -Force -Path (Join-Path $Root 'data') | Out-Null

$outLog = Join-Path $LogDir 'gatus.out.log'
$errLog = Join-Path $LogDir 'gatus.log'
$fastFails = 0
while ($true) {
    # Keep one previous log of each kind, so the logs never grow without bound.
    foreach ($log in @($outLog, $errLog)) {
        if (Test-Path -LiteralPath $log) { Move-Item -LiteralPath $log -Destination "$log.1" -Force }
    }
    Write-WrapperLog "starting gatus (board checks $($env:STONKS_STATUS_BOARD_ENABLED), monitor checks $($env:STONKS_STATUS_MONITOR_ENABLED), tailnet route $($env:STONKS_STATUS_TAILNET_ENABLED), public route $($env:STONKS_STATUS_PUBLIC_ENABLED))"
    $started = Get-Date
    $proc = Start-Process -FilePath $Exe -WorkingDirectory $Root -NoNewWindow -PassThru -Wait `
        -RedirectStandardOutput $outLog -RedirectStandardError $errLog
    Write-WrapperLog "gatus exited with code $($proc.ExitCode)"
    if ($Once) { exit $proc.ExitCode }
    # Back off when it dies at once (for example a broken config), up to 5 min.
    if (((Get-Date) - $started).TotalSeconds -lt 30) { $fastFails++ } else { $fastFails = 0 }
    Start-Sleep -Seconds ([Math]::Min(300, 10 * [Math]::Pow(2, [Math]::Min($fastFails, 5))))
}
