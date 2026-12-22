@echo off
rem One-click start: eval platform web + scheduler + dashboard.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-all.ps1" -OpenBrowser
set "START_RESULT=%ERRORLEVEL%"
echo.
pause
exit /b %START_RESULT%
