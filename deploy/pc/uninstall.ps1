# Removes the Stonks deployer task for the signed-in user (no admin rights).
#
#   powershell -ExecutionPolicy Bypass -File deploy\pc\uninstall.ps1 [-RestoreAppTask]
#
# - Refuses while a deploy runs (deploy.lock with a live pid), unless -Force.
# - Stops and unregisters the task "Stonks deployer". The app keeps running.
# - With -RestoreAppTask, puts back the "Stonks app" task action saved by
#   install.ps1 -RepointAppTask. It never stops or starts the app.
# - Keeps the deploy home: releases, history and settings stay. It prints the
#   path; delete it by hand only after the app no longer runs from it.
param(
    [string]$DeployHome = (Join-Path $env:LOCALAPPDATA 'StonksDeploy'),
    [switch]$RestoreAppTask,
    [switch]$Force
)
$ErrorActionPreference = 'Stop'
$lock = Join-Path $DeployHome 'deploy.lock'
if ((Test-Path $lock) -and -not $Force) {
    $holder = Get-Content -Raw $lock | ConvertFrom-Json
    if (Get-Process -Id $holder.pid -ErrorAction SilentlyContinue) {
        throw "a deploy is running ($($holder.deploy_id), step $($holder.step)); wait for it or pass -Force"
    }
}
$task = Get-ScheduledTask -TaskName 'Stonks deployer' -ErrorAction SilentlyContinue
if ($task) {
    # The deployer is not the app: stopping it loses no app work.
    Stop-ScheduledTask -TaskName 'Stonks deployer' -ErrorAction SilentlyContinue
    Unregister-ScheduledTask -TaskName 'Stonks deployer' -Confirm:$false
    Write-Output "removed the task 'Stonks deployer'"
}
if ($RestoreAppTask) {
    $saved = Join-Path $DeployHome 'app-task-original.xml'
    if (-not (Test-Path $saved)) { throw "no saved 'Stonks app' task at $saved" }
    $xml = Get-Content -Raw -Path $saved
    Register-ScheduledTask -TaskName 'Stonks app' -Xml $xml -Force | Out-Null
    Write-Output "the 'Stonks app' task runs its original action again (takes effect at its next start)"
}
Write-Output "the deploy home $DeployHome was kept"
