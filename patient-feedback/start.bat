@echo off
rem Starts the patient-feedback backend (port 8001) and frontend (port 3001)
rem in separate windows, then opens the app. Different ports from
rem cdss-scheduling, so both apps can run at the same time.

cd /d "%~dp0"

rem First run sets up the venv and node_modules. The Python venv lives
rem outside the project folder so the folder stays small and shareable.
set "VENV=%LOCALAPPDATA%\ehospital-project\feedback-venv"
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
rem The frontend's settings hold only the backend address, so the template works as is
if not exist "%~dp0frontend\.env.local" copy "%~dp0frontend\.env.example" "%~dp0frontend\.env.local" >nul
if not exist "%~dp0.env" (
    echo Missing .env in the patient-feedback folder. Copy .env.example to .env and fill it in.
    pause
    exit /b 1
)

rem The care agent (books urgent cases) runs whenever either app runs
call "%~dp0..\care-agent\start.bat"
start "Feedback Backend" cmd /k "cd /d "%~dp0backend" && "%VENV%\Scripts\uvicorn.exe" main:app --reload --port 8001"
start "Feedback Frontend" cmd /k "cd /d "%~dp0frontend" && npm.cmd run dev"

rem Give Next.js time to compile before opening the browser.
timeout /t 8 /nobreak >nul
start "" http://localhost:3001
