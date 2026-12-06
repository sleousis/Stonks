#Requires -Version 5.1
<#
.SYNOPSIS
    Builds the Stonks status page binary: the pinned Gatus release with its
    web/static folder replaced by the Stonks front end (deploy/status/web),
    then smoke-tests it on a spare port. install.ps1 calls this; it never
    touches the running page or the Stonks app.

.DESCRIPTION
    1. Downloads the official Go toolchain zip (pinned version) and checks
       its SHA-256 against the value pinned below.
    2. Downloads the Gatus module at the pinned tag through the Go module
       proxy (checked against sum.golang.org) and checks the module hash
       against the value pinned below.
    3. Copies the module source out of the read-only module cache and
       replaces web/static with the staged front end:
         - every file in deploy/status/web (index.html is a Go template);
         - the console's fonts, their OFL licences, favicon and icons from
           web/public, copied at build time so git holds them once.
    4. Builds the binary (pure Go, no C compiler) to -OutFile.
    5. Starts it on 127.0.0.1:-SmokePort with a one-check config and memory
       storage, checks the page, its script, a font and a licence answer,
       then stops it. A failed check deletes the new binary and throws, so
       the caller keeps the running one.

    The version is "<gatus tag>+ui.<12 hex>": a hash over the pinned
    versions and every staged file, so any change to the front end or the
    console assets rebuilds and an unchanged one does not.

.PARAMETER VersionOnly
    Stage the files, print the version they would build, and stop.

.EXAMPLE
    pwsh -NoProfile -File deploy\status\build-gatus.ps1 -VersionOnly
    pwsh -NoProfile -File deploy\status\build-gatus.ps1 -OutFile C:\tmp\gatus.new.exe -ToolchainDir C:\tmp\tool -KeepToolchain
#>
[CmdletBinding()]
param(
    [string]$OutFile = '',
    [string]$ToolchainDir = '',
    [string]$RepoRoot = '',
    [int]$SmokePort = 8091,
    [switch]$VersionOnly,
    [switch]$KeepToolchain,
    [switch]$SkipSmokeTest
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

# Copied from the console's web/public at build time. Every font ships with
# its licence (SIL Open Font License); tests check both stay in this list.
$ConsoleAssets = @(
    'fonts/archivo-text-latin.woff2',
    'fonts/archivo-text-latin-ext.woff2',
    'fonts/archivo-expanded-latin.woff2',
    'fonts/archivo-expanded-latin-ext.woff2',
    'fonts/martian-mono-latin.woff2',
    'fonts/martian-mono-latin-ext.woff2',
    'fonts/ARCHIVO-OFL.txt',
    'fonts/MARTIAN-MONO-OFL.txt',
    'favicon.svg',
    'icons/apple-touch-icon.png',
    'icons/icon-192.png',
    'icons/icon-512.png',
    'icons/icon-maskable-192.png',
    'icons/icon-maskable-512.png'
)

$Here = $PSScriptRoot
if (-not $RepoRoot) { $RepoRoot = (Resolve-Path (Join-Path $Here '..\..')).Path }
$Overlay = Join-Path $Here 'web'
$PublicDir = Join-Path $RepoRoot 'web\public'

function Write-Step { param([string]$Text) Write-Host "==> $Text" -ForegroundColor Cyan }

function Get-Sha256Hex {
    param([byte[]]$Bytes)
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try { return (($sha.ComputeHash($Bytes) | ForEach-Object { $_.ToString('x2') }) -join '') } finally { $sha.Dispose() }
}

function New-Staging {
    # Builds the web/static folder in $Dir and returns the build version.
    param([string]$Dir)
    if (Test-Path -LiteralPath $Dir) { Remove-Item -LiteralPath $Dir -Recurse -Force }
    New-Item -ItemType Directory -Force -Path $Dir | Out-Null
    if (-not (Test-Path -LiteralPath (Join-Path $Overlay 'index.html'))) { throw "The front end is missing: $Overlay\index.html" }
    Get-ChildItem -LiteralPath $Overlay -File | ForEach-Object {
        Copy-Item -LiteralPath $_.FullName -Destination (Join-Path $Dir $_.Name) -Force
    }
    foreach ($rel in $ConsoleAssets) {
        $src = Join-Path $PublicDir ($rel -replace '/', '\')
        if (-not (Test-Path -LiteralPath $src)) { throw "A console asset is missing: $src" }
        $dst = Join-Path $Dir ($rel -replace '/', '\')
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent $dst) | Out-Null
        Copy-Item -LiteralPath $src -Destination $dst -Force
    }
    $lines = New-Object System.Collections.Generic.List[string]
    $lines.Add("go $GoVersion")
    $lines.Add("gatus $GatusVersion $GatusModuleSum")
    $root = (Resolve-Path -LiteralPath $Dir).Path.TrimEnd('\')
    [string[]]$entries = @(Get-ChildItem -LiteralPath $root -File -Recurse | ForEach-Object {
            $_.FullName.Substring($root.Length + 1).Replace('\', '/') + ' ' +
            (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
        })
    # Ordinal order, so the hash is the same on every machine and culture.
    [Array]::Sort($entries, [StringComparer]::Ordinal)
    foreach ($e in $entries) { $lines.Add($e) }
    $digest = Get-Sha256Hex ([System.Text.Encoding]::UTF8.GetBytes(($lines -join "`n")))
    return "$GatusVersion+ui.$($digest.Substring(0, 12))"
}

function Test-PortFree {
    param([int]$Port)
    $listener = $null
    try {
        $listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, $Port)
        $listener.Start()
        return $true
    } catch { return $false } finally { if ($listener) { $listener.Stop() } }
}

function Invoke-SmokeTest {
    param([string]$Exe, [string]$WorkDir, [int]$Port)
    if (-not (Test-PortFree $Port)) { throw "Port $Port is in use, so the new build cannot be tested. Free it or pass -SmokePort." }
    $dir = Join-Path $WorkDir 'smoke'
    New-Item -ItemType Directory -Force -Path $dir | Out-Null
    $cfg = Join-Path $dir 'smoke.yaml'
    @(
        'web:'
        '  address: 127.0.0.1'
        "  port: $Port"
        'storage:'
        '  type: memory'
        'metrics: false'
        'ui:'
        '  title: "Stonks status smoke test"'
        '  header: "Status"'
        '  dashboard-heading: "Stonks status"'
        'endpoints:'
        '  - name: "Smoke"'
        '    group: "Smoke"'
        "    url: `"http://127.0.0.1:$Port/health`""
        '    interval: 1m'
        '    conditions:'
        '      - "[STATUS] == 200"'
    ) | Set-Content -LiteralPath $cfg -Encoding ascii
    $saved = $env:GATUS_CONFIG_PATH
    $env:GATUS_CONFIG_PATH = $cfg
    $proc = $null
    try {
        $proc = Start-Process -FilePath $Exe -WorkingDirectory $dir -NoNewWindow -PassThru `
            -RedirectStandardOutput (Join-Path $dir 'out.log') -RedirectStandardError (Join-Path $dir 'err.log')
        $base = "http://127.0.0.1:$Port"
        $up = $false
        foreach ($i in 1..30) {
            if ($proc.HasExited) { break }
            try { if ((Invoke-RestMethod -Uri "$base/health" -TimeoutSec 2).status -eq 'UP') { $up = $true; break } } catch { }
            Start-Sleep -Milliseconds 500
        }
        if (-not $up) {
            $err = if (Test-Path (Join-Path $dir 'err.log')) { (Get-Content -LiteralPath (Join-Path $dir 'err.log') -Tail 20) -join "`n" } else { '' }
            throw "The new build did not start on port $Port.`n$err"
        }
        $page = Invoke-WebRequest -UseBasicParsing -Uri "$base/" -TimeoutSec 5
        if ($page.Content -notmatch 'data-stonks-status') { throw 'The new build serves a page without the Stonks front end.' }
        $deep = Invoke-WebRequest -UseBasicParsing -Uri "$base/endpoints/smoke_smoke" -TimeoutSec 5
        if ($deep.Content -notmatch 'data-stonks-status') { throw 'The new build does not serve the front end on /endpoints/{key}.' }
        foreach ($path in '/status.js', '/status.css', '/theme.js', '/parts.json', '/manifest.json', '/favicon.svg',
            '/fonts/archivo-text-latin.woff2', '/fonts/martian-mono-latin.woff2', '/fonts/ARCHIVO-OFL.txt',
            '/fonts/MARTIAN-MONO-OFL.txt', '/api/v1/config', '/api/v1/endpoints/statuses?page=1&pageSize=1') {
            $r = Invoke-WebRequest -UseBasicParsing -Uri "$base$path" -TimeoutSec 5
            if ($r.StatusCode -ne 200) { throw "The new build answered $($r.StatusCode) for $path." }
        }
    } finally {
        if ($proc -and -not $proc.HasExited) { Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue }
        $env:GATUS_CONFIG_PATH = $saved
    }
}

# --- Version only -------------------------------------------------------------
if ($VersionOnly) {
    $tmp = Join-Path ([System.IO.Path]::GetTempPath()) ('stonks-status-stage-' + [guid]::NewGuid().ToString('N'))
    try { Write-Output (New-Staging -Dir $tmp) } finally { Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue }
    exit 0
}

if (-not $OutFile) { throw 'Pass -OutFile (where to write the new binary).' }
if (-not $ToolchainDir) { throw 'Pass -ToolchainDir (where Go and the build files go).' }
if ($env:OS -ne 'Windows_NT') { throw 'This build script is for Windows.' }

New-Item -ItemType Directory -Force -Path $ToolchainDir | Out-Null
New-Item -ItemType Directory -Force -Path (Split-Path -Parent $OutFile) | Out-Null
$zip = Join-Path $ToolchainDir "go$GoVersion.windows-amd64.zip"
$goExe = Join-Path $ToolchainDir 'go\bin\go.exe'

if (-not (Test-Path -LiteralPath $goExe)) {
    Write-Step "Downloading Go $GoVersion (about 75 MB)"
    Invoke-WebRequest -UseBasicParsing -Uri "https://go.dev/dl/go$GoVersion.windows-amd64.zip" -OutFile $zip
    $hash = (Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($hash -ne $GoZipSha256) {
        Remove-Item -LiteralPath $zip -Force
        throw "Go zip checksum mismatch: got $hash, expected $GoZipSha256. Nothing was installed."
    }
    Write-Step 'Go checksum OK; unpacking'
    Expand-Archive -LiteralPath $zip -DestinationPath $ToolchainDir -Force
    Remove-Item -LiteralPath $zip -Force
}

# Keep every Go file inside the toolchain folder; never use the network
# toolchain switcher; verify modules against sum.golang.org.
$goVars = 'GOROOT', 'GOPATH', 'GOMODCACHE', 'GOCACHE', 'GOBIN', 'GOTOOLCHAIN', 'CGO_ENABLED', 'GOFLAGS', 'GOSUMDB',
    'GONOSUMDB', 'GONOSUMCHECK', 'GOINSECURE', 'GOPRIVATE', 'GOPROXY'
$savedEnv = @{}
foreach ($v in $goVars) { $savedEnv[$v] = [Environment]::GetEnvironmentVariable($v, 'Process') }
try {
    foreach ($v in $goVars) { [Environment]::SetEnvironmentVariable($v, $null, 'Process') }
    $env:GOROOT = Join-Path $ToolchainDir 'go'
    $env:GOPATH = Join-Path $ToolchainDir 'gopath'
    $env:GOMODCACHE = Join-Path $ToolchainDir 'gopath\pkg\mod'
    $env:GOCACHE = Join-Path $ToolchainDir 'gocache'
    $env:GOTOOLCHAIN = 'local'
    $env:CGO_ENABLED = '0'
    $env:GOSUMDB = 'sum.golang.org'

    Write-Step "Downloading Gatus $GatusVersion source and checking its hash"
    $info = (& $goExe mod download -json "$GatusModule@$GatusVersion") -join "`n" | ConvertFrom-Json
    if ($LASTEXITCODE -ne 0) { throw "go mod download failed: $($info.Error)" }
    if ($info.Sum -ne $GatusModuleSum) {
        throw "Gatus module hash mismatch: got $($info.Sum), expected $GatusModuleSum. Nothing was installed."
    }

    Write-Step 'Staging the Stonks front end over web/static'
    $src = Join-Path $ToolchainDir "build\gatus-$GatusVersion"
    if (Test-Path -LiteralPath $src) {
        Get-ChildItem -LiteralPath $src -Recurse -Force | ForEach-Object { if (-not $_.PSIsContainer) { $_.IsReadOnly = $false } }
        Remove-Item -LiteralPath $src -Recurse -Force
    }
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $src) | Out-Null
    Copy-Item -LiteralPath $info.Dir -Destination $src -Recurse -Force
    Get-ChildItem -LiteralPath $src -Recurse -Force | ForEach-Object { if (-not $_.PSIsContainer) { $_.IsReadOnly = $false } }
    $version = New-Staging -Dir (Join-Path $src 'web\static')

    Write-Step "Building $version (a few minutes the first time)"
    if (Test-Path -LiteralPath $OutFile) { Remove-Item -LiteralPath $OutFile -Force }
    Push-Location -LiteralPath $src
    try {
        & $goExe build -trimpath -ldflags '-s -w' -o $OutFile .
        if ($LASTEXITCODE -ne 0) { throw "go build failed with exit code $LASTEXITCODE" }
    } finally { Pop-Location }
    if (-not (Test-Path -LiteralPath $OutFile)) { throw "The build finished but $OutFile is missing." }

    if (-not $SkipSmokeTest) {
        Write-Step "Smoke-testing the new build on 127.0.0.1:$SmokePort"
        try { Invoke-SmokeTest -Exe $OutFile -WorkDir $ToolchainDir -Port $SmokePort }
        catch {
            Remove-Item -LiteralPath $OutFile -Force -ErrorAction SilentlyContinue
            throw "Smoke test failed, the new build was deleted: $($_.Exception.Message)"
        }
        Write-Step 'Smoke test passed'
    }

    if (-not $KeepToolchain) {
        Write-Step 'Removing the Go toolchain (pass -KeepToolchain to keep it)'
        & $goExe clean -modcache 2>$null | Out-Null
        Remove-Item -LiteralPath $ToolchainDir -Recurse -Force -ErrorAction SilentlyContinue
    }
} finally {
    foreach ($v in $goVars) { [Environment]::SetEnvironmentVariable($v, $savedEnv[$v], 'Process') }
}
Write-Output $version
