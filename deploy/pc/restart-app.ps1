# Restart the Stonks app without losing anything (REQ-OPS-CD-55): the app
# drains (running work reaches a safe point, new jobs are held), exits by
# itself, the launcher starts it again, and held and parked work resumes.
# Never Stop-ScheduledTask and never a process kill: a drain that does not
# finish in 10 minutes is lifted and the restart is put off.
#
#   powershell -File restart-app.ps1 -Reason "settings change"
param(
    [Parameter(Mandatory = $true)][string]$Reason,
    [string]$DeployHome = (Join-Path $env:LOCALAPPDATA 'StonksDeploy')
)
$ErrorActionPreference = 'Stop'
$pointer = Get-Content -Raw (Join-Path $DeployHome 'deployer.json') | ConvertFrom-Json
$python = Join-Path $pointer.path '.venv\Scripts\python.exe'
& $python -m stonks.autodeploy --home $DeployHome restart --reason $Reason
exit $LASTEXITCODE
