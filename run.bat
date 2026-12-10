@echo off
setlocal
cd /d "%~dp0"
title GoldenHour
where python >nul 2>nul
if errorlevel 1 (
  echo Python was not found. Install it from https://www.python.org/downloads/ and tick "Add python.exe to PATH".
  pause
  exit /b 1
)
if not exist .venv (
  echo Creating virtual environment...
  python -m venv .venv
)
call .venv\Scripts\activate.bat
echo Installing Flask (first run only)...
pip install -q Flask
if errorlevel 1 (
  echo Install failed - check your internet connection.
  pause
  exit /b 1
)
if "%GH_PIN%"=="" set GH_PIN=1234
echo.
echo ==============================================
echo  GoldenHour is starting
echo  Rider app    : http://127.0.0.1:5000/rider
echo  Control room : http://127.0.0.1:5000/dispatch   (PIN %GH_PIN%)
echo  Press Ctrl+C in this window to stop.
echo ==============================================
echo.
start "" cmd /c "timeout /t 3 >nul & start http://127.0.0.1:5000/"
python app.py
pause
