#Requires -RunAsAdministrator
# Installs the Stonks app as a Windows service under WinSW (REQ-OPS-DEP-26,
# docs/deploy.md "Run it as a Windows service"). The owner runs it once from
# an elevated PowerShell signed in as the account Stonks runs as:
#
#   powershell -ExecutionPolicy Bypass -File deploy\pc\winsw\install-service.ps1
#
# It downloads WinSW 2.12.0 and checks its SHA-256, copies the service files
# to the service folder, writes service.json, registers the service (WinSW
# asks for the Windows account and its password; Windows keeps the password,
# nothing here stores it), turns the 'Stonks app' scheduled task off so two
# apps never fight over the port, and starts the service once the port is free.
# uninstall-service.ps1 undoes it and turns the task back on.
param(
    [string]$ServiceDir = (Join-Path $env:ProgramData 'StonksService'),
    [string]$DeployHome = (Join-Path $env:LOCALAPPDATA 'StonksDeploy'),
    [string]$FallbackLauncher = 'C:\Git\Stonks\data\run-app.ps1',
    [string]$EnvFile = 'C:\Git\Stonks\.env',
    [string]$AppLog = 'C:\Git\Stonks\data\eodhd\app.log',
    [int]$Port = 8001,
    [string]$TaskName = 'Stonks app',
    [string]$WinswExe = ''  # a WinSW-x64.exe already downloaded; still hash-checked
)
$ErrorActionPreference = 'Stop'
$WinswVersion = 'v2.12.0'
$WinswSha256 = '05B82D46AD331CC16BDC00DE5C6332C1EF818DF8CEEFCD49C726553209B3A0DA'
$WinswUrl = "https://github.com/winsw/winsw/releases/download/$WinswVersion/WinSW-x64.exe"
$source = $PSScriptRoot

if (-not (Test-Path -LiteralPath $FallbackLauncher)) {
    throw "The fallback launcher $FallbackLauncher is missing. Pass -FallbackLauncher."
}
New-Item -ItemType Directory -Force -Path $ServiceDir, (Join-Path $ServiceDir 'logs') | Out-Null
$exe = Join-Path $ServiceDir 'StonksApp.exe'

$existing = Get-Service -Name 'StonksApp' -ErrorAction SilentlyContinue
if ($existing) {
    throw "The StonksApp service is already installed. Run uninstall-service.ps1 first."
}

if ($WinswExe) {
    Copy-Item -Force -LiteralPath $WinswExe -Destination $exe
} else {
    Write-Host "Downloading WinSW $WinswVersion"
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    Invoke-WebRequest -UseBasicParsing -Uri $WinswUrl -OutFile $exe
}
$hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $exe).Hash
if ($hash -ne $WinswSha256) {
    Remove-Item -Force -LiteralPath $exe
    throw "WinSW's SHA-256 is $hash, expected $WinswSha256. Nothing was installed."
}

foreach ($file in 'StonksApp.xml', 'service-host.ps1', 'stop-app.ps1', 'common.ps1') {
    Copy-Item -Force -LiteralPath (Join-Path $source $file) -Destination (Join-Path $ServiceDir $file)
}

# uv and the user's tools: a service starts with the machine PATH only.
$extraPath = @()
$uv = Get-Command uv -ErrorAction SilentlyContinue
if ($uv) { $extraPath += (Split-Path -Parent $uv.Source) }
$config = [ordered]@{
    deploy_home = $DeployHome
    fallback_launcher = $FallbackLauncher
    env_file = $EnvFile
    app_log = $AppLog
    app_log_max_mb = 50
    app_log_keep = 5
    port = $Port
    extra_path = $extraPath
    drain_deadline_s = 600
    drain_expiry_s = 900
    drain_retry_seconds = 60
}
$config | ConvertTo-Json | Set-Content -Encoding utf8 -LiteralPath (Join-Path $ServiceDir 'service.json')

Write-Host "Registering the service. Enter this Windows account ($env:USERDOMAIN\$env:USERNAME) and its password when asked, and answer yes to 'log on as a service'."
& $exe install /p
if ($LASTEXITCODE -ne 0) { throw "WinSW install failed with $LASTEXITCODE" }

$task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if ($task) {
    Disable-ScheduledTask -TaskName $TaskName | Out-Null
    Write-Host "Turned the '$TaskName' task off (uninstall-service.ps1 turns it back on)."
}

$client = New-Object System.Net.Sockets.TcpClient
$busy = $false
try { $busy = $client.ConnectAsync('127.0.0.1', $Port).Wait(1000) -and $client.Connected } catch { $busy = $false } finally { $client.Dispose() }
if ($busy) {
    Write-Host "The app still runs on port $Port from the old task. Restart it from the console (Operations, Prepare for restart) or stop the task once it shows Drained, then: Start-Service StonksApp"
    Write-Host 'Otherwise the service starts at the next boot.'
} else {
    Start-Service -Name 'StonksApp'
    Write-Host 'The StonksApp service is running.'
}
