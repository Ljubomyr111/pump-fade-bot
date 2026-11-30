@echo off
REM How would Passivbot have done in the rising-market windows? (Passivbot downloads its own 1-minute candles: slow the first time)
cd /d "%~dp0.."
.venv\Scripts\python.exe -m pumpfade download --start 2025-01-01 || (pause & exit /b 1)
.venv\Scripts\python.exe -m pumpfade regimes || (pause & exit /b 1)
.venv\Scripts\python.exe -m pumpfade bullbot-backtest
echo.
echo Results: reports\bull_windows.csv and reports\bullbot_backtest.csv
pause
