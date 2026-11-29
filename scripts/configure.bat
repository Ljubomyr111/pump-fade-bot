@echo off
REM Wizard: choose exchange, testnet, paper/live, risk and enter your keys.
cd /d "%~dp0.."
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0configure.ps1"
pause
