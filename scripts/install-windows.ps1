<#
.SYNOPSIS
One-step local setup and build for Freefall for Windows.
#>
[CmdletBinding()]
param(
    [switch]$CreateShortcut,
    [switch]$SkipBuild
)

$ErrorActionPreference = 'Stop'
$Root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
Set-Location $Root

Write-Host "==> Freefall for Windows installer ($Root)" -ForegroundColor Cyan

$uv = Get-Command uv -ErrorAction SilentlyContinue
$py = Get-Command python -ErrorAction SilentlyContinue
if (-not $uv -and -not $py) {
    throw "Python 3.11+ or uv is required. Install Python 3.12 or uv first."
}

if (-not (Test-Path '.venv\Scripts\python.exe')) {
    Write-Host "==> Creating Python 3.12 virtual environment (.venv)..."
    if ($uv) {
        & uv venv --python ">=3.11" .venv
    } else {
        & python -m venv .venv
    }
    if ($LASTEXITCODE -ne 0) { throw "Failed to create .venv" }
}

$VenvPy = Join-Path $Root '.venv\Scripts\python.exe'
Write-Host "==> Installing freefall[voice,desktop]..."
if ($uv) {
    & uv pip install --python $VenvPy -e ".[voice,desktop]"
} else {
    & $VenvPy -m pip install --upgrade pip
    & $VenvPy -m pip install -e ".[voice,desktop]"
}
if ($LASTEXITCODE -ne 0) { throw "Failed to install Python dependencies" }

if (-not $SkipBuild) {
    $cargo = Get-Command cargo -ErrorAction SilentlyContinue
    if (-not $cargo) {
        throw "Rust toolchain (cargo) is required to build freefall-windows.exe. Install via https://rustup.rs"
    }
    Write-Host "==> Building native Windows client (freefall-windows.exe --release --locked)..."
    & cargo build --manifest-path clients\Cargo.toml --locked --release -p freefall-windows
    if ($LASTEXITCODE -ne 0) { throw "Cargo build failed" }
}

Write-Host "==> Running freefall doctor..."
& $VenvPy -m freefall.cli doctor
if ($LASTEXITCODE -ne 0) { throw "freefall doctor failed (exit $LASTEXITCODE)" }

if ($CreateShortcut) {
    $desktop = [Environment]::GetFolderPath('Desktop')
    $lnkPath = Join-Path $desktop 'Freefall.lnk'
    $cmdPath = Join-Path $Root 'Freefall.cmd'
    $wsh = New-Object -ComObject WScript.Shell
    $sc = $wsh.CreateShortcut($lnkPath)
    $sc.TargetPath = $cmdPath
    $sc.WorkingDirectory = $Root
    $sc.Description = 'Freefall for Windows — Voice + Screen AI Agent'
    $sc.Save()
    Write-Host "==> Created Desktop shortcut: $lnkPath" -ForegroundColor Green
}

Write-Host "`nDone! Launch the desktop app by double-clicking Freefall.cmd or running:" -ForegroundColor Green
Write-Host "  .\Freefall.cmd  (or: powershell -ExecutionPolicy Bypass -File .\scripts\start-freefall.ps1)"
