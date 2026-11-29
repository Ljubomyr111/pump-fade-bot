@echo off
REM One-time setup: Python virtual environment + libraries + your own config files.
cd /d "%~dp0.."
where py >nul 2>nul && (set PY=py -3) || (set PY=python)
%PY% --version || (echo Install Python 3.10+ from https://www.python.org/downloads/ ^(tick "Add to PATH"^) & pause & exit /b 1)
if not exist .venv %PY% -m venv .venv
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install -r requirements.txt || (echo pip install failed & pause & exit /b 1)
if not exist config.yaml copy config.example.yaml config.yaml >nul
if not exist .env copy .env.example .env >nul
echo.
echo Setup done. Next: run scripts\configure.bat (exchange, mode, risk, keys),
echo then scripts\check.bat and scripts\start_paper.bat
pause
