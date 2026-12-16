# ============================================================================
# Nina Agent Setup Script (Windows) — THE entry point.
# ============================================================================
# One-command install (PowerShell):
#   iex (irm https://nina-agent.dev/install.ps1)
#
# Stages:
#   1. Detect Windows arch and require Python 3.11+
#   2. Create isolated venv at ~/.nina/venv
#   3. Install nina-agent[tui] from PyPI (stable) or git main
#   4. Symlink/copy ~/.local/bin/nina -> venv bin/nina
#
# 'nina update' (not reinstall) is the supported self-update path after install.
# ============================================================================
param([switch]$NonInteractive, [switch]$Verbose, [string]$Channel = 'stable')

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$REPO_URL = $env:NINA_REPO_URL -ne $null ? $env:NINA_REPO_URL : 'https://github.com/brusnyak/nina.git'
$CHANNEL  = $Channel
$NINA_HOME= if ($env:NINA_HOME) { $env:NINA_HOME } else { Join-Path $HOME '.nina' }
$VENV_DIR = Join-Path $NINA_HOME 'venv'
$BIN_DIR  = if ($env:NINA_BIN_DIR) { $env:NINA_BIN_DIR } else { Join-Path $HOME '.local', 'bin' }

switch ($CHANNEL) {
    'stable' { break }
    'main'   { break }
    default  { throw "--channel must be stable or main, not '$CHANNEL'" }
}

New-Item -ItemType Directory -Path $NINA_HOME -Force | Out-Null
New-Item -ItemType Directory -Path $BIN_DIR -Force | Out-Null

Write-Host ''
Write-Host 'Nina Agent Setup' -ForegroundColor Cyan
Write-Host ''

# --- Python requirement -------------------------------------------------------
function Get-PythonBin {
    if (Get-Command python3 -ErrorAction SilentlyContinue) { return 'python3' }
    if (Get-Command python   -ErrorAction SilentlyContinue) { return 'python' }
    return $null
}
$PY_BIN = Get-PythonBin
if (-not $PY_BIN) { throw 'Python 3.11+ is required to install Nina.' }

$pyVer = & $PY_BIN -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")'
Write-Host ("Python $pyVer at $PY_BIN") -ForegroundColor DarkGray

$versionOk = & $PY_BIN -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>$null
if (-not $versionOk) { throw "Python 3.11+ is required (found $pyVer)." }

# --- OS/arch detection --------------------------------------------------------
function Get-NinaPlatform {
    $os  = (Get-CimInstance Win32_OperatingSystem).Name -replace '\|.*$',''
    $arch = (Get-CimInstance Win32_Processor).AddressWidth
    if ($arch -eq 64) { $arch = 'x64' } elseif ($arch -eq 32) { $arch = 'x86' }
    if ($os -like '*Windows*') { $os = 'windows' }
    return "${os}-${arch}"
}
$PLATFORM = Get-NinaPlatform
Write-Host ("Platform: $PLATFORM") -ForegroundColor DarkGray

# --- Create isolated venv -----------------------------------------------------
if (-not (Test-Path $VENV_DIR)) {
    Write-Host "Creating isolated Nina environment at $VENV_DIR..." -ForegroundColor Cyan
    & $PY_BIN -m venv $VENV_DIR
}
$VENV_PY = Join-Path $VENV_DIR 'Scripts' 'python.exe'

# --- Install nina-agent -------------------------------------------------------
function Install-Nina {
    param([string]$Spec)
    Write-Host ("Installing nina-agent from $Spec...") -ForegroundColor Cyan
    & $VENV_PY -m pip install --upgrade --quiet $Spec
}

if ($CHANNEL -eq 'stable') {
    Install-Nina -Spec 'nina-agent[tui]'
} else {
    Install-Nina -Spec ("git+" + $REPO_URL + "@main#egg=nina-agent[tui]")
}

# --- Link binary --------------------------------------------------------------
$NINA_EXE = Join-Path $VENV_DIR 'Scripts' 'nina.exe'
$LINK     = Join-Path $BIN_DIR 'nina.exe'
if (Test-Path $LINK) { Remove-Item $LINK -Force }
New-Item -ItemType SymbolicLink -Path $LINK -Target $NINA_EXE | Out-Null

# --- Verify -------------------------------------------------------------------
& $LINK --help >$null 2>$null
if ($LASTEXITCODE -ne 0) { throw 'nina CLI did not install correctly.' }

Write-Host '' -ForegroundColor Green
Write-Host 'Nina installed.' -ForegroundColor Green
Write-Host ("  binary : $LINK") -ForegroundColor DarkGray
Write-Host ("  venv   : $VENV_DIR") -ForegroundColor DarkGray
Write-Host ("  home   : $NINA_HOME") -ForegroundColor DarkGray
Write-Host ''
Write-Host 'Next steps:' -ForegroundColor Cyan
Write-Host '  nina setup     # configure provider + API key (~/.nina/.env)' -ForegroundColor DarkGray
Write-Host '  nina doctor    # verify provider, key, and self-checks'      -ForegroundColor DarkGray
Write-Host '  nina           # start interactive CLI'                     -ForegroundColor DarkGray
Write-Host ''
Write-Host 'Update (seamless, no reinstall):' -ForegroundColor Cyan
Write-Host '  nina update    # syncs from configured update_source or git remote' -ForegroundColor DarkGray
