@echo off
chcp 65001 >nul
title 池鱼错题 · 电脑版
cd /d "%~dp0"
echo ========================================
echo   池鱼错题 · 电脑版
echo ========================================
echo.
echo 正在启动，稍等…
echo.
python main.py
if errorlevel 1 (
  echo.
  echo 启动失败。如果提示缺少 flet，请先运行：
  echo   python -m pip install flet==0.28.3
  echo.
  pause
)
