@echo off
title ChiYu CuoTi
cd /d "%~dp0"
netstat -ano | findstr ":8766" | findstr "LISTENING" >nul
if %errorlevel%==0 (
  start "" msedge --app=http://127.0.0.1:8766 --window-size=1400,900
  exit /b
)
start "" /min cmd /c "timeout /t 2 >nul & start msedge --app=http://127.0.0.1:8766 --window-size=1400,900"
python server.py