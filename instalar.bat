@echo off
setlocal
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\entorno-local.ps1" instalar
exit /b %errorlevel%
