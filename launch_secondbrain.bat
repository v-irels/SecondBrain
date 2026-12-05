@echo off
setlocal

cd /d "%~dp0"

if exist "%~dp0.venv\Scripts\pythonw.exe" (
    start "" /B "%~dp0.venv\Scripts\pythonw.exe" "%~dp0main.py"
    exit /b
)

where pythonw.exe >nul 2>nul
if not errorlevel 1 (
    start "" /B pythonw.exe "%~dp0main.py"
    exit /b
)

echo Could not find pythonw.exe. Install Python and ensure it is on PATH,
echo or create the project virtual environment at .venv.
pause
