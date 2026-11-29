@echo off
REM Paper trading: real prices, simulated money. Close this window to stop. Restarts itself after a crash.
cd /d "%~dp0.."
:loop
.venv\Scripts\python.exe -m pumpfade run
echo Bot stopped - restarting in 30 s (close the window to quit)
timeout /t 30 >nul
goto loop
