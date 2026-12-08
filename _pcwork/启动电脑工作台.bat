@echo off
chcp 65001 >nul
title 池鱼错题
cd /d "%~dp0"
rem 若服务已在运行，直接打开窗口即可
start "" /min cmd /c "timeout /t 2 >nul & start msedge --app=http://127.0.0.1:8766 --window-size=1400,900"
python server.py
