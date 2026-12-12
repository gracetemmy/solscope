@echo off
title SOLSCOPE - update public site
cd /d "%~dp0"
".venv\Scripts\python.exe" -m scripts.publish_site
pause
