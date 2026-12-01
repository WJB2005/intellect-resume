@echo off
setlocal
cd /d "%~dp0"

if not exist "start.ps1" (
    echo [X] start.ps1 not found in this folder.
    echo     Please keep start.bat and start.ps1 together.
    pause
    exit /b 1
)

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start.ps1"
if errorlevel 1 pause
exit /b 0
