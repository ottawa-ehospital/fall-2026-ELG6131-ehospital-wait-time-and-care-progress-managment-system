@echo off
rem Starts the backend and frontend in separate windows, then opens the app.
rem A .bat file is used instead of .ps1 so PowerShell's execution policy doesn't block it.

cd /d "%~dp0"

rem Check setup first: a missing venv or node_modules used to open two windows
rem saying "not recognized" and a browser pointing at nothing. Both are set
rem up here on first run. The Python venv lives outside the project folder so
rem the folder stays small and shareable.
set "VENV=%LOCALAPPDATA%\ehospital-project\cdss-venv"
if not exist "%VENV%\Scripts\uvicorn.exe" (
    echo Setting up the backend, first run only. This takes a few minutes...
    python -m venv "%VENV%" || (echo Python not found. Install Python 3 and try again. & pause & exit /b 1)
    "%VENV%\Scripts\python.exe" -m pip install -q -r "%~dp0backend\requirements.txt" || (pause & exit /b 1)
)
if not exist "%~dp0frontend\node_modules" (
    echo Setting up the frontend, first run only...
    pushd "%~dp0frontend"
    call npm.cmd install || (popd & pause & exit /b 1)
    popd
)
if not exist "%~dp0.env" (
    echo Missing .env in the project root. Copy .env.example to .env and fill it in.
    pause
    exit /b 1
)
rem The frontend's settings hold only the backend address, so the template works as is
if not exist "%~dp0frontend\.env.local" copy "%~dp0frontend\.env.example" "%~dp0frontend\.env.local" >nul

rem The care agent (books urgent cases) runs whenever either app runs
call "%~dp0..\care-agent\start.bat"
start "CDSS Backend" cmd /k "cd /d "%~dp0backend" && "%VENV%\Scripts\uvicorn.exe" main:app --reload --port 8000"
start "CDSS Frontend" cmd /k "cd /d "%~dp0frontend" && npm.cmd run dev"

rem Give Next.js time to compile before opening the browser.
timeout /t 8 /nobreak >nul
start "" http://localhost:3000
