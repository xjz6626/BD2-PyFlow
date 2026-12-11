@echo off
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0restart-webui.ps1" -StopOnly %*
if errorlevel 1 pause
