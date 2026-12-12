@echo off
cd /d "%~dp0"
python server.py >> _server.log 2>&1
