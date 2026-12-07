# The Stonks Windows service's main process (REQ-OPS-DEP-26, docs/deploy.md
# "Run it as a Windows service"). WinSW starts it at boot.
#
# - Runs the release the deployer marks current: bin\run-app.ps1 in the
#   deploy home when current.json is there (docs/design/auto-deploy.md).
#   Else the fallback launcher, the checkout's data\run-app.ps1.
# - Exits with the launcher's code. A non-zero code is a crash and Windows
#   restarts the service; the fallback launcher has no loop, so its every
#   end counts as one.
# - After stop-app.ps1 drained the app and it exited, ends the launcher
#   (it holds no work by then) and exits 0: a clean stop.
# - Rolls the app log at each start.
$ErrorActionPreference = 'Continue'
. (Join-Path $PSScriptRoot 'common.ps1')
$cfg = $ServiceConfig

Remove-Item -LiteralPath $StoppingFile -Force -ErrorAction SilentlyContinue
Remove-ServiceHold

foreach ($dir in @($cfg.extra_path)) {
    if ($dir -and -not ($env:PATH -split [IO.Path]::PathSeparator -contains $dir)) {
        $env:PATH = $dir + [IO.Path]::PathSeparator + $env:PATH
    }
}

function Invoke-AppLogRoll {
    $log = [string]$cfg.app_log
    if (-not $log -or -not (Test-Path -LiteralPath $log)) { return }
    $maxBytes = [double]$(if ($cfg.app_log_max_mb) { $cfg.app_log_max_mb } else { 50 }) * 1MB
    $keep = [int]$(if ($cfg.app_log_keep) { $cfg.app_log_keep } else { 5 })
    if ((Get-Item -LiteralPath $log).Length -lt $maxBytes) { return }
    $oldest = "$log.$keep"
    if (Test-Path -LiteralPath $oldest) { Remove-Item -LiteralPath $oldest -Force }
    for ($i = $keep - 1; $i -ge 1; $i--) {
        if (Test-Path -LiteralPath "$log.$i") { Move-Item -Force -LiteralPath "$log.$i" -Destination "$log.$($i + 1)" }
    }
    Move-Item -Force -LiteralPath $log -Destination "$log.1"
    Write-ServiceLog "rolled $log"
}
Invoke-AppLogRoll

$deployLauncher = Join-Path (Join-Path $cfg.deploy_home 'bin') 'run-app.ps1'
$current = Join-Path $cfg.deploy_home 'current.json'
if ((Test-Path -LiteralPath $current) -and (Test-Path -LiteralPath $deployLauncher)) {
    $mode = 'release'
    $launcherArgs = @('-File', "`"$deployLauncher`"", '-DeployHome', "`"$($cfg.deploy_home)`"")
} else {
    $mode = 'fallback'
    $launcherArgs = @('-File', "`"$($cfg.fallback_launcher)`"")
}
$shell = (Get-Process -Id $PID).Path
$argList = @('-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass') + $launcherArgs
Write-ServiceLog "start ($mode): $($launcherArgs -join ' ')"
$proc = Start-Process -FilePath $shell -ArgumentList $argList -NoNewWindow -PassThru
$null = $proc.Handle  # keeps ExitCode readable after the process ends (Windows PowerShell 5.1)

$port = [int]$cfg.port
while (-not $proc.HasExited) {
    if ((Test-Path -LiteralPath $StoppingFile) -and -not (Test-AppPort $port)) {
        Write-ServiceLog 'the app exited after its drain; ending the launcher'
        if ($env:OS -eq 'Windows_NT') {
            & taskkill.exe /PID $proc.Id /T /F | Out-Null
        } else {
            $proc.Kill()
        }
        break
    }
    Start-Sleep -Seconds 2
}
$proc.WaitForExit()
$code = $proc.ExitCode

if (Test-Path -LiteralPath $StoppingFile) {
    Remove-ServiceHold
    Remove-Item -LiteralPath $StoppingFile -Force -ErrorAction SilentlyContinue
    Write-ServiceLog 'stopped'
    exit 0
}
if ($code -ne 0) {
    Write-ServiceLog "the launcher exited with $code; Windows restarts the service"
    exit $code
}
if ($mode -eq 'fallback') {
    Write-ServiceLog 'the app ended without a stop request; Windows restarts the service'
    exit 1
}
Write-ServiceLog 'the launcher ended by itself (exit 0); the service stops'
exit 0
