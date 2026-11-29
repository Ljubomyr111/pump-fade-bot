@echo off
REM Keeps the PC awake while plugged in (the bot must run every hour). Undo: Settings - Power - Sleep.
powercfg /change standby-timeout-ac 0
powercfg /change hibernate-timeout-ac 0
echo Sleep and hibernation on mains power are now OFF. The screen may still turn off - that is fine.
pause
