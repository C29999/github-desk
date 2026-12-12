@echo off
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" github_manager.py
) else (
    python github_manager.py
)
if errorlevel 1 pause
