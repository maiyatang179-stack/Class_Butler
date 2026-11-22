@echo off
cd /d "%~dp0"
python scripts\binding_launcher.py
if errorlevel 1 pause
