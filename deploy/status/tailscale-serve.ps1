#Requires -Version 5.1
<#
.SYNOPSIS
    Publishes the Stonks status page (Gatus on 127.0.0.1:8090) on the
    internet with Tailscale Funnel, on its own HTTPS port (8443). The Stonks
    app's private tailnet route on port 443 is never changed and never
    funneled.

.DESCRIPTION
    Runs, with --yes and a 30 second limit so it never waits for input:

      tailscale funnel --bg --yes --https=8443 http://127.0.0.1:8090

    The port is always given. Without --https the CLI uses 443, which would
    replace the app's route and put the app on the internet.

    Before, it reads whether this node may use Funnel on that port. When
    Funnel is not enabled for the tailnet, it prints the steps for the owner
    and serves the page on the tailnet only meanwhile:

      tailscale serve --bg --yes --https=8443 http://127.0.0.1:8090

    It reads `tailscale serve status --json` before and after, and fails
    loudly if anything on port 443 changed or 443 is funneled.

    Exit codes: 0 public (Funnel on), 3 tailnet only, 4 nothing changed
    (Tailscale missing, refused, the serve config unreadable, -PrintOnly),
    1 the 443 route changed or could not be read back.

.PARAMETER TailnetOnly
    Serve the page on the tailnet only, without Funnel.

.PARAMETER Remove
    Removes the status page routes on that port only.

.EXAMPLE
    pwsh -NoProfile -File deploy\status\tailscale-serve.ps1
    pwsh -NoProfile -File deploy\status\tailscale-serve.ps1 -TailnetOnly
    pwsh -NoProfile -File deploy\status\tailscale-serve.ps1 -Remove
#>
[CmdletBinding()]
param(
    [ValidateSet(8443, 10000)]
    [int]$HttpsPort = 8443,
    [int]$GatusPort = 8090,
    [switch]$TailnetOnly,
    [switch]$Remove,
    [switch]$PrintOnly
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$Target = "http://127.0.0.1:$GatusPort"
$FunnelCmd = @('funnel', '--bg', '--yes', "--https=$HttpsPort", $Target)
$ServeCmd = @('serve', '--bg', '--yes', "--https=$HttpsPort", $Target)
$RemoveCmds = @(@('funnel', '--yes', "--https=$HttpsPort", 'off'), @('serve', '--yes', "--https=$HttpsPort", 'off'))

function Find-Tailscale {
    $cmd = Get-Command tailscale.exe -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $default = Join-Path $env:ProgramFiles 'Tailscale\tailscale.exe'
    if (Test-Path -LiteralPath $default) { return $default }
    return $null
}

function Invoke-Tailscale {
    # Runs tailscale.exe in this console (no new window) with a time limit.
    param([string]$Exe, [string[]]$Arguments, [int]$TimeoutSeconds = 30)
    $out = [IO.Path]::GetTempFileName()
    $err = [IO.Path]::GetTempFileName()
    try {
        $p = Start-Process -FilePath $Exe -ArgumentList $Arguments -NoNewWindow -PassThru `
            -RedirectStandardOutput $out -RedirectStandardError $err
        $timedOut = -not $p.WaitForExit($TimeoutSeconds * 1000)
        if ($timedOut) { try { $p.Kill() } catch { } ; Start-Sleep -Milliseconds 300 }
        $text = ((Get-Content -LiteralPath $out -Raw) + "`n" + (Get-Content -LiteralPath $err -Raw)).Trim()
        $code = if ($timedOut) { -1 } else { $p.ExitCode }
        return [pscustomobject]@{ Code = $code; Text = $text; TimedOut = $timedOut }
    } finally {
        Remove-Item -LiteralPath $out, $err -Force -ErrorAction SilentlyContinue
    }
}

function Get-ServeConfig {
    param([string]$Exe)
    $r = Invoke-Tailscale -Exe $Exe -Arguments @('serve', 'status', '--json')
    if ($r.Code -ne 0 -or -not $r.Text) { return $null }
    return ($r.Text | ConvertFrom-Json)
}

function Get-Port443Snapshot {
    # The parts of the serve config that belong to port 443, as JSON text.
    param($Cfg)
    if ($null -eq $Cfg) { return $null }
    $parts = [ordered]@{}
    $names = $Cfg.PSObject.Properties.Name
    if ($names -contains 'TCP' -and $Cfg.TCP.PSObject.Properties.Name -contains '443') { $parts['tcp'] = $Cfg.TCP.'443' }
    if ($names -contains 'Web') {
        foreach ($p in $Cfg.Web.PSObject.Properties) { if ($p.Name -like '*:443') { $parts[$p.Name] = $p.Value } }
    }
    if ($names -contains 'AllowFunnel') {
        foreach ($p in $Cfg.AllowFunnel.PSObject.Properties) { if ($p.Name -like '*:443') { $parts["funnel $($p.Name)"] = $p.Value } }
    }
    return ($parts | ConvertTo-Json -Depth 20 -Compress)
}

function Test-FunnelOn {
    param($Cfg, [int]$Port)
    if ($null -eq $Cfg -or $Cfg.PSObject.Properties.Name -notcontains 'AllowFunnel') { return $false }
    foreach ($p in $Cfg.AllowFunnel.PSObject.Properties) { if ($p.Name -like "*:$Port" -and $p.Value) { return $true } }
    return $false
}

function Test-FunnelAllowed {
    # True when the node has the funnel attribute and the port is allowed.
    param([string]$Exe, [int]$Port)
    $r = Invoke-Tailscale -Exe $Exe -Arguments @('status', '--json')
    if ($r.Code -ne 0) { return $false }
    $self = ($r.Text | ConvertFrom-Json).Self
    if ($null -eq $self -or $self.PSObject.Properties.Name -notcontains 'CapMap' -or $null -eq $self.CapMap) { return $false }
    $caps = @($self.CapMap.PSObject.Properties.Name)
    if ($caps -notcontains 'funnel') { return $false }
    $ports = $caps | Where-Object { $_ -like '*cap/funnel-ports?ports=*' } | Select-Object -First 1
    if (-not $ports) { return $true }
    return (($ports -split 'ports=')[1] -split ',') -contains "$Port"
}

function Format-Command {
    param([string]$Exe, [string[]]$Arguments)
    $name = if ($Exe) { '& "' + $Exe + '"' } else { 'tailscale' }
    return "$name " + ($Arguments -join ' ')
}

function Show-OwnerSteps {
    param([string]$Exe, [string]$Link)
    Write-Host ''
    Write-Host 'Funnel is not enabled for this tailnet yet. To make the status page public:' -ForegroundColor Yellow
    if ($Link) {
        Write-Host "  1. Open this link and approve Funnel for this PC: $Link"
    } else {
        Write-Host '  1. Open https://login.tailscale.com/admin/acls/file and add the "funnel" node'
        Write-Host '     attribute (the admin console offers a button for it there), then save.'
    }
    Write-Host '  2. Then run, in a terminal on this PC as your own user:'
    Write-Host ('       ' + (Format-Command -Exe $Exe -Arguments $FunnelCmd))
    Write-Host '     or run this script again.'
    Write-Host '  Meanwhile the page is served on the tailnet only.'
    Write-Host ''
}

$ts = Find-Tailscale
if (-not $ts) {
    Write-Warning 'tailscale.exe not found. Install Tailscale, then run this script again. Commands:'
    Write-Host ('  ' + (Format-Command -Exe $null -Arguments $FunnelCmd))
    exit 4
}
if ($PrintOnly) {
    Write-Host 'Public:       ' (Format-Command -Exe $ts -Arguments $FunnelCmd)
    Write-Host 'Tailnet only: ' (Format-Command -Exe $ts -Arguments $ServeCmd)
    foreach ($c in $RemoveCmds) { Write-Host 'Remove:       ' (Format-Command -Exe $ts -Arguments $c) }
    exit 4
}

$beforeCfg = Get-ServeConfig -Exe $ts
if ($null -eq $beforeCfg) {
    # Without a "before" there is nothing to compare: change nothing.
    Write-Warning 'Could not read the current serve config (tailscale serve status --json failed or timed out). Nothing was changed; run this script again.'
    exit 4
}
$before = Get-Port443Snapshot -Cfg $beforeCfg

function Assert-Port443Unchanged {
    $cfg = Get-ServeConfig -Exe $ts
    $after = Get-Port443Snapshot -Cfg $cfg
    if (Test-FunnelOn -Cfg $cfg -Port 443) {
        Write-Error ('Port 443 is funneled: the Stonks app is on the internet. Turn it off now with: ' +
            (Format-Command -Exe $ts -Arguments @('funnel', '--https=443', 'off')) +
            ' and check the app route with tailscale serve status (docs/deploy.md, Phone access with Tailscale).')
        exit 1
    }
    if ($null -eq $cfg) {
        Write-Error 'Could not read the serve config after the change. Check port 443 with: tailscale serve status'
        exit 1
    }
    if ($before -ne $after) {
        Write-Error ("The 443 route changed. Before: $before After: $after. " +
            'Restore it with the command in docs/deploy.md (Phone access with Tailscale).')
        exit 1
    }
    return $cfg
}

function Invoke-Step {
    param([string[]]$Arguments)
    Write-Host ('tailscale ' + ($Arguments -join ' '))
    $r = Invoke-Tailscale -Exe $ts -Arguments $Arguments
    if ($r.Text) { Write-Host $r.Text }
    return $r
}

if ($Remove) {
    foreach ($c in $RemoveCmds) { [void](Invoke-Step -Arguments $c) }
    [void](Assert-Port443Unchanged)
    exit 0
}

$mode = 'tailnet'
if (-not $TailnetOnly) {
    if (Test-FunnelAllowed -Exe $ts -Port $HttpsPort) {
        $r = Invoke-Step -Arguments $FunnelCmd
        $link = [regex]::Match($r.Text, 'https://login\.tailscale\.com/\S+').Value
        if ($r.Code -eq 0 -and -not $r.TimedOut) {
            $mode = 'public'
        } elseif ($link -or $r.TimedOut) {
            # The CLI asks for approval and waits; it was stopped.
            Show-OwnerSteps -Exe $ts -Link $link
        } else {
            Write-Warning "tailscale funnel failed (exit $($r.Code)). Nothing was retried."
            if ($r.Text -match 'access is denied|permission|operator|elevat|administrator') {
                Write-Warning 'It needs more rights than this user has. Never run it elevated from a script; run it yourself:'
                Write-Host ('  ' + (Format-Command -Exe $ts -Arguments $FunnelCmd))
                [void](Assert-Port443Unchanged)
                exit 4
            }
            Show-OwnerSteps -Exe $ts -Link ''
        }
    } else {
        Show-OwnerSteps -Exe $ts -Link ''
    }
}

if ($mode -ne 'public') {
    if (Test-FunnelOn -Cfg $beforeCfg -Port $HttpsPort) {
        # An earlier public run left this port funneled: serve alone would
        # keep the page on the internet.
        [void](Invoke-Step -Arguments @('funnel', '--yes', "--https=$HttpsPort", 'off'))
    }
    $r = Invoke-Step -Arguments $ServeCmd
    if ($r.Code -ne 0) {
        Write-Warning "tailscale serve failed (exit $($r.Code)). Run it yourself:"
        Write-Host ('  ' + (Format-Command -Exe $ts -Arguments $ServeCmd))
        [void](Assert-Port443Unchanged)
        exit 4
    }
}

$cfg = Assert-Port443Unchanged
if ($mode -eq 'public' -and -not (Test-FunnelOn -Cfg $cfg -Port $HttpsPort)) {
    Write-Warning "Funnel reported success but port $HttpsPort is not funneled. Check: tailscale funnel status"
    $mode = 'tailnet'
}

$st = Invoke-Tailscale -Exe $ts -Arguments @('serve', 'status')
Write-Host $st.Text
Write-Host ''
if ($mode -eq 'public') {
    Write-Host "The status page is public on port $HttpsPort (Funnel on). The app stays tailnet only on 443." -ForegroundColor Green
    exit 0
}
Write-Host "The status page is on the tailnet only, port $HttpsPort." -ForegroundColor Yellow
exit 3
