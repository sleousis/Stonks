# Installs the Stonks pull deployer for the signed-in user (no admin rights,
# no visible window). docs/deploy.md, "Local PC without Docker", has the
# whole procedure; docs/design/auto-deploy.md sections 9 and 10 the design.
#
#   powershell -ExecutionPolicy Bypass -File deploy\pc\install.ps1 -Register
#
# What it does, and never more:
# 1. Creates the deploy home (default %LOCALAPPDATA%\StonksDeploy) with plain
#    folders only (no junctions or symlinks) and deploy.toml from
#    deploy.example.toml, pointing at today's env file and data folder.
# 2. Copies supervisor.ps1, run-app.ps1 and restart-app.ps1 into bin\.
# 3. Clones the public repository into mirror.git and builds the deployer's
#    own copy of -Ref into deployer\<sha> (uv sync, no console build).
# 4. Records the dev checkout as the running release (current.json), so the
#    first deploy keeps it as the rollback target.
# 5. With -TokenFile, adds STONKS_DEPLOY_TOKEN to the env file when it is
#    missing, without printing it.
# 6. With -Register, registers the hidden task "Stonks deployer" (current
#    user, Interactive, Limited; at sign-in and every 5 minutes; no second
#    instance). A first install starts paused: resume after the cutover.
# 7. With -RepointAppTask, saves the "Stonks app" task and points its action
#    at bin\run-app.ps1. It never stops or starts the app: run it only after
#    the app has exited through its own drain (Prepare for restart).
# It never reads or writes the data folder.
param(
    [string]$DeployHome = (Join-Path $env:LOCALAPPDATA 'StonksDeploy'),
    [string]$Repo = 'C:\Git\Stonks',
    [string]$RepoUrl = '',
    [string]$Ref = 'main',
    [string]$EnvFile = 'C:\Git\Stonks\.env',
    [string]$DataDir = 'C:\Git\Stonks\data\eodhd',
    [int]$Port = 8001,
    [string]$TokenFile = '',
    [switch]$Register,
    [switch]$Unpaused,
    [switch]$RepointAppTask
)
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path

function Invoke-Hidden([string]$File, [string[]]$Arguments, [string]$WorkDir) {
    $p = Start-Process -FilePath $File -ArgumentList $Arguments -WorkingDirectory $WorkDir `
        -WindowStyle Hidden -Wait -PassThru
    if ($p.ExitCode -ne 0) { throw "$File $($Arguments -join ' ') failed with $($p.ExitCode)" }
}

# 1. Folders and settings.
foreach ($dir in @('', 'bin', 'control', 'control\inbox', 'control\done', 'releases', 'deployer', 'outbox', 'logs')) {
    New-Item -ItemType Directory -Force -Path (Join-Path $DeployHome $dir) | Out-Null
}
if (-not $RepoUrl) {
    $RepoUrl = (& git -C $Repo remote get-url origin).Trim()
}
$toml = Join-Path $DeployHome 'deploy.toml'
if (-not (Test-Path $toml)) {
    $text = Get-Content -Raw -Encoding utf8 (Join-Path $here 'deploy.example.toml')
    $text = $text.Replace('env_file = "C:/Git/Stonks/.env"', "env_file = `"$($EnvFile.Replace('\','/'))`"")
    $text = $text.Replace('data_dir = "C:/Git/Stonks/data/eodhd"', "data_dir = `"$($DataDir.Replace('\','/'))`"")
    $text = $text.Replace('port = 8001', "port = $Port")
    $text = $text.Replace('repo_url = "https://github.com/sleousis/Stonks.git"', "repo_url = `"$RepoUrl`"")
    Set-Content -Encoding utf8 -Path $toml -Value $text
    Write-Output "wrote $toml"
}

# 2. Launcher scripts.
foreach ($name in @('supervisor.ps1', 'run-app.ps1', 'restart-app.ps1')) {
    Copy-Item -Force -Path (Join-Path $here $name) -Destination (Join-Path $DeployHome "bin\$name")
}

# 3. Mirror and the deployer's own copy.
$mirror = Join-Path $DeployHome 'mirror.git'
if (-not (Test-Path (Join-Path $mirror 'HEAD'))) {
    Invoke-Hidden 'git' @('clone', '--bare', '--quiet', $RepoUrl, $mirror) $DeployHome
}
Invoke-Hidden 'git' @('--git-dir', $mirror, 'fetch', '--quiet', $RepoUrl, "+refs/heads/${Ref}:refs/heads/${Ref}") $DeployHome
$sha = (& git --git-dir $mirror rev-parse "refs/heads/$Ref").Trim()
$copy = Join-Path $DeployHome "deployer\$sha"
if (-not (Test-Path (Join-Path $copy '.venv\Scripts\python.exe'))) {
    New-Item -ItemType Directory -Force -Path $copy | Out-Null
    $zip = Join-Path $DeployHome "deployer\$sha.zip"
    Invoke-Hidden 'git' @('--git-dir', $mirror, 'archive', '--format=zip', '-o', $zip, $sha) $DeployHome
    Expand-Archive -Force -Path $zip -DestinationPath $copy
    Remove-Item -Force $zip
    Invoke-Hidden 'uv' @('sync', '--frozen', '--no-dev') $copy
}
$pointer = [ordered]@{ sha = $sha; path = $copy; previous = $null }
$pointer | ConvertTo-Json | Set-Content -Encoding utf8 -Path (Join-Path $DeployHome 'deployer.json')
# The self-check also writes bin\app-env.json for the launcher.
Invoke-Hidden (Join-Path $copy '.venv\Scripts\python.exe') @('-m', 'stonks.autodeploy', '--home', $DeployHome, 'self-check') $copy
Write-Output "deployer copy $($sha.Substring(0,7)) ready"

# 4. The dev checkout is the running release until the first deploy.
$current = Join-Path $DeployHome 'current.json'
if (-not (Test-Path $current)) {
    $stems = {
        param($dir)
        if (Test-Path $dir) { @(Get-ChildItem -Path $dir -Filter '*.sql' | ForEach-Object { $_.BaseName }) } else { @() }
    }
    $dev = [ordered]@{
        sha = 'devcheckout'; path = $Repo
        migrations = [ordered]@{
            state = & $stems (Join-Path $Repo 'src\stonks\store\migrations_sqlite')
            lake = & $stems (Join-Path $Repo 'src\stonks\store\migrations_duckdb')
        }
        title = 'the dev checkout'
    }
    $dev | ConvertTo-Json -Depth 4 | Set-Content -Encoding utf8 -Path $current
    Write-Output "recorded the dev checkout as the running release"
}

# 5. The deploy token, never printed.
if ($TokenFile) {
    $hasToken = (Test-Path $EnvFile) -and (Select-String -Path $EnvFile -Pattern '^\s*STONKS_DEPLOY_TOKEN\s*=' -Quiet)
    if (-not $hasToken) {
        $token = (Get-Content -Raw -Path $TokenFile).Trim()
        Add-Content -Encoding utf8 -Path $EnvFile -Value "STONKS_DEPLOY_TOKEN=$token"
        Remove-Variable token
        Write-Output "added STONKS_DEPLOY_TOKEN to the env file"
    } else {
        Write-Output "the env file already has STONKS_DEPLOY_TOKEN"
    }
}

# 6. The hidden deployer task.
if ($Register) {
    $pauseFile = Join-Path $DeployHome 'paused.json'
    if (-not $Unpaused -and -not (Test-Path $pauseFile)) {
        $pause = [ordered]@{ by = 'install.ps1'; reason = 'installed paused: resume after the cutover'; at = (Get-Date).ToUniversalTime().ToString('o') }
        $pause | ConvertTo-Json | Set-Content -Encoding utf8 -Path $pauseFile
    }
    $script = Join-Path $DeployHome 'bin\supervisor.ps1'
    $action = New-ScheduledTaskAction -Execute 'conhost.exe' -WorkingDirectory $DeployHome `
        -Argument "--headless powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$script`" -DeployHome `"$DeployHome`""
    $user = "$env:USERDOMAIN\$env:USERNAME"
    $atLogon = New-ScheduledTaskTrigger -AtLogOn -User $user
    $every5 = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 5)
    $principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
    $settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -AllowStartIfOnBatteries `
        -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) -StartWhenAvailable
    Register-ScheduledTask -TaskName 'Stonks deployer' -Action $action -Trigger @($atLogon, $every5) `
        -Principal $principal -Settings $settings -Force | Out-Null
    Write-Output "registered the hidden task 'Stonks deployer'"
}

# 7. Point the app task at the launcher loop (cutover, section 10).
if ($RepointAppTask) {
    $saved = Join-Path $DeployHome 'app-task-original.xml'
    if (-not (Test-Path $saved)) {
        Export-ScheduledTask -TaskName 'Stonks app' | Set-Content -Encoding unicode -Path $saved
    }
    $launcher = Join-Path $DeployHome 'bin\run-app.ps1'
    $appAction = New-ScheduledTaskAction -Execute 'conhost.exe' -WorkingDirectory $DeployHome `
        -Argument "--headless powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$launcher`" -DeployHome `"$DeployHome`""
    Set-ScheduledTask -TaskName 'Stonks app' -Action $appAction | Out-Null
    Write-Output "the 'Stonks app' task now runs bin\run-app.ps1 (the old action is saved in $saved)"
}
