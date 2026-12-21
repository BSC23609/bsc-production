@echo off
REM Starts the BSC Production app. Used by the scheduled task; can also be run by hand.
cd /d "%~dp0"
if not exist logs mkdir logs
".venv\Scripts\python.exe" run.py >> logs\server.log 2>&1
