@echo off
chcp 65001 >nul
title 池鱼错题 · 电脑工作台
cd /d "%~dp0"
echo ========================================
echo   池鱼错题 · 电脑工作台
echo ========================================
echo.
echo 正在启动服务，几秒后自动打开浏览器…
echo 关闭这个窗口 = 停止服务
echo.
start "" /min cmd /c "timeout /t 3 >nul & start http://127.0.0.1:8766"
python server.py
echo.
echo 服务已停止
pause
