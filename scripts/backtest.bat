@echo off
REM Downloads public candles + funding history (no keys) and replays the strategy.
cd /d "%~dp0.."
if not exist data .venv\Scripts\python.exe -m pumpfade download --data data --start 2025-01-01
.venv\Scripts\python.exe -m pumpfade backtest --data data
pause
