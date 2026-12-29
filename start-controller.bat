@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo Virtual environment not found. Running Windows installer...
  powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install-windows.ps1"
  exit /b %ERRORLEVEL%
)

echo Starting EEDS OBS + PTZ Controller on port 8090...
start "" "http://127.0.0.1:8090"
".venv\Scripts\python.exe" -m uvicorn eeds_controller.main:app --host 0.0.0.0 --port 8090
