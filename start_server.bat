@echo off
REM Starts the BSC Production app. Used by the scheduled task; can also be run by hand.
REM If the app stops (crash, or the watchdog's quiet memory / nightly restart) it is started again in 5 seconds.
cd /d "%~dp0"
if not exist logs mkdir logs
:loop
echo %date% %time% starting >> logs\server.log
".venv\Scripts\python.exe" run.py >> logs\server.log 2>&1
timeout /t 5 /nobreak > nul
goto loop
