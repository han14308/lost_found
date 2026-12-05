@echo off
cd /d "%~dp0"
echo Open http://127.0.0.1:8001 in your browser.
echo Press Ctrl+C to stop the server.
".venv\Scripts\python.exe" -m uvicorn lostfound_collector.catalog:app --host 127.0.0.1 --port 8001
if errorlevel 1 pause
