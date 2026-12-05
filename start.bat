@echo off
rem Double-click to start the Job Apply dashboard.
rem First time: creates the virtual environment and installs everything.
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Setting up for the first time, this takes a few minutes...
    python -m venv .venv || goto :error
    ".venv\Scripts\python.exe" -m pip install -q -r requirements.txt || goto :error
    ".venv\Scripts\python.exe" -m playwright install firefox || goto :error
)
".venv\Scripts\python.exe" app.py %*
goto :eof

:error
echo.
echo Setup failed. Make sure Python 3.10 or newer is installed and on PATH.
pause
