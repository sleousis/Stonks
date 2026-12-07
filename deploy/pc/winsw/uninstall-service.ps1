#Requires -RunAsAdministrator
# Removes the StonksApp Windows service (REQ-OPS-DEP-26) and turns the
# 'Stonks app' scheduled task back on, the fallback way to run the app.
# The stop goes through the app's drain (stop-app.ps1), so it may wait for
# running work. Deletes only the files install-service.ps1 put there; logs stay.
param(
    [string]$ServiceDir = (Join-Path $env:ProgramData 'StonksService'),
    [string]$TaskName = 'Stonks app'
)
$ErrorActionPreference = 'Stop'
$exe = Join-Path $ServiceDir 'StonksApp.exe'
$service = Get-Service -Name 'StonksApp' -ErrorAction SilentlyContinue
if ($service) {
    if ($service.Status -ne 'Stopped') {
        Write-Host 'Stopping the service through the drain (this waits for running work)'
        Stop-Service -Name 'StonksApp'
    }
    & $exe uninstall
    if ($LASTEXITCODE -ne 0) { throw "WinSW uninstall failed with $LASTEXITCODE" }
}
foreach ($file in 'StonksApp.exe', 'StonksApp.xml', 'service-host.ps1', 'stop-app.ps1', 'common.ps1', 'service.json', 'stopping') {
    $path = Join-Path $ServiceDir $file
    if (Test-Path -LiteralPath $path) { Remove-Item -Force -LiteralPath $path }
}
$task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if ($task) {
    Enable-ScheduledTask -TaskName $TaskName | Out-Null
    Write-Host "Turned the '$TaskName' task back on. Start it with Start-ScheduledTask -TaskName '$TaskName'."
}
