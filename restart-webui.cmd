@echo off
setlocal
where pwsh.exe >nul 2>nul
if errorlevel 1 (
    powershell.exe -NoLogo -NoProfile -File "%~dp0restart-webui.ps1" %*
) else (
    pwsh.exe -NoLogo -NoProfile -File "%~dp0restart-webui.ps1" %*
)
set "taskExitCode=%ERRORLEVEL%"
if not "%taskExitCode%"=="0" echo Restart failed. Read the message above.
pause
exit /b %taskExitCode%
