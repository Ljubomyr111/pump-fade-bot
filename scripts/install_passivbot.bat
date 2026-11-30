@echo off
REM Installs Passivbot (second bot for rising markets, github.com/enarjord/passivbot) next to this folder: ..\passivbot
REM Needs: Git, Python 3.12 (or 3.14), Rust (rustup.rs, which also installs the Visual Studio C++ Build Tools).
cd /d "%~dp0.."
set "PB=%CD%\..\passivbot"
set "PBTAG=v8.2.0"
where git >nul 2>nul || (echo Install Git first: https://git-scm.com/download/win & pause & exit /b 1)
set "PY="
py -3.12 --version >nul 2>nul && set "PY=py -3.12"
if not defined PY py -3.14 --version >nul 2>nul && set "PY=py -3.14"
if not defined PY (echo Passivbot needs Python 3.12: https://www.python.org/downloads/ ^(install it next to your current Python^) & pause & exit /b 1)
where rustc >nul 2>nul || (echo Passivbot needs Rust: install it from https://rustup.rs ^(accept the Visual Studio C++ Build Tools^), reopen this window and run this script again & pause & exit /b 1)
if not exist "%PB%" (git clone --branch %PBTAG% https://github.com/enarjord/passivbot.git "%PB%" || (echo git clone failed & pause & exit /b 1))
cd /d "%PB%"
if not exist venv %PY% -m venv venv
venv\Scripts\python.exe -m pip install --upgrade pip
venv\Scripts\python.exe -m pip install -e ".[full]" || (echo Passivbot install failed - see the error above & pause & exit /b 1)
if not exist api-keys.json copy api-keys.json.example api-keys.json >nul
if not exist configs\pumpfade_bull.json copy configs\examples\default_trailing_martingale_long.json configs\pumpfade_bull.json >nul
echo.
echo Passivbot %PBTAG% installed in %PB%
echo Next:
echo   1. Open %PB%\api-keys.json and put YOUR key for the exchange (best: a separate sub-account, withdrawals OFF).
echo   2. In %PB%\configs\pumpfade_bull.json set "live" -^> "user" to that account name (e.g. "bybit_01").
echo   3. Test it on history: scripts\bull_backtest.bat
echo   4. Turn it on: config.yaml -^> bull_bot: enabled: true
pause
