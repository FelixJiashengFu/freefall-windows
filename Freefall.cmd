@echo off
setlocal
set "ROOT=%~dp0"
if exist "%ROOT%.venv\Scripts\pythonw.exe" (
    start "" /D "%ROOT%" "%ROOT%.venv\Scripts\pythonw.exe" -m freefall.desktop %*
) else if exist "%ROOT%.venv\Scripts\python.exe" (
    start "" /D "%ROOT%" "%ROOT%.venv\Scripts\python.exe" -m freefall.desktop %*
) else (
    echo Freefall virtual environment not found. Run scripts\install-windows.ps1 first.
    pause
    exit /b 1
)
