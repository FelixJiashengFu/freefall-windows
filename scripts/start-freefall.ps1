<#
.SYNOPSIS
Launch Freefall Windows Desktop Companion App.
#>
[CmdletBinding()]
param(
    [switch]$Console,
    [switch]$Fake
)

$ErrorActionPreference = 'Stop'
$Root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
Set-Location $Root

$PyExe = if ($Console) {
    Join-Path $Root '.venv\Scripts\python.exe'
} else {
    Join-Path $Root '.venv\Scripts\pythonw.exe'
}
if (-not (Test-Path $PyExe)) {
    $PyExe = Join-Path $Root '.venv\Scripts\python.exe'
}
if (-not (Test-Path $PyExe)) {
    throw "Virtual environment not found. Run .\scripts\install-windows.ps1 first."
}

$argsList = @('-m', 'freefall.desktop')
if ($Fake) {
    $argsList += '--fake'
}

if ($Console) {
    & $PyExe @argsList
} else {
    Start-Process -FilePath $PyExe -ArgumentList $argsList -WorkingDirectory $Root
}
