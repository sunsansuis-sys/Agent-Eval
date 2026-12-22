@echo off
rem One-click stop: eval platform web + scheduler + dashboard + workers.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0stop-all.ps1"
echo.
pause
