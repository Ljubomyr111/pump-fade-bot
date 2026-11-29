@echo off
REM Starts the bot automatically when you log in to Windows (paper or live, as set in config.yaml).
cd /d "%~dp0.."
findstr /R /C:"^mode: *live" config.yaml >nul && (set "TR=\"%~dp0start_live.bat\" --yes") || (set "TR=\"%~dp0start_paper.bat\"")
schtasks /Create /F /SC ONLOGON /RL LIMITED /TN "pump-fade-bot" /TR "%TR%" || (echo Failed - try right-click, Run as administrator & pause & exit /b 1)
echo Autostart ON: %TR%
echo Also run no_sleep.bat so Windows does not fall asleep.
pause
