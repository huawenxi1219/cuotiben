@echo off
cd /d "%~dp0"
python watchdog.py >> _watchdog_console.log 2>&1
