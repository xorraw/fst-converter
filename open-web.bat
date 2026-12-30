@echo off
cd /d "%~dp0"
start "" http://localhost:8123
python -X utf8 serve.py 8123
pause
