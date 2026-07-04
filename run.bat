@echo off
REM Launch Mini-craft using the project-local virtual environment.
cd /d "%~dp0"
".venv\Scripts\python.exe" main.py
pause
