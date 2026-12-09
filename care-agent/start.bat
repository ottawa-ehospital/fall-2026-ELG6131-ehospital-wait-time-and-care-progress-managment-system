@echo off
rem Starts the care agent in its own window. Both apps' start.bat call this,
rem so it runs whenever either app runs; a second copy exits on its own.
rem setlocal keeps this script's cd and variables out of the caller's.
setlocal
cd /d "%~dp0"

rem The agent books through the scheduler's code, so it uses the scheduler's
rem Python venv and .env (JWT_SECRET, OpenAI key not needed).
set "VENV=%LOCALAPPDATA%\ehospital-project\cdss-venv"
if not exist "%VENV%\Scripts\python.exe" (
    echo Setting up Python for the care agent, first run only. This takes a few minutes...
    python -m venv "%VENV%" || (echo Python not found: care agent not started. & exit /b 1)
    "%VENV%\Scripts\python.exe" -m pip install -q -r "%~dp0..\cdss-scheduling\backend\requirements.txt" || exit /b 1
)
if not exist "%~dp0..\cdss-scheduling\.env" (
    echo Care agent not started: it needs cdss-scheduling\.env. Copy cdss-scheduling\.env.example to .env.
    exit /b 1
)

start "Care Agent" cmd /k ""%VENV%\Scripts\python.exe" "%~dp0agent.py""
