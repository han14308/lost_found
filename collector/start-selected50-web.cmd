@echo off
cd /d "%~dp0"
".venv\Scripts\python.exe" -m lostfound_collector.selected_catalog --prepare
if errorlevel 1 exit /b 1
echo Open http://127.0.0.1:8002 in your browser.
".venv\Scripts\python.exe" -m uvicorn lostfound_collector.selected_catalog:app --host 127.0.0.1 --port 8002
if errorlevel 1 pause
