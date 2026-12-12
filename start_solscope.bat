@echo off
title SOLSCOPE - keep this window open
cd /d "%~dp0"
curl -s -m 5 -o NUL http://127.0.0.1:8000/api/health
if not errorlevel 1 (
  if "%1"=="auto" exit
  echo SOLSCOPE is already running: http://127.0.0.1:8000
  pause
  exit /b
)
echo SOLSCOPE is starting. Keep this window open: closing it stops the collector.
echo Site: http://127.0.0.1:8000
".venv\Scripts\python.exe" -m scripts.run_live
pause
