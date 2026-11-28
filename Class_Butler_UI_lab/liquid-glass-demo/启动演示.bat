@echo off
setlocal
cd /d "%~dp0"
start "" python -c "import time,webbrowser;time.sleep(1);webbrowser.open('http://127.0.0.1:8020/__demo__/')"
python server.py
pause