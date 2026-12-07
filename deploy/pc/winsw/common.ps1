# Shared by service-host.ps1 and stop-app.ps1 (REQ-OPS-DEP-26). Dot-sourced.
# Reads service.json from the service folder (written by install-service.ps1).

$ServiceDir = $PSScriptRoot
$ServiceConfig = Get-Content -Raw -Encoding utf8 (Join-Path $ServiceDir 'service.json') | ConvertFrom-Json
$StoppingFile = Join-Path $ServiceDir 'stopping'
$ControlDir = Join-Path $ServiceConfig.deploy_home 'control'
$HoldFile = Join-Path $ControlDir 'hold'
# The text a hold made by a service stop carries, so only that hold is removed.
$ServiceHoldText = 'winsw-stop'

function Write-ServiceLog([string]$Text) {
    Write-Output ('{0:u} {1}' -f (Get-Date).ToUniversalTime(), $Text)
}

function Test-AppPort([int]$Port) {
    # True while something accepts connections on 127.0.0.1:$Port.
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $task = $client.ConnectAsync('127.0.0.1', $Port)
        return ($task.Wait(1000) -and $client.Connected)
    } catch {
        return $false
    } finally {
        $client.Dispose()
    }
}

function Remove-ServiceHold {
    # Remove control\hold only when a service stop made it.
    if (Test-Path -LiteralPath $HoldFile) {
        $text = (Get-Content -Raw -LiteralPath $HoldFile -ErrorAction SilentlyContinue)
        if ($text -and $text.Trim() -eq $ServiceHoldText) {
            Remove-Item -LiteralPath $HoldFile -Force -ErrorAction SilentlyContinue
        }
    }
}

function Get-EnvFileValue([string]$Path, [string[]]$Names) {
    # The first of $Names set in the process or the env file. Never printed.
    foreach ($name in $Names) {
        $value = [Environment]::GetEnvironmentVariable($name, 'Process')
        if ($value) { return $value }
    }
    if (-not $Path -or -not (Test-Path -LiteralPath $Path)) { return $null }
    $found = @{}
    foreach ($line in Get-Content -Encoding utf8 -LiteralPath $Path) {
        if ($line -match '^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$') {
            $value = $Matches[2]
            if ($value.Length -ge 2 -and (($value.StartsWith('"') -and $value.EndsWith('"')) -or ($value.StartsWith("'") -and $value.EndsWith("'")))) {
                $value = $value.Substring(1, $value.Length - 2)
            }
            $found[$Matches[1]] = $value
        }
    }
    foreach ($name in $Names) {
        if ($found[$name]) { return $found[$name] }
    }
    return $null
}
