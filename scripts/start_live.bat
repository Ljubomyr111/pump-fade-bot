@echo off
REM LIVE trading with REAL money. Requires mode: live in config.yaml and keys in .env.
cd /d "%~dp0.."
if /I "%1"=="--yes" goto loop
echo ================================================================
echo  LIVE MODE: the bot will place REAL orders on your exchange.
echo  Test on the exchange TESTNET first (configure.bat).
echo ================================================================
set /p OK=Type YES to start live trading: 
if /I not "%OK%"=="YES" exit /b 1
:loop
.venv\Scripts\python.exe -m pumpfade run --confirm-live
echo Bot stopped - restarting in 30 s (close the window to quit)
timeout /t 30 >nul
goto loop
